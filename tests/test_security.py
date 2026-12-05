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
