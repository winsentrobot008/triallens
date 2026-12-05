import secrets
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import _session_hash, create_app
from app.security import signed_value
from app.services.mailer import MailError, deliver_login_email

from .helpers import make_settings, no_jobs, seed_completed_report, visitor_from_client


def new_client(tmp_path, monkeypatch, **overrides):
    no_jobs(monkeypatch)
    app = create_app(make_settings(tmp_path, **overrides))
    return app, TestClient(app)


def magic_link(client, monkeypatch, email="user@example.com"):
    captured = {}

    def fake_deliver(settings, to_email, link, ttl_minutes):
        captured.update(email=to_email, link=link, ttl=ttl_minutes)
        return "test"

    monkeypatch.setattr("app.main.deliver_login_email", fake_deliver)
    response = client.post("/api/auth/magic-link", json={"email": email})
    assert response.status_code == 200, response.text
    assert captured["email"] == email.strip().lower()
    token = captured["link"].split("token=", 1)[1]
    verified = client.get(f"/auth/verify?token={token}", follow_redirects=False)
    assert verified.status_code == 303
    assert verified.headers["location"].startswith("/?auth=ok")
    return captured


def grant_visitor_credits(app, visitor_id, credits=3, order_id="c" * 32):
    store = app.state.store
    store.create_billing_order(
        order_id=order_id,
        visitor_id=visitor_id,
        plan_id="creator",
        credits_total=credits,
        currency="USD",
        amount_minor=990,
        provider="stripe",
    )
    applied, _ = store.mark_billing_order_paid(order_id=order_id)
    assert applied


def test_magic_link_login_sets_account_session(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        client.get("/api/reports")
        magic_link(client, monkeypatch, " User@Example.com ")
        me = client.get("/api/auth/me").json()
        assert me["signedIn"] is True
        assert me["email"] == "user@example.com"
        assert client.cookies.get("tl_account")


def test_magic_link_rejects_invalid_email(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        response = client.post("/api/auth/magic-link", json={"email": "not-an-email"})
        assert response.status_code == 422
        assert response.json()["code"] == "EMAIL_INVALID"


def test_login_token_is_one_time_and_expires(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    store = app.state.store
    expired_token = secrets.token_urlsafe(32)
    store.create_login_token(
        email="user@example.com",
        token_hash=_session_hash(expired_token),
        expires_at="2000-01-01T00:00:00+00:00",
    )
    expired = client.get(f"/auth/verify?token={expired_token}", follow_redirects=False)
    assert expired.status_code == 303
    assert expired.headers["location"].startswith("/?auth=invalid")

    token = secrets.token_urlsafe(32)
    future = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    store.create_login_token(
        email="user@example.com", token_hash=_session_hash(token), expires_at=future
    )
    first = client.get(f"/auth/verify?token={token}", follow_redirects=False)
    assert first.headers["location"].startswith("/?auth=ok")
    second = client.get(f"/auth/verify?token={token}", follow_redirects=False)
    assert second.headers["location"].startswith("/?auth=invalid")


def test_claim_moves_credits_and_reports_idempotently(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    store = app.state.store
    with client:
        client.get("/api/reports")
        visitor_id = visitor_from_client(client)
        grant_visitor_credits(app, visitor_id)
        seed_completed_report(app, visitor_id, "a" * 32)
        magic_link(client, monkeypatch)

        claim = client.post("/api/auth/claim", json={"confirm": True})
        assert claim.status_code == 200, claim.text
        body = claim.json()
        assert body["credits"] == 3
        assert body["reports"] == 1
        account = store.ensure_account("user@example.com")
        assert store.billing_summary(visitor_id, account["id"])["paid_credits"] == 3
        assert store.get_report("a" * 32)["account_id"] == account["id"]
        assert store.get_visitor(visitor_id)["paid_credits"] == 0
        assert client.get("/api/billing/me").json()["paidCredits"] == 3

        again = client.post("/api/auth/claim", json={"confirm": True}).json()
        assert again["credits"] == 0 and again["reports"] == 0
        assert store.billing_summary(visitor_id, account["id"])["paid_credits"] == 3


def test_claim_requires_sign_in_and_confirmation(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        client.get("/api/reports")
        assert (
            client.post("/api/auth/claim", json={"confirm": True}).status_code == 401
        )
        magic_link(client, monkeypatch)
        unconfirmed = client.post("/api/auth/claim", json={"confirm": False})
        assert unconfirmed.status_code == 400
        assert unconfirmed.json()["code"] == "CONFIRM_REQUIRED"


def test_claim_rejects_a_visitor_owned_by_another_account(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    store = app.state.store
    settings = app.state.settings
    with client:
        client.get("/api/reports")
        visitor_id = visitor_from_client(client)
        seed_completed_report(app, visitor_id, "a" * 32)
        magic_link(client, monkeypatch, "first@example.com")
        assert client.post("/api/auth/claim", json={"confirm": True}).status_code == 200

        other = store.ensure_account("second@example.com")
        token = secrets.token_urlsafe(32)
        store.create_account_session(
            account_id=other["id"],
            session_hash=_session_hash(token),
            expires_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        )
        client.cookies.delete("tl_account")
        client.cookies.set("tl_account", signed_value(settings.cookie_secret, token))
        rejected = client.post("/api/auth/claim", json={"confirm": True})
        assert rejected.status_code == 409
        assert rejected.json()["code"] == "VISITOR_CLAIMED"


def test_claimed_reports_need_login_on_the_same_browser(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        client.get("/api/reports")
        visitor_id = visitor_from_client(client)
        seed_completed_report(app, visitor_id, "a" * 32)
        magic_link(client, monkeypatch)
        account_cookie = client.cookies.get("tl_account")
        assert client.post("/api/auth/claim", json={"confirm": True}).status_code == 200
        assert any(
            item["id"] == "a" * 32
            for item in client.get("/api/reports").json()["reports"]
        )

        client.cookies.delete("tl_account")
        assert client.get(f"/api/trials/{'a' * 32}").status_code == 404
        assert client.get("/api/reports").json()["reports"] == []

        client.cookies.set("tl_account", account_cookie)
        assert client.get(f"/api/trials/{'a' * 32}").status_code == 200


def test_logged_in_trial_consumes_account_credits(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch, free_trials_per_visitor=0)
    store = app.state.store
    with client:
        client.get("/api/reports")
        visitor_id = visitor_from_client(client)
        magic_link(client, monkeypatch)
        account = store.ensure_account("user@example.com")
        store.create_billing_order(
            order_id="d" * 32,
            visitor_id=visitor_id,
            account_id=account["id"],
            plan_id="creator",
            credits_total=2,
            currency="USD",
            amount_minor=990,
            provider="stripe",
        )
        applied, _ = store.mark_billing_order_paid(order_id="d" * 32)
        assert applied

        response = client.post(
            "/api/trials",
            json={"url": "https://github.com/", "persona": "impatient-newbie"},
        )
        assert response.status_code == 202, response.text
        report_id = response.json()["id"]
        report = store.get_report(report_id)
        assert report["account_id"] == account["id"]
        assert report["paid_charge"] == 1
        assert client.get("/api/billing/me").json()["paidCredits"] == 1


def test_dev_outbox_fallback_and_production_refusal(tmp_path):
    settings = make_settings(tmp_path)
    assert (
        deliver_login_email(settings, "user@example.com", "https://example.com/link", 15)
        == "outbox"
    )
    assert (tmp_path / "outbox" / "login-links.jsonl").exists()

    production = make_settings(tmp_path, env="production")
    with pytest.raises(MailError):
        deliver_login_email(
            production, "user@example.com", "https://example.com/link", 15
        )
