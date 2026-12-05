import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.db import Store
from app.main import create_app
from app.services import billing
from app.services.billing import BillingError, resolve_plan

from .helpers import make_settings, no_jobs, visitor_from_client


@pytest.mark.parametrize(
    ("plan_id", "currency", "amount_minor", "credits"),
    [
        ("single", "USD", 490, 1),
        ("single", "EUR", 450, 1),
        ("single", "SEK", 4900, 1),
        ("creator", "USD", 990, 10),
        ("creator", "EUR", 890, 10),
        ("creator", "SEK", 9900, 10),
    ],
)
def test_resolve_plan_owns_the_two_buyable_pack_prices(
    plan_id, currency, amount_minor, credits
):
    plan = resolve_plan(plan_id, currency.lower())
    assert plan["plan_id"] == plan_id
    assert plan["currency"] == currency
    assert plan["amount_minor"] == amount_minor
    assert plan["credits"] == credits


@pytest.mark.parametrize(
    ("plan_id", "currency", "code"),
    [
        ("studio", "USD", "PLAN_INVALID"),
        ("unknown", "EUR", "PLAN_INVALID"),
        ("single", "GBP", "CURRENCY_INVALID"),
    ],
)
def test_resolve_plan_rejects_non_mvp_plans_and_currencies(plan_id, currency, code):
    with pytest.raises(BillingError) as error:
        resolve_plan(plan_id, currency)
    assert error.value.code == code


def test_monthly_subscription_is_server_owned_and_recurring():
    plan = resolve_plan("creator_monthly", "sek")
    assert plan["mode"] == "subscription"
    assert plan["interval"] == "month"
    assert plan["amount_minor"] == 9900
    assert plan["credits"] == 10


def test_studio_stays_coming_soon_without_checkout():
    from app.main import PRICING

    studio = next(item for item in PRICING if item["id"] == "studio")
    assert studio["checkout"] is False
    assert studio["comingSoon"] is True
    monthly = next(item for item in PRICING if item["id"] == "creator_monthly")
    assert monthly["checkout"] is True
    assert monthly["billingModel"] == "subscription"


def test_payment_slots_bind_stripe_for_packs_and_subscriptions():
    from app.payment_slots import build_payment_slots

    slots = build_payment_slots(payments_ready=True, stripe_ready=True, paypal_ready=False)
    assert [slot["channel"] for slot in slots] == ["stripe", None, None, None, None, None]
    assert set(slots[0]["billingModes"]) == {"one_time", "subscription"}


def test_checkout_rejects_paypal_for_the_subscription(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    settings = make_settings(
        tmp_path,
        payments_ready=True,
        paypal_client_id="test-paypal-client",
        paypal_client_secret="test-paypal-secret",
        paypal_api_url="https://api-m.sandbox.paypal.com",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/billing/checkout",
            json={"plan_id": "creator_monthly", "currency": "usd", "provider": "paypal"},
        )
    assert response.status_code == 422
    assert response.json()["code"] == "PROVIDER_UNSUPPORTED"


def test_subscription_checkout_requests_a_recurring_stripe_price(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    captured = {}

    async def fake_stripe_checkout(settings, **kwargs):
        captured.update(kwargs)
        return "cs_test_monthly", "https://checkout.stripe.com/c/pay/test"

    monkeypatch.setattr(billing, "create_stripe_checkout", fake_stripe_checkout)
    settings = make_settings(
        tmp_path,
        payments_ready=True,
        stripe_secret_key="test-stripe-secret",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/billing/checkout",
            json={"plan_id": "creator_monthly", "currency": "usd", "provider": "stripe"},
        )
    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["billingModel"] == "subscription"
    assert payload["interval"] == "month"
    assert captured["mode"] == "subscription"
    assert captured["interval"] == "month"
    assert captured["amount_minor"] == 990


def test_stripe_renewal_invoice_grants_credits_once(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    settings = make_settings(
        tmp_path,
        payments_ready=True,
        stripe_secret_key="test-stripe-secret",
        stripe_webhook_secret="whsec_test",
    )
    app = create_app(settings)
    order_id = "d" * 32
    with TestClient(app) as client:
        client.get("/api/reports")
        visitor_id = visitor_from_client(client)
        app.state.store.create_billing_order(
            order_id=order_id,
            visitor_id=visitor_id,
            plan_id="creator_monthly",
            credits_total=10,
            currency="USD",
            amount_minor=990,
            provider="stripe",
        )
        app.state.store.set_billing_provider_ref(order_id, "cs_test_subscription")
        app.state.store.mark_billing_order_paid(
            order_id=order_id, provider_ref="cs_test_subscription"
        )

        event = {
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": "in_test_renewal_1",
                    "billing_reason": "subscription_cycle",
                    "amount_paid": 990,
                    "currency": "usd",
                    "subscription_details": {"metadata": {"order_id": order_id}},
                }
            },
        }
        raw = json.dumps(event).encode()
        stamp = int(time.time())
        signature = hmac.new(
            b"whsec_test", f"{stamp}.".encode() + raw, hashlib.sha256
        ).hexdigest()
        headers = {"stripe-signature": f"t={stamp},v1={signature}"}

        first = client.post("/api/billing/webhook/stripe", content=raw, headers=headers)
        second = client.post("/api/billing/webhook/stripe", content=raw, headers=headers)
        summary = client.get("/api/billing/me")

    assert first.status_code == 200, first.text
    assert first.json()["duplicate"] is False
    assert second.status_code == 200, second.text
    assert second.json()["duplicate"] is True
    assert summary.json()["paidCredits"] == 20


def test_stripe_signature_requires_the_exact_payload_and_timestamp():
    payload = b'{"type":"checkout.session.completed"}'
    secret = "whsec_test"
    timestamp = 1_800_000_000
    signature = hmac.new(
        secret.encode(),
        f"{timestamp}.".encode() + payload,
        hashlib.sha256,
    ).hexdigest()
    header = f"t={timestamp},v1={signature}"

    assert billing.verify_stripe_signature(
        payload, header, secret, now=timestamp
    )
    assert not billing.verify_stripe_signature(
        payload + b" ", header, secret, now=timestamp
    )
    assert not billing.verify_stripe_signature(
        payload, header, secret, now=timestamp + 301
    )


def test_billing_grant_consume_and_refund_are_idempotent(tmp_path):
    settings = make_settings(tmp_path)
    store = Store(settings.db_path)
    visitor_id = "v" * 32
    order_id = "a" * 32
    report_id = "b" * 32

    store.create_billing_order(
        order_id=order_id,
        visitor_id=visitor_id,
        plan_id="single",
        credits_total=1,
        currency="USD",
        amount_minor=490,
        provider="stripe",
    )
    store.set_billing_provider_ref(order_id, "cs_test_123")

    applied, _ = store.mark_billing_order_paid(
        order_id=order_id, provider_ref="cs_test_123"
    )
    duplicate, _ = store.mark_billing_order_paid(
        order_id=order_id, provider_ref="cs_test_123"
    )
    assert applied is True
    assert duplicate is False
    assert store.billing_summary(visitor_id)["paid_credits"] == 1

    accepted, code = store.begin_trial(
        report_id=report_id,
        visitor_id=visitor_id,
        ip_hash="test-ip",
        target_url="https://example.com/",
        persona="impatient-newbie",
        language="en",
        custom_goal="",
        mode="url",
        upload_id=None,
        free_per_visitor=0,
        free_per_ip_day=20,
        daily_cap=50,
    )
    assert accepted is True, code
    assert store.billing_summary(visitor_id)["paid_credits"] == 0
    assert store.get_report(report_id)["paid_charge"] == 1

    assert store.refund_trial(report_id, "test_failure") is True
    assert store.refund_trial(report_id, "test_failure") is False
    assert store.billing_summary(visitor_id)["paid_credits"] == 1


def test_checkout_fails_closed_while_payments_are_disabled(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    app = create_app(make_settings(tmp_path, payments_ready=False))
    with TestClient(app) as client:
        response = client.post(
            "/api/billing/checkout",
            json={"plan_id": "single", "currency": "USD", "provider": "stripe"},
        )
    assert response.status_code == 503
    assert response.json()["code"] == "PAYMENTS_NOT_READY"


def test_ready_checkout_uses_server_owned_amount(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    captured = {}

    async def fake_stripe_checkout(settings, **kwargs):
        captured.update(kwargs)
        return "cs_test_server", "https://checkout.stripe.com/c/pay/test"

    monkeypatch.setattr(billing, "create_stripe_checkout", fake_stripe_checkout)
    settings = make_settings(
        tmp_path,
        payments_ready=True,
        stripe_secret_key="test-stripe-secret",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/api/billing/checkout",
            json={"plan_id": "creator", "currency": "eur", "provider": "stripe"},
        )
        assert response.status_code == 201, response.text
        payload = response.json()
        order = app.state.store.get_billing_order(payload["orderId"])

    assert payload["amountMinor"] == 890
    assert payload["credits"] == 10
    assert payload["checkoutUrl"].startswith("https://")
    assert captured["amount_minor"] == 890
    assert captured["currency"] == "EUR"
    assert order["amount_minor"] == 890
    assert order["currency"] == "EUR"


def test_duplicate_paypal_confirmation_does_not_grant_twice(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    capture_calls = 0

    async def fake_capture(settings, provider_ref, **kwargs):
        nonlocal capture_calls
        capture_calls += 1
        return {
            "id": provider_ref,
            "status": "COMPLETED",
            "amount_minor": kwargs["expected_amount_minor"],
            "currency": kwargs["currency"],
        }

    monkeypatch.setattr(billing, "capture_paypal_order", fake_capture)
    settings = make_settings(
        tmp_path,
        payments_ready=True,
        paypal_client_id="test-paypal-client",
        paypal_client_secret="test-paypal-secret",
        paypal_api_url="https://api-m.sandbox.paypal.com",
    )
    app = create_app(settings)
    order_id = "c" * 32
    with TestClient(app) as client:
        client.get("/api/reports")
        visitor_id = visitor_from_client(client)
        app.state.store.create_billing_order(
            order_id=order_id,
            visitor_id=visitor_id,
            plan_id="creator",
            credits_total=10,
            currency="USD",
            amount_minor=990,
            provider="paypal",
        )
        app.state.store.set_billing_provider_ref(order_id, "PAYPAL-TEST-ORDER")

        first = client.post("/api/billing/confirm", json={"order_id": order_id})
        second = client.post("/api/billing/confirm", json={"order_id": order_id})
        summary = client.get("/api/billing/me")

    assert first.status_code == 200, first.text
    assert first.json()["creditsAdded"] == 10
    assert first.json()["duplicate"] is False
    assert second.status_code == 200, second.text
    assert second.json()["duplicate"] is True
    assert capture_calls == 1
    assert summary.json()["paidCredits"] == 10
