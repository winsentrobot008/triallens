"""Dedicated POST /rant/api/submit endpoint for the TrialLens sovereign node.

The router lives entirely inside this folder. It reads its own feature switch
and limits from the environment, so mounting it never requires editing the
host's Settings class. Storage stays under TRIALLENS_STORAGE_ROOT/rant-box.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .store import save_rant


def _load_contract() -> dict[str, Any]:
    here = Path(__file__).resolve().parent
    candidates = (
        here / "contract.json",
        here.parent.parent / "shared" / "contract.json",
    )
    for candidate in candidates:
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    raise RuntimeError("rant-feedback contract.json not found")


CONTRACT = _load_contract()
TAG_IDS = {tag["id"] for tag in CONTRACT["tags"]}
LIMITS = CONTRACT["limits"]
RATE = CONTRACT["rateLimit"]

_CONTROL_RE = re.compile(r"[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]")
_ZERO_WIDTH_RE = re.compile("[\u200B-\u200D\uFEFF]")
_WHITESPACE_RE = re.compile(r"\s+")
_PAGE_RE = re.compile(r"/[A-Za-z0-9/_-]{0,199}")
_LINK_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_VERSION_RE = re.compile(r"[A-Za-z0-9._-]{1,32}")


class RantSubmission(BaseModel):
    tag: str | None = Field(default=None, max_length=32)
    message: str = Field(default="", max_length=2000)
    page: str = Field(default="", max_length=400)
    locale: str = "en"
    device: str = "unknown"
    app: str = "triallens"
    version: str | None = Field(default=None, max_length=64)
    elapsedMs: int = 0
    website: str = Field(default="", max_length=200)


class _Limiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit: int, window_seconds: float) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            if len(self._hits) > 5000:
                for name in list(self._hits):
                    bucket = self._hits[name]
                    while bucket and now - bucket[0] >= window_seconds:
                        bucket.popleft()
                    if not bucket:
                        del self._hits[name]
            return True


_LIMITER = _Limiter()
_DUPLICATE_LOCK = threading.Lock()
_DUPLICATES: dict[str, float] = {}


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    value = _env(name)
    if not value:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def _enabled() -> bool:
    return _env_bool("TRIALLENS_RANT_ENABLED", False)


def _origins() -> list[str]:
    raw = _env("TRIALLENS_RANT_ORIGINS")
    return [value for value in (part.strip() for part in raw.split(",")) if value]


def _normalize_message(value: str) -> str:
    cleaned = _CONTROL_RE.sub("", value or "")
    cleaned = _ZERO_WIDTH_RE.sub("", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _normalize_page(value: str) -> str:
    path = (value or "").strip().split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/") or path.startswith("//"):
        return "/"
    return path if _PAGE_RE.fullmatch(path) else "/"


def _count_links(value: str) -> int:
    return len(_LINK_RE.findall(value))


def _client_ip(request: Request, settings: Any) -> str:
    if getattr(settings, "trust_proxy", False):
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _ip_hash(settings: Any, ip: str) -> str:
    salt = (
        _env("TRIALLENS_RANT_IP_SALT")
        or getattr(settings, "ip_hash_salt", "")
        or "rant-feedback"
    )
    return hashlib.sha256(f"{salt}:{ip}".encode("utf-8")).hexdigest()[:32]


def _ua_family(value: str) -> str:
    ua = (value or "").strip()
    if not ua:
        return "blocked"
    lowered = ua.lower()
    if any(
        token in lowered
        for token in (
            "bot",
            "crawl",
            "spider",
            "curl",
            "wget",
            "python-requests",
            "headless",
        )
    ):
        return "blocked"
    if any(token in lowered for token in ("mobile", "android", "iphone", "ipad")):
        return "mobile"
    return "desktop"


def _error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(
        {"ok": False, "code": code, "detail": detail},
        status_code=status,
    )


def _accepted() -> JSONResponse:
    return JSONResponse({"ok": True}, status_code=202)


def _is_duplicate(key: str, window_seconds: float) -> bool:
    now = time.monotonic()
    with _DUPLICATE_LOCK:
        stale = [
            name for name, at in _DUPLICATES.items() if now - at >= window_seconds
        ]
        for name in stale:
            _DUPLICATES.pop(name, None)
        last = _DUPLICATES.get(key)
        if last is not None and now - last < window_seconds:
            return True
        _DUPLICATES[key] = now
        return False


def _persist(settings: Any, record: dict[str, Any]) -> None:
    forward_url = _env("TRIALLENS_RANT_FORWARD_URL")
    if forward_url:
        try:
            data = json.dumps(record, ensure_ascii=False).encode("utf-8")
            request = urllib.request.Request(
                forward_url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=3) as response:
                if response.status >= 400:
                    raise OSError(f"rant_forward_failed:{response.status}")
            return
        except OSError:
            # The local inbox remains the source of truth on the sovereign node.
            pass
    save_rant(settings, record)


def build_rant_router(settings: Any) -> APIRouter:
    router = APIRouter()

    @router.post("/rant/api/submit", include_in_schema=False)
    async def submit_rant(request: Request, body: RantSubmission) -> JSONResponse:
        if not _enabled():
            return _error(404, "RANT_DISABLED", "Rant feedback is disabled.")

        try:
            length = int(request.headers.get("content-length") or "0")
        except ValueError:
            length = 0
        if length > LIMITS["bodyMaxBytes"]:
            return _error(413, "RANT_TOO_LARGE", "Payload too large.")

        origin = request.headers.get("origin", "")
        allowed = _origins()
        if allowed and origin and origin not in allowed:
            return _error(403, "RANT_ORIGIN", "Origin not allowed.")

        ip = _client_ip(request, settings)
        ip_hash = _ip_hash(settings, ip)
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        if not _LIMITER.allow(f"rant:h:{ip_hash}", RATE["perIpPerHour"], 3600):
            return _error(429, "RANT_RATE_LIMITED", "Too many rants. Try again later.")
        if not _LIMITER.allow(f"rant:d:{ip_hash}", RATE["perIpPerDay"], 86400):
            return _error(429, "RANT_RATE_LIMITED", "Too many rants. Try again later.")
        if not _LIMITER.allow(f"rant:global:{day}", RATE["globalPerDay"], 86400):
            return _error(
                429, "RANT_RATE_LIMITED", "Rant feedback is at capacity today."
            )
        if not _LIMITER.allow(
            f"rant:min:{ip_hash}",
            1,
            max(0.001, RATE["minSubmitIntervalMs"] / 1000),
        ):
            return _error(
                429, "RANT_RATE_LIMITED", "Please wait a moment before sending again."
            )

        if body.website.strip():
            return _accepted()

        family = _ua_family(request.headers.get("user-agent", ""))
        if family == "blocked":
            return _accepted()

        message = _normalize_message(body.message)
        tag = body.tag if body.tag in TAG_IDS else None
        if not tag and not message:
            return _error(422, "RANT_EMPTY", "Pick a tag or write a line.")
        if len(message) > LIMITS["messageMax"]:
            return _error(422, "RANT_TOO_LONG", "Keep it under 280 characters.")
        if _count_links(message) > LIMITS["linksMax"]:
            return _error(422, "RANT_TOO_MANY_LINKS", "Please remove extra links.")

        duplicate_key = hashlib.sha256(
            f"{ip_hash}:{tag or ''}:{message}".encode("utf-8")
        ).hexdigest()
        if _is_duplicate(duplicate_key, RATE["duplicateWindowMs"] / 1000):
            return _accepted()

        version = (
            body.version
            if body.version and _VERSION_RE.fullmatch(body.version)
            else None
        )
        elapsed_ms = max(0, min(600_000, int(body.elapsedMs or 0)))
        record = {
            "schema": 1,
            "id": secrets.token_hex(16),
            "createdAt": datetime.now(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "app": "triallens",
            "tag": tag,
            "message": message,
            "page": _normalize_page(body.page),
            "locale": body.locale if body.locale in {"zh", "en"} else "en",
            "device": (
                body.device
                if body.device in {"mobile", "desktop", "unknown"}
                else "unknown"
            ),
            "version": version,
            "ipHash": ip_hash,
            "uaFamily": family,
            "elapsedMs": elapsed_ms,
        }

        try:
            _persist(settings, record)
        except OSError:
            return _error(
                503, "RANT_UNAVAILABLE", "Rant storage is temporarily unavailable."
            )

        return _accepted()

    return router
