"""Minimal transactional email delivery for magic-link sign-in.

Uses only the standard library. Credentials come from Settings and are never
logged. When SMTP is not configured, development builds append the message to
a local outbox file instead of printing the link anywhere; production refuses.
"""

from __future__ import annotations

import json
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

from ..config import Settings


class MailError(RuntimeError):
    """Raised when a message cannot be delivered."""


def _build_message(settings: Settings, to_email: str, link: str, ttl_minutes: int) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = "TrialLens sign-in link / 登录链接"
    message["From"] = settings.smtp_from
    message["To"] = formataddr(("", to_email))
    message.set_content(
        "Use this one-time link to sign in to TrialLens. It expires in "
        f"{ttl_minutes} minutes.\n\n{link}\n\n"
        "If you did not request this, you can ignore this email.\n\n"
        "---\n\n"
        "使用此一次性链接登录 TrialLens，链接将在 "
        f"{ttl_minutes} 分钟后失效。\n\n{link}\n\n"
        "如果这不是你本人的操作，请忽略本邮件。\n"
    )
    return message


def send_login_email(settings: Settings, to_email: str, link: str, ttl_minutes: int) -> None:
    message = _build_message(settings, to_email, link, ttl_minutes)
    try:
        with smtplib.SMTP(
            settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds
        ) as client:
            if settings.smtp_starttls:
                client.starttls()
            if settings.smtp_user:
                client.login(settings.smtp_user, settings.smtp_password)
            client.send_message(message)
    except Exception as exc:  # smtplib raises a broad set of transport errors
        raise MailError("SMTP_DELIVERY_FAILED") from exc


def deliver_login_email(settings: Settings, to_email: str, link: str, ttl_minutes: int) -> str:
    """Deliver the sign-in link and report the transport that handled it."""
    if settings.smtp_ready:
        send_login_email(settings, to_email, link, ttl_minutes)
        return "smtp"
    if settings.env == "production":
        raise MailError("SMTP_NOT_CONFIGURED")
    outbox = settings.data_dir / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    record = {"to": to_email, "link": link, "ttl_minutes": ttl_minutes}
    with (outbox / "login-links.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return "outbox"
