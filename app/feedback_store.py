"""Anonymous feedback inbox stored on the local filesystem.

Feedback is operator-private and deliberately stays on disk even when report
artefacts use object storage. Nothing here is exposed through a public list.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings

_INDEX_LOCK = threading.Lock()
_PREVIEW_CHARS = 80
_WHITESPACE_RE = re.compile(r"\s+")
_PAGE_RE = re.compile(r"/[A-Za-z0-9/_-]{0,199}")
_REPORT_ID_RE = re.compile(r"[0-9a-f]{32}")


def normalize_feedback_text(value: str) -> str:
    """Collapse whitespace and drop control characters the same way on both sides."""
    cleaned = "".join(ch for ch in (value or "") if ch.isprintable() or ch.isspace())
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def normalize_feedback_page(value: str) -> str:
    page = (value or "").strip().split("?", 1)[0].split("#", 1)[0]
    if not page.startswith("/") or page.startswith("//"):
        return "/"
    return page if _PAGE_RE.fullmatch(page) else "/"


def normalize_feedback_report_id(value: str | None) -> str | None:
    if value and _REPORT_ID_RE.fullmatch(value):
        return value
    return None


def resolve_feedback_root(settings: Settings) -> Path:
    """Return the local feedback root and keep production out of the app tree."""
    root = (settings.storage_root / "feedback").resolve()
    if settings.env == "production":
        app_dir = Path(__file__).resolve().parent.parent
        if root == app_dir or app_dir in root.parents:
            raise RuntimeError(
                "TrialLens feedback storage must live under TRIALLENS_STORAGE_ROOT "
                "outside the application directory"
            )
    return root


def save_feedback(
    settings: Settings,
    *,
    message: str,
    page: str,
    report_id: str | None,
    contact: str | None,
    language: str,
    ip_hash: str,
    user_agent: str,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    feedback_id = secrets.token_hex(16)
    root = resolve_feedback_root(settings)
    directory = root / now.strftime("%Y-%m-%d")
    directory.mkdir(parents=True, exist_ok=True)

    record: dict[str, Any] = {
        "schema": 1,
        "id": feedback_id,
        "createdAt": now.isoformat().replace("+00:00", "Z"),
        "language": language,
        "page": page,
        "reportId": report_id,
        "message": message,
        "contact": contact,
        "ipHash": ip_hash,
        "userAgent": user_agent[:200],
    }
    target = directory / f"feedback-{feedback_id}.json"
    temp = target.with_suffix(".json.tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(target)

    preview = message if len(message) <= _PREVIEW_CHARS else message[:_PREVIEW_CHARS] + "…"
    index_line = {
        "id": feedback_id,
        "createdAt": record["createdAt"],
        "language": language,
        "page": page,
        "reportId": report_id,
        "preview": preview,
        "hasContact": bool(contact),
    }
    index_path = root / "index.jsonl"
    with _INDEX_LOCK:
        with index_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(index_line, ensure_ascii=False) + "\n")
    return record
