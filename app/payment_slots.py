"""Six fixed payment slots shared with Pay-Maotang hosts.

TrialLens bills report packs and one monthly subscription through Stripe
today. PayPal stays unbound by default even when credentials are present, and
stablecoin slots stay empty until an on-chain adapter exists, so the UI skips
them rather than showing a dead payment button. Pay-Maotang upgrades can
therefore bind a new channel in this list without touching checkout code.
"""

from __future__ import annotations

from typing import Any

SLOT_IDS = ("slot_1", "slot_2", "slot_3", "slot_4", "slot_5", "slot_6")
PAYMENT_CHANNELS = ("stripe", "paypal", "usdt", "cusd")
BILLING_MODES = ("one_time", "subscription", "credits_pack")
STABLECOIN_ASSETS = ("USDT", "CUSD")
FORBIDDEN_PAYMENT_CHANNELS = ("alipay", "wechat", "wechat_pay", "wechatpay")
FORBIDDEN_PAYMENT_CURRENCIES = ("CNY",)


def _binding(channel: str, billing_modes: list[str]) -> dict[str, Any] | None:
    if channel not in PAYMENT_CHANNELS:
        raise ValueError(f"unsupported payment channel: {channel}")
    if channel in FORBIDDEN_PAYMENT_CHANNELS:
        raise ValueError(f"forbidden payment channel: {channel}")
    for mode in billing_modes:
        if mode not in BILLING_MODES:
            raise ValueError(f"unsupported billing mode: {mode}")
    return {"channel": channel, "billingModes": billing_modes}


def build_payment_slots(
    *,
    payments_ready: bool,
    stripe_ready: bool,
    paypal_ready: bool,
    paypal_slots_enabled: bool = False,
) -> list[dict[str, Any]]:
    """Returns exactly six slots; unbound entries are null and skipped."""
    entries = [
        _binding("stripe", ["one_time", "subscription"])
        if payments_ready and stripe_ready
        else None,
        _binding("paypal", ["one_time"])
        if payments_ready and paypal_ready and paypal_slots_enabled
        else None,
        None,
        None,
        None,
        None,
    ]
    return [
        {
            "id": slot_id,
            "channel": entries[index]["channel"] if entries[index] else None,
            "billingModes": list(entries[index]["billingModes"])
            if entries[index]
            else [],
        }
        for index, slot_id in enumerate(SLOT_IDS)
    ]


def active_payment_slots(slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [slot for slot in slots if slot.get("channel")]
