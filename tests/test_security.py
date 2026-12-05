import socket

import pytest

from app.security import RateLimiter, UrlRejected, hash_ip, signed_value, verify_signed, validate_target_url


@pytest.mark.parametrize(
    "value",
    [
        "http://127.0.0.1/",
        "http://localhost/",
        "http://localhost:3000/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://172.16.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://metadata.google.internal/",
        "http://foo.internal/",
        "http://printer.local/",
        "ftp://example.com/",
        "file:///C:/Windows/win.ini",
        "https://example.com:22/",
        "https://user:pass@example.com/",
        "http://2130706433/",
        "http://0177.0.0.1/",
    ],
)
def test_private_and_unsupported_targets_are_rejected(value):
    with pytest.raises(UrlRejected):
        validate_target_url(value, resolve_dns=False)


def test_public_url_is_normalized():
    target = validate_target_url("HTTPS://Example.COM/path?q=1", resolve_dns=False)
    assert target.url == "https://example.com/path?q=1"
    assert target.port == 443


def test_system_dns_failure_falls_back_to_doh(monkeypatch):
    def fail(*_args, **_kwargs):
        raise socket.gaierror("temporary failure in name resolution")

    monkeypatch.setattr("app.security.socket.getaddrinfo", fail)
    monkeypatch.setattr("app.security._doh_lookup", lambda host: {"93.184.216.34"})
    target = validate_target_url("https://example.com/")
    assert target.host == "example.com"


def test_doh_private_answer_is_still_blocked(monkeypatch):
    def fail(*_args, **_kwargs):
        raise socket.gaierror("temporary failure in name resolution")

    monkeypatch.setattr("app.security.socket.getaddrinfo", fail)
    monkeypatch.setattr("app.security._doh_lookup", lambda host: {"10.0.0.8"})
    with pytest.raises(UrlRejected) as caught:
        validate_target_url("https://example.com/")
    assert caught.value.code == "URL_PRIVATE_HOST"


def test_doh_failure_keeps_unresolvable_error(monkeypatch):
    def fail(*_args, **_kwargs):
        raise socket.gaierror("temporary failure in name resolution")

    monkeypatch.setattr("app.security.socket.getaddrinfo", fail)
    monkeypatch.setattr("app.security._doh_lookup", lambda host: set())
    with pytest.raises(UrlRejected) as caught:
        validate_target_url("https://example.com/")
    assert caught.value.code == "URL_DNS_FAILED"


def test_cookie_signing_roundtrip_and_tamper():
    token = signed_value("secret", "abc123")
    assert verify_signed("secret", token) == "abc123"
    assert verify_signed("other", token) is None
    assert verify_signed("secret", token + "x") is None


def test_ip_hash_is_keyed():
    assert hash_ip("salt", "1.2.3.4") == hash_ip("salt", "1.2.3.4")
    assert hash_ip("salt", "1.2.3.4") != hash_ip("other", "1.2.3.4")


def test_rate_limiter_window():
    limiter = RateLimiter()
    assert limiter.allow("k", 2, 60)
    assert limiter.allow("k", 2, 60)
    assert not limiter.allow("k", 2, 60)
