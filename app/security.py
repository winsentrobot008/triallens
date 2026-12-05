"""SSRF guard, signed cookies and best-effort rate limiting.

The guard runs before a job is accepted and the browser engine repeats the
check on every request (defense in depth against redirects and DNS rebinding).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlsplit

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {80, 443}
BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".lan",
    ".test",
    ".invalid",
    ".example",
)
BLOCKED_HOSTS = {"localhost", "localhost.localdomain", "ip6-localhost", "metadata.google.internal"}
HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.?$"
)
DOH_ENDPOINT = "https://cloudflare-dns.com/dns-query"
DOH_TIMEOUT_SECONDS = 4.0


def _doh_lookup(host: str) -> set[str]:
    """Resolve A/AAAA over DNS-over-HTTPS when the system resolver fails.

    Some restricted networks cannot resolve ordinary public domains even though
    the site itself is reachable. Every returned address still passes the same
    public-IP check, so this widens resolution, not the SSRF boundary.
    """
    addresses: set[str] = set()
    for record_type in ("A", "AAAA"):
        query = urllib.parse.urlencode({"name": host, "type": record_type})
        request = urllib.request.Request(
            f"{DOH_ENDPOINT}?{query}",
            headers={"accept": "application/dns-json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=DOH_TIMEOUT_SECONDS) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError):
            continue
        for answer in payload.get("Answer") or []:
            if answer.get("type") in (1, 28) and isinstance(answer.get("data"), str):
                addresses.add(answer["data"])
    return addresses


class UrlRejected(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class TargetUrl:
    url: str
    scheme: str
    host: str
    port: int


def _is_public_ip(raw: str) -> bool:
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        return False
    return bool(getattr(address, "is_global", False))


def _looks_numeric_host(host: str) -> bool:
    if re.fullmatch(r"[0-9]+", host):
        return True
    if host.startswith("0x") or "0x" in host:
        return True
    if re.fullmatch(r"[0-9.]+", host) and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host):
        return True
    return False


def validate_target_url(raw: str, *, resolve_dns: bool = True) -> TargetUrl:
    value = (raw or "").strip()
    if not value:
        raise UrlRejected("URL_REQUIRED", "Enter the public page URL you want reviewed.")
    if len(value) > 2048:
        raise UrlRejected("URL_TOO_LONG", "The URL is too long.")
    if any(char in value for char in "\r\n\t "):
        raise UrlRejected("URL_INVALID", "The URL contains whitespace or control characters.")
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise UrlRejected("URL_INVALID", "The URL could not be parsed.") from exc
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UrlRejected("URL_SCHEME_BLOCKED", "Only http and https URLs are supported.")
    if parts.username or parts.password:
        raise UrlRejected("URL_CREDENTIALS_BLOCKED", "URLs with embedded credentials are not allowed.")
    if not parts.hostname:
        raise UrlRejected("URL_HOST_REQUIRED", "The URL is missing a hostname.")

    host = parts.hostname.rstrip(".").lower()
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise UrlRejected("URL_HOST_INVALID", "The hostname is not valid.") from exc
    if not HOSTNAME_RE.fullmatch(host):
        raise UrlRejected("URL_HOST_INVALID", "The hostname is not valid.")
    if host in BLOCKED_HOSTS or any(host.endswith(suffix) for suffix in BLOCKED_HOST_SUFFIXES):
        raise UrlRejected("URL_PRIVATE_HOST", "Local and internal hostnames are not allowed.")
    if _looks_numeric_host(host):
        raise UrlRejected("URL_PRIVATE_HOST", "Numeric or encoded IP hosts are not allowed.")

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None and not _is_public_ip(str(literal)):
        raise UrlRejected("URL_PRIVATE_HOST", "Private, loopback and link-local addresses are blocked.")

    port = parts.port
    if port is None:
        port = 443 if parts.scheme.lower() == "https" else 80
    if port not in ALLOWED_PORTS:
        raise UrlRejected("URL_PORT_BLOCKED", "Only ports 80 and 443 are allowed.")

    if resolve_dns and literal is None:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            addresses = {info[4][0] for info in infos}
        except socket.gaierror as exc:
            addresses = _doh_lookup(host)
            if not addresses:
                raise UrlRejected("URL_DNS_FAILED", "The hostname could not be resolved.") from exc
        if not addresses:
            raise UrlRejected("URL_DNS_FAILED", "The hostname did not resolve to an address.")
        for address in addresses:
            if not _is_public_ip(address):
                raise UrlRejected("URL_PRIVATE_HOST", "The hostname resolves to a private address.")

    normalized = f"{parts.scheme.lower()}://{host}"
    if port not in (80, 443):
        normalized += f":{port}"
    normalized += parts.path or "/"
    if parts.query:
        normalized += f"?{parts.query}"
    return TargetUrl(url=normalized, scheme=parts.scheme.lower(), host=host, port=port)


class RateLimiter:
    """Small in-process sliding window. Production should use a shared store."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True


def sign(secret: str, value: str) -> str:
    return hmac.new(secret.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


def signed_value(secret: str, value: str) -> str:
    return f"{value}.{sign(secret, value)}"


def verify_signed(secret: str, token: str) -> str | None:
    if not token or "." not in token:
        return None
    value, _, signature = token.rpartition(".")
    if not value or not signature:
        return None
    if not hmac.compare_digest(sign(secret, value), signature):
        return None
    return value


def hash_ip(salt: str, ip: str) -> str:
    return hmac.new(salt.encode("utf-8"), (ip or "unknown").encode("utf-8"), hashlib.sha256).hexdigest()


def safe_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
