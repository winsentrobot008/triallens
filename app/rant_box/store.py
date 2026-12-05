"""Anonymous rant inbox stored on the TrialLens node's own storage root.

Rants are deliberately kept outside the report feedback store and outside the
SQLite business database. Nothing here is exposed through a public list.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_INDEX_LOCK = threading.Lock()
_PREVIEW_CHARS = 80


def resolve_rant_root(settings: Any) -> Path:
    """Return the local rant root, separate from the report feedback root."""
    override = os.environ.get("TRIALLENS_RANT_STORE_DIR", "").strip()
    if override:
        root = Path(override).expanduser().resolve()
    else:
        root = (Path(settings.storage_root) / "rant-box").resolve()

    if getattr(settings, "env", "development") == "production":
        app_dir = Path(__file__).resolve().parent.parent
        if root == app_dir or app_dir in root.parents:
            raise RuntimeError(
                "Rant feedback storage must live under TRIALLENS_STORAGE_ROOT "
                "outside the application directory"
            )
    return root


def save_rant(settings: Any, record: dict[str, Any]) -> None:
    root = resolve_rant_root(settings)
    day = str(record.get("createdAt", ""))[:10] or datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d")
    directory = root / day
    directory.mkdir(parents=True, exist_ok=True)

    target = directory / f"rant-{record['id']}.json"
    temp = target.with_suffix(".json.tmp")
    temp.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp.replace(target)

    message = str(record.get("message", ""))
    preview = message if len(message) <= _PREVIEW_CHARS else message[:_PREVIEW_CHARS] + "…"
    index_line = {
        "id": record["id"],
        "createdAt": record["createdAt"],
        "tag": record.get("tag"),
        "page": record.get("page", "/"),
        "locale": record.get("locale", "en"),
        "device": record.get("device", "unknown"),
        "preview": preview,
    }
    with _INDEX_LOCK:
        with (root / "index.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(index_line, ensure_ascii=False) + "\n")
