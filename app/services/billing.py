"""Report-pack and subscription billing for TrialLens.

Two one-time packs and one monthly subscription are purchasable. The server
owns the price table and never trusts a client-supplied amount or currency.
Stripe is called over HTTPS with the secret key; PayPal uses the Orders v2 API
for one-time packs only. Both provider environments are server-configured.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

import httpx

from ..config import Settings

CURRENCIES: tuple[str, ...] = ("USD", "EUR", "SEK")
PROVIDERS: tuple[str, ...] = ("stripe", "paypal")

PLANS: dict[str, dict[str, Any]] = {
    "single": {
        "credits": 1,
        "mode": "payment",
        "prices": {"USD": 490, "EUR": 450, "SEK": 4900},
        "name": {"en": "Single report", "zh": "单次报告"},
    },
    "creator": {
        "credits": 10,
        "mode": "payment",
        "prices": {"USD": 990, "EUR": 890, "SEK": 9900},
        "name": {"en": "Creator pack", "zh": "创作者 10 次包"},
    },
    "creator_monthly": {
        "credits": 10,
        "mode": "subscription",
        "interval": "month",
        "prices": {"USD": 990, "EUR": 890, "SEK": 9900},
        "name": {"en": "Creator monthly", "zh": "创作者月付包"},
    },
}

STRIPE_API = "https://api.stripe.com/v1"
PAYPAL_URLS = {"https://api-m.paypal.com", "https://api-m.sandbox.paypal.com"}
REQUEST_TIMEOUT_SECONDS = 20


class BillingError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def resolve_plan(plan_id: str, currency: str) -> dict[str, Any]:
    plan = PLANS.get(plan_id)
    if plan is None:
        raise BillingError("PLAN_INVALID", "Choose the single or creator pack.", 400)
    code = currency.strip().upper()
    if code not in CURRENCIES:
        raise BillingError("CURRENCY_INVALID", "Use USD, EUR or SEK.", 400)
    amount_minor = plan["prices"].get(code)
    if amount_minor is None:
        raise BillingError("CURRENCY_INVALID", "Use USD, EUR or SEK.", 400)
    return {
        "plan_id": plan_id,
        "credits": int(plan["credits"]),
        "currency": code,
        "amount_minor": int(amount_minor),
        "name": plan["name"],
        "mode": str(plan["mode"]),
        "interval": str(plan.get("interval") or ""),
    }


def amount_decimal(amount_minor: int) -> str:
    return f"{amount_minor / 100:.2f}"


def paypal_api_base(settings: Settings) -> str:
    base = (settings.paypal_api_url or "").rstrip("/")
    if base not in PAYPAL_URLS:
        raise BillingError("PAYPAL_NOT_CONFIGURED", "PayPal API URL is not a supported endpoint.", 503)
    return base


def verify_stripe_signature(
    payload: bytes,
    header: str,
    secret: str,
    *,
    tolerance_seconds: int = 300,
    now: int | None = None,
) -> bool:
    if not payload or not header or not secret:
        return False
    timestamp = None
    signatures: list[str] = []
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                return False
        elif key == "v1":
            signatures.append(value.strip())
    if timestamp is None or not signatures:
        return False
    current = int(time.time()) if now is None else now
    if abs(current - timestamp) > tolerance_seconds:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("ascii") + payload,
        hashlib.sha256,
    ).hexdigest()
    return any(hmac.compare_digest(expected, signature) for signature in signatures)


async def create_stripe_checkout(
    settings: Settings,
    *,
    order_id: str,
    plan_id: str,
    currency: str,
    amount_minor: int,
    description: str,
    success_url: str,
    cancel_url: str,
    mode: str = "payment",
    interval: str = "",
) -> tuple[str, str]:
    if not settings.stripe_secret_key:
        raise BillingError("STRIPE_NOT_CONFIGURED", "Stripe is not configured.", 503)
    data = {
        "mode": mode,
        "success_url": success_url,
        "cancel_url": cancel_url,
        "client_reference_id": order_id,
        "metadata[order_id]": order_id,
        "metadata[plan_id]": plan_id,
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": currency.lower(),
        "line_items[0][price_data][unit_amount]": str(amount_minor),
        "line_items[0][price_data][product_data][name]": description,
    }
    if mode == "subscription":
        if interval not in {"month", "year"}:
            raise BillingError("PLAN_INVALID", "The subscription interval is invalid.", 400)
        data["line_items[0][price_data][recurring][interval]"] = interval
        # Renewal invoices carry the subscription metadata; the webhook uses
        # order_id to grant the monthly credit top-up.
        data["subscription_data[metadata][order_id]"] = order_id
        data["subscription_data[metadata][plan_id]"] = plan_id
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(
                STRIPE_API + "/checkout/sessions",
                data=data,
                headers={"Authorization": "Bearer " + settings.stripe_secret_key},
            )
    except httpx.HTTPError as exc:
        raise BillingError("STRIPE_UNAVAILABLE", "Stripe could not be reached.", 502) from exc
    payload = _json_or_none(response)
    if response.status_code >= 400 or not payload:
        raise BillingError("STRIPE_CHECKOUT_FAILED", "Stripe rejected the checkout request.", 502)
    url = payload.get("url")
    session_id = payload.get("id")
    if not isinstance(url, str) or not url.startswith("https://") or not isinstance(session_id, str):
        raise BillingError("STRIPE_CHECKOUT_FAILED", "Stripe returned an invalid checkout session.", 502)
    return session_id, url


async def create_paypal_order(
    settings: Settings,
    *,
    order_id: str,
    plan_id: str,
    currency: str,
    amount_minor: int,
    description: str,
    return_url: str,
    cancel_url: str,
) -> tuple[str, str]:
    if not settings.paypal_client_id or not settings.paypal_client_secret:
        raise BillingError("PAYPAL_NOT_CONFIGURED", "PayPal is not configured.", 503)
    base = paypal_api_base(settings)
    token = await _paypal_token(settings, base)
    body = {
        "intent": "CAPTURE",
        "purchase_units": [
            {
                "custom_id": order_id,
                "description": description,
                "amount": {"currency_code": currency, "value": amount_decimal(amount_minor)},
            }
        ],
        "application_context": {
            "return_url": return_url,
            "cancel_url": cancel_url,
            "user_action": "PAY_NOW",
        },
    }
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(
                base + "/v2/checkout/orders",
                json=body,
                headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise BillingError("PAYPAL_UNAVAILABLE", "PayPal could not be reached.", 502) from exc
    payload = _json_or_none(response)
    if response.status_code >= 400 or not payload:
        raise BillingError("PAYPAL_CHECKOUT_FAILED", "PayPal rejected the order request.", 502)
    paypal_order_id = payload.get("id")
    approval = next(
        (
            link.get("href")
            for link in payload.get("links") or []
            if isinstance(link, dict) and link.get("rel") == "approve"
        ),
        None,
    )
    if not isinstance(paypal_order_id, str) or not isinstance(approval, str) or not approval.startswith("https://"):
        raise BillingError("PAYPAL_CHECKOUT_FAILED", "PayPal returned an invalid order.", 502)
    return paypal_order_id, approval


async def capture_paypal_order(
    settings: Settings,
    paypal_order_id: str,
    *,
    expected_amount_minor: int,
    currency: str,
) -> dict[str, Any]:
    if not settings.paypal_client_id or not settings.paypal_client_secret:
        raise BillingError("PAYPAL_NOT_CONFIGURED", "PayPal is not configured.", 503)
    base = paypal_api_base(settings)
    token = await _paypal_token(settings, base)
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            captured = await client.post(
                base + "/v2/checkout/orders/" + paypal_order_id + "/capture",
                json={},
                headers=headers,
            )
            payload = _json_or_none(captured)
            if captured.status_code >= 400:
                fetched = await client.get(
                    base + "/v2/checkout/orders/" + paypal_order_id,
                    headers={"Authorization": "Bearer " + token},
                )
                payload = _json_or_none(fetched)
    except httpx.HTTPError as exc:
        raise BillingError("PAYPAL_UNAVAILABLE", "PayPal could not be reached.", 502) from exc
    if not payload:
        raise BillingError("PAYPAL_UNAVAILABLE", "PayPal returned an invalid order.", 502)
    if str(payload.get("status", "")).upper() != "COMPLETED":
        raise BillingError("PAYPAL_NOT_COMPLETED", "The PayPal order is not completed.", 422)
    unit = (payload.get("purchase_units") or [{}])[0]
    amount = unit.get("amount") or {}
    value = str(amount.get("value") or "")
    code = str(amount.get("currency_code") or "").upper()
    try:
        paid_minor = round(float(value) * 100)
    except ValueError as exc:
        raise BillingError("PAYPAL_AMOUNT_INVALID", "PayPal returned an invalid amount.", 502) from exc
    if paid_minor != expected_amount_minor or code != currency.upper():
        raise BillingError("PAYPAL_AMOUNT_MISMATCH", "The paid amount does not match the order.", 422)
    return {"id": payload.get("id"), "status": "COMPLETED", "amount_minor": paid_minor, "currency": code}


async def _paypal_token(settings: Settings, base: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(
                base + "/v1/oauth2/token",
                data={"grant_type": "client_credentials"},
                auth=(settings.paypal_client_id, settings.paypal_client_secret),
            )
    except httpx.HTTPError as exc:
        raise BillingError("PAYPAL_UNAVAILABLE", "PayPal could not be reached.", 502) from exc
    payload = _json_or_none(response)
    token = payload.get("access_token") if payload else None
    if response.status_code >= 400 or not isinstance(token, str) or not token:
        raise BillingError("PAYPAL_AUTH_FAILED", "PayPal rejected the credentials.", 502)
    return token


def _json_or_none(response: httpx.Response) -> dict[str, Any] | None:
    try:
        value = response.json()
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
