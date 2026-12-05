"""Optional vision observations for uploaded screenshots or video frames.

TrialLens core reporting works from the browser engine. Uploaded media needs a
vision model; when no vision provider is configured the upload path fails
closed with an explicit 503 instead of pretending to have seen the images.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..config import Settings


class VisionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


PROMPT_EN = """You are a first-time user looking at screenshots of a product demo.
Describe only what is visible. Return JSON with:
{"first_impression":"...", "visual_issues":[{"issue":"...","impact":"..."}],
 "flow_guess":["step 1","step 2"], "pricing_signals":["..."], "top3_hints":["..."]}.
No code jargon. Do not invent pages that are not shown."""

PROMPT_ZH = """你是一位第一次看产品演示截图的普通用户。只描述截图中真实可见的内容。
返回 JSON：{"first_impression":"...", "visual_issues":[{"issue":"...","impact":"..."}],
 "flow_guess":["步骤1","步骤2"], "pricing_signals":["..."], "top3_hints":["..."]}。
禁止代码黑话，不要编造截图里没有的页面。"""


def _data_url(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _clean(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def observe_frames(settings: Settings, frame_paths: list[Path], language: str) -> dict[str, Any]:
    if not settings.vision_ready:
        raise VisionError("VISION_NOT_CONFIGURED", "Uploaded media analysis needs a vision model.")
    if not frame_paths:
        raise VisionError("UPLOAD_NO_FRAMES", "No frames were available for analysis.")
    content: list[dict[str, Any]] = [
        {"type": "text", "text": PROMPT_ZH if language == "zh" else PROMPT_EN}
    ]
    for path in frame_paths[:5]:
        content.append({"type": "image_url", "image_url": {"url": _data_url(path)}})
    payload = {
        "model": settings.vision_model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.4,
        "max_tokens": 1200,
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        f"{settings.vision_base_url}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings.vision_api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.vision_timeout_seconds) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise VisionError("VISION_HTTP_ERROR", f"The vision model returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise VisionError("VISION_UNAVAILABLE", "The vision model could not be reached.") from exc
    try:
        raw = body["choices"][0]["message"]["content"]
        data = json.loads(raw)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise VisionError("VISION_BAD_OUTPUT", "The vision model did not return usable JSON.") from exc
    if not isinstance(data, dict):
        raise VisionError("VISION_BAD_OUTPUT", "The vision model returned a non-object payload.")
    issues = []
    for item in data.get("visual_issues") or []:
        if isinstance(item, dict) and item.get("issue"):
            issues.append(
                {
                    "issue": _clean(item.get("issue"), 200),
                    "impact": _clean(item.get("impact"), 240),
                }
            )
    return {
        "firstImpression": _clean(data.get("first_impression"), 800),
        "visualIssues": issues[:8],
        "flowGuess": [_clean(item, 120) for item in (data.get("flow_guess") or [])[:8]],
        "pricingSignals": [_clean(item, 160) for item in (data.get("pricing_signals") or [])[:8]],
        "top3Hints": [_clean(item, 160) for item in (data.get("top3_hints") or [])[:8]],
    }
