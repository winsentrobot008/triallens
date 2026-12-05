"""TrialLens FastAPI application."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import re
import secrets
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from anyio import to_thread
from fastapi import FastAPI, File, Form, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db as db_module
from .config import Settings, get_settings, validate_production_settings
from .feedback_store import (
    normalize_feedback_page,
    normalize_feedback_report_id,
    normalize_feedback_text,
    resolve_feedback_root,
    save_feedback,
)
from .payment_slots import build_payment_slots
from .db import Store, new_id, now_iso
from .personas import DEFAULT_PERSONA, PERSONAS, get_persona
from .rant_box.router import build_rant_router
from .security import (
    RateLimiter,
    UrlRejected,
    hash_ip,
    safe_equal,
    signed_value,
    validate_target_url,
    verify_signed,
)
from .services.deepseek import LlmError, ReportWriter
from .services.engine_runner import EngineError, run_engine, shutdown_all, stage_label
from .services import billing
from .services.billing import BillingError
from .services.joint_reporting import assemble_joint_report
from .services.mailer import MailError, deliver_login_email
from .storage import Storage, StorageError, create_storage, report_key, report_prefix, upload_prefix
from .services.reporting import (
    assemble_report,
    render_markdown,
    render_report_html,
    report_json,
)
from .services.uploads import UploadError, load_upload, materialize_upload, save_upload
from .services.vision import VisionError, observe_frames

log = logging.getLogger("triallens")

VISITOR_COOKIE = "tl_visitor"
ACCOUNT_COOKIE = "tl_account"
ADMIN_COOKIE = "tl_admin"
ADMIN_TTL_SECONDS = 12 * 3600
LOGIN_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
REPORT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}$")
ALLOWED_EVENTS = {
    "hero_cta_click",
    "product_demo_start",
    "checkout_modal_open",
    "payment_submit_attempt",
    "report_view",
    "share_link_copy",
    "waitlist_submit",
}

PRICING = [
    {
        "id": "single",
        "reports": 1,
        "period": "one-time",
        "billingModel": "one_time",
        "providers": ["stripe", "paypal"],
        "checkout": True,
        "price": {"usd": 4.9, "eur": 4.5, "sek": 49},
        "name": {"en": "Single report", "zh": "单次报告"},
        "summary": {
            "en": "One full trial report for a launch, a client or a quick check.",
            "zh": "一次完整试用报告，适合上线前检查或给客户看。",
        },
    },
    {
        "id": "creator",
        "reports": 10,
        "period": "one-time",
        "billingModel": "one_time",
        "providers": ["stripe", "paypal"],
        "checkout": True,
        "price": {"usd": 9.9, "eur": 8.9, "sek": 99},
        "name": {"en": "Creator pack", "zh": "创作者 10 次包"},
        "summary": {
            "en": "Ten reports for freelancers and solo founders shipping often.",
            "zh": "10 次报告，适合经常上线的独立开发者与自由职业者。",
        },
    },
    {
        "id": "creator_monthly",
        "reports": 10,
        "period": "month",
        "billingModel": "subscription",
        "providers": ["stripe"],
        "checkout": True,
        "price": {"usd": 9.9, "eur": 8.9, "sek": 99},
        "name": {"en": "Creator monthly", "zh": "创作者月付包"},
        "summary": {
            "en": "Ten reports every month for teams that ship often. Renews monthly; cancel anytime.",
            "zh": "每月 10 次报告，适合经常上线的团队。按月续费，可随时取消。",
        },
    },
    {
        "id": "studio",
        "reports": 30,
        "period": "month",
        "billingModel": "subscription",
        "providers": ["stripe"],
        "checkout": False,
        "comingSoon": True,
        "price": {"usd": 19.9, "eur": 17.9, "sek": 199},
        "name": {"en": "Studio monthly", "zh": "独立开发者月包"},
        "summary": {
            "en": "Thirty reports each month for teams reviewing every release.",
            "zh": "每月 30 次报告，适合每次发版都要复查的团队。",
        },
    },
]


class TrialRequest(BaseModel):
    url: str | None = None
    persona: str = DEFAULT_PERSONA
    personas: list[str] | None = None
    language: str = "en"
    customGoal: str = Field(default="", max_length=200)
    mode: str = "url"
    uploadId: str | None = None


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    personaId: str | None = None


class ShareRequest(BaseModel):
    enabled: bool


class WaitlistRequest(BaseModel):
    email: str
    language: str = "en"


class EventRequest(BaseModel):
    name: str
    path: str = ""
    lang: str = "en"
    product: str = ""
    method: str = ""


class AdminLoginRequest(BaseModel):
    username: str
    password: str


class CheckoutRequest(BaseModel):
    plan_id: str
    currency: str = "USD"
    provider: str = "stripe"


class ConfirmRequest(BaseModel):
    order_id: str


class MagicLinkRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class ClaimRequest(BaseModel):
    confirm: bool = False


class FeedbackRequest(BaseModel):
    message: str = ""
    page: str = ""
    reportId: str | None = None
    contact: str = ""
    language: str = "en"
    website: str = ""


def _error(status: int, code: str, detail: str, legacy_code: str | None = None) -> JSONResponse:
    payload: dict[str, Any] = {"ok": False, "code": code, "detail": detail}
    if legacy_code:
        # Clients shipped before the 402 alignment check the old code; keep it
        # visible without changing the canonical status/code contract.
        payload["legacy_code"] = legacy_code
    return JSONResponse(payload, status_code=status)


def _copy_set_cookie(target: Response, source: Response) -> Response:
    for header, value in source.headers.items():
        if header.lower() == "set-cookie":
            target.headers.append("set-cookie", value)
    return target


def _client_ip(request: Request, settings: Settings) -> str:
    if settings.trust_proxy:
        forwarded = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _origin_allowed(origin: str, request: Request, settings: Settings) -> bool:
    allowed = {settings.public_base_url}
    host = request.headers.get("host", "")
    if host:
        allowed.add(f"http://{host}")
        allowed.add(f"https://{host}")
    if settings.env != "production":
        allowed.add(f"http://127.0.0.1:{settings.port}")
        allowed.add(f"http://localhost:{settings.port}")
    return origin.rstrip("/") in {item.rstrip("/") for item in allowed}


def _issue_visitor(response: Response, store: Store, settings: Settings) -> str:
    visitor_id = new_id()
    store.ensure_visitor(visitor_id)
    response.set_cookie(
        VISITOR_COOKIE,
        signed_value(settings.cookie_secret, visitor_id),
        max_age=180 * 24 * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
        path="/",
    )
    return visitor_id


def _visitor_id(request: Request) -> str | None:
    value = verify_signed(
        request.app.state.settings.cookie_secret,
        request.cookies.get(VISITOR_COOKIE, ""),
    )
    if value and REPORT_ID_RE.fullmatch(value):
        return value
    return None


def _is_admin(request: Request, settings: Settings) -> bool:
    token = request.cookies.get(ADMIN_COOKIE, "")
    value = verify_signed(settings.cookie_secret, token)
    if not value or not value.startswith("admin:"):
        return False
    try:
        expiry = int(value.split(":", 1)[1])
    except ValueError:
        return False
    return expiry > int(datetime.now(timezone.utc).timestamp())


def _bearer_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        return ""
    return authorization[7:].strip()


def _bearer_authorized(request: Request, settings: Settings) -> bool:
    token = _bearer_token(request)
    return bool(token) and any(safe_equal(token, key) for key in settings.api_keys)


def _machine_visitor_id(settings: Settings, token: str) -> str:
    return f"api-{hash_ip(settings.ip_hash_salt, token)[:16]}"


def _identity(
    request: Request, response: Response, store: Store, settings: Settings
) -> tuple[str, bool]:
    visitor_id = _visitor_id(request)
    if not visitor_id or store.get_visitor(visitor_id) is None:
        visitor_id = _issue_visitor(response, store, settings)
    return visitor_id, _is_admin(request, settings)


def _session_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _account(request: Request, store: Store, settings: Settings) -> dict[str, Any] | None:
    token = verify_signed(settings.cookie_secret, request.cookies.get(ACCOUNT_COOKIE, ""))
    if not token or not LOGIN_TOKEN_RE.fullmatch(token):
        return None
    return store.account_for_session(_session_hash(token))


def _can_access(
    row: dict[str, Any], visitor_id: str, account: dict[str, Any] | None, admin: bool
) -> bool:
    if admin:
        return True
    owner_account = str(row.get("account_id") or "")
    if owner_account:
        return bool(account) and str(account["id"]) == owner_account
    return str(row.get("visitor_id") or "") == visitor_id


def _set_account_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        ACCOUNT_COOKIE,
        signed_value(settings.cookie_secret, token),
        max_age=settings.account_session_days * 24 * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
        path="/",
    )


def _clear_account_cookie(response: Response) -> None:
    response.delete_cookie(ACCOUNT_COOKIE, path="/")


def _auth_redirect(state: str) -> RedirectResponse:
    response = RedirectResponse(f"/?auth={state}#pricing", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _load_report_json(storage: Storage, report_id: str) -> dict[str, Any] | None:
    if not REPORT_ID_RE.fullmatch(report_id):
        return None
    raw = storage.get_bytes(report_key(report_id, "report.json"))
    if raw is None:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def _report_personas(report: dict[str, Any], row: dict[str, Any]) -> list[dict[str, str]]:
    personas = []
    for audit in report.get("audits") or []:
        persona = audit.get("persona") or {}
        if persona.get("id"):
            personas.append({"id": persona.get("id"), "name": persona.get("name", ""), "tagline": persona.get("tagline", "")})
    if personas:
        return personas
    persona = report.get("persona") or {}
    return [
        {
            "id": persona.get("id") or row.get("persona") or DEFAULT_PERSONA,
            "name": persona.get("name", ""),
            "tagline": persona.get("tagline", ""),
        }
    ]


def _row_persona_ids(row: dict[str, Any]) -> list[str]:
    try:
        values = json.loads(row.get("personas") or "[]")
    except (TypeError, ValueError):
        values = []
    if isinstance(values, list) and values:
        return [str(value) for value in values]
    return [str(row.get("persona") or DEFAULT_PERSONA)]


def _ask_suggestions(language: str) -> list[str]:
    if language == "zh":
        return ["最大的流失卡点是什么？", "如果改掉这个卡点，你会下单吗？", "你会先改哪一件事？"]
    return ["Where would you leave first?", "If that friction were fixed, would you buy?", "What would you fix first?"]


def _evidence_with_index(report: dict[str, Any], persona_id: str, evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    source = report
    for audit in report.get("audits") or []:
        if (audit.get("persona") or {}).get("id") == persona_id:
            source = audit
            break
    journey = source.get("journey") or []
    result = []
    for item in evidence[:3]:
        step = str(item.get("step") or "").strip()
        label = str(item.get("label") or "").strip()
        step_index = None
        for index, entry in enumerate(journey):
            entry_step = str(entry.get("step") or "")
            if step and (step.lower() in entry_step.lower() or entry_step.lower() in step.lower()):
                step_index = index + 1
                break
        result.append({"label": label, "step": step, "stepIndex": step_index})
    return result


def _delete_prefix(storage: Storage, prefix: str) -> None:
    try:
        storage.delete_prefix(prefix)
    except StorageError as exc:
        # A storage outage must not leave a report stuck in "running" or block
        # startup cleanup; the operator can retry the prefix later.
        log.warning("storage cleanup failed for %s: %s", prefix, exc.code)


def _remove_report_files(storage: Storage, report: dict[str, Any]) -> None:
    report_id = str(report.get("id", ""))
    if REPORT_ID_RE.fullmatch(report_id):
        _delete_prefix(storage, report_prefix(report_id))
    upload_id = str(report.get("upload_id") or "")
    if REPORT_ID_RE.fullmatch(upload_id):
        _delete_prefix(storage, upload_prefix(upload_id))


def _recover_interrupted(store: Store, storage: Storage) -> None:
    for report in store.list_active_reports():
        store.fail_report(report["id"], "INTERRUPTED", "The service restarted before the report finished.")
        store.refund_trial(report["id"], "interrupted_refund")
        _remove_report_files(storage, report)


def _purge_expired(settings: Settings, store: Store, storage: Storage) -> None:
    cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=settings.report_retention_days)).isoformat()
    for report in store.purge_reports_before(cutoff_iso):
        _remove_report_files(storage, report)
    for upload_id in store.purge_orphan_uploads(cutoff_iso):
        _delete_prefix(storage, upload_prefix(upload_id))


def _sweep_work_dir(settings: Settings) -> None:
    root = settings.work_dir
    root.mkdir(parents=True, exist_ok=True)
    for entry in root.iterdir():
        try:
            if entry.is_symlink() or entry.is_file():
                entry.unlink()
            elif entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            log.warning("could not clean stale work path %s", entry)


def _cleanup(settings: Settings, store: Store, storage: Storage) -> None:
    if settings.queue_mode != "worker":
        _recover_interrupted(store, storage)
    _purge_expired(settings, store, storage)


def _upload_facts(
    settings: Settings,
    storage: Storage,
    *,
    upload_id: str,
    language: str,
    work_dir: Path,
) -> dict[str, Any]:
    upload = load_upload(storage, upload_id)
    if upload is None:
        raise UploadError("UPLOAD_NOT_FOUND", "The uploaded demo could not be found.")
    frame_paths = materialize_upload(storage, upload, work_dir)
    observations = observe_frames(settings, frame_paths, language)
    shots_dir = work_dir / "screenshots"
    shots_dir.mkdir(parents=True, exist_ok=True)
    zh = language == "zh"
    screenshots = []
    for index, frame in enumerate(frame_paths[:5], start=1):
        target = shots_dir / f"{index:02d}-upload{frame.suffix}"
        shutil.copyfile(frame, target)
        screenshots.append(
            {
                "file": target.name,
                "label": f"上传帧 {index}" if zh else f"Uploaded frame {index}",
                "caption": "上传演示视频 / 截图中的一帧" if zh else "Frame from the uploaded product demo",
            }
        )
    timeline = [
        {
            "atSeconds": float(index * 2),
            "phase": "upload",
            "action": f"Viewed demo frame {index}",
            "detail": "Uploaded screenshot or video frame reviewed by the vision observer.",
            "waitSeconds": 0.0,
        }
        for index in range(1, len(screenshots) + 1)
    ]
    return {
        "schema": "triallens.facts/1",
        "target": "Uploaded product demo",
        "mode": "upload",
        "pages": [
            {
                "path": "upload",
                "title": upload.get("sourceName") or "Uploaded product demo",
                "status": 200,
                "headings": [],
                "textExcerpt": observations.get("firstImpression", ""),
                "timing": {},
                "layout": {},
                "visual": {},
                "interactions": [],
            }
        ],
        "timeline": timeline,
        "personaObservations": [
            observation
            for observation in [
                *observations.get("flowGuess", []),
                *observations.get("pricingSignals", []),
            ][:10]
        ],
        "screenshots": screenshots,
        "blockers": [],
        "visionObservations": observations,
    }


def _seconds_since(stamp: object) -> float:
    try:
        created = datetime.fromisoformat(str(stamp))
    except ValueError:
        return 0.0
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - created).total_seconds()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    validate_production_settings(settings)
    if settings.env == "production" and not settings.trust_proxy:
        log.warning(
            "TRIALLENS_TRUST_PROXY is disabled in production; per-IP limits may "
            "see the tunnel address instead of the visitor"
        )
    settings.work_dir.mkdir(parents=True, exist_ok=True)
    store = Store(settings.db_path, settings.database_url)
    storage = create_storage(settings)
    feedback_root = resolve_feedback_root(settings)
    feedback_root.mkdir(parents=True, exist_ok=True)
    log.info("feedback storage root: %s", feedback_root)
    writer = ReportWriter(settings)
    limiter = RateLimiter()
    executor = ThreadPoolExecutor(max_workers=max(1, settings.max_concurrent_jobs), thread_name_prefix="triallens")
    active_jobs = 0
    active_lock = threading.Lock()

    def _run_report(report_id: str) -> None:
        nonlocal active_jobs
        with active_lock:
            active_jobs += 1
        try:
            process_report(report_id)
        finally:
            with active_lock:
                active_jobs -= 1

    def _active_job_count() -> int:
        with active_lock:
            return active_jobs

    def process_report(report_id: str) -> None:
        row = store.get_report(report_id)
        if row is None or row["status"] == "failed":
            return
        if _seconds_since(row["created_at"]) > settings.queue_max_wait_seconds:
            store.fail_report(report_id, "REPORT_QUEUE_TIMEOUT", "The review waited too long in the queue.")
            store.refund_trial(report_id, "queue_timeout")
            return
        language = row["language"]
        upload_id = str(row.get("upload_id") or "")
        work_dir = Path(tempfile.mkdtemp(prefix=f"triallens-{report_id[:8]}-", dir=str(settings.work_dir)))
        try:
            persona_ids = json.loads(row.get("personas") or "[]")
        except (TypeError, ValueError):
            persona_ids = []
        selected = [get_persona(persona_id) for persona_id in persona_ids]
        selected = [persona for persona in selected if persona is not None]
        if not selected:
            selected = [get_persona(row["persona"]) or PERSONAS[DEFAULT_PERSONA]]
        is_joint = row["mode"] == "joint" or len(selected) > 1
        persona = selected[0]

        def progress(stage: int, label: str, detail: str) -> None:
            store.update_report(report_id, status="running", stage=stage, stage_label=label)

        def run_group(group: list[Any], group_dir: Path) -> dict[str, Any]:
            representative = next((item for item in group if item.id == "paid-buyer"), group[0])
            viewport = representative.browser.get("viewport", {"width": 1280, "height": 800})
            return run_engine(
                settings,
                report_dir=group_dir,
                target_url=row["target_url"],
                persona_id=representative.id,
                language=language,
                custom_goal=row["custom_goal"],
                max_pages=max(item.max_pages for item in group),
                viewport=viewport if isinstance(viewport, dict) else {"width": 1280, "height": 800},
                is_mobile=bool(representative.browser.get("isMobile")),
                patience_seconds=representative.patience_seconds,
                on_progress=progress,
            )

        def run_joint_facts() -> tuple[dict[str, dict[str, Any]], dict[str, Any], Path]:
            mobile = [item for item in selected if item.browser.get("isMobile")]
            desktop = [item for item in selected if not item.browser.get("isMobile")]
            facts_by_persona: dict[str, dict[str, Any]] = {}
            primary: dict[str, Any] | None = None
            primary_dir = work_dir
            if desktop:
                facts = run_group(desktop, work_dir)
                primary = facts
                for item in desktop:
                    facts_by_persona[item.id] = facts
            if mobile:
                mobile_dir = work_dir / "mobile" if desktop else work_dir
                facts = run_group(mobile, mobile_dir)
                if primary is None:
                    primary = facts
                    primary_dir = mobile_dir
                for item in mobile:
                    facts_by_persona[item.id] = facts
            if primary is None:
                raise EngineError("ENGINE_NO_PAGES", "No reviewer group could be audited.")
            return facts_by_persona, primary, primary_dir

        try:
            store.update_report(report_id, status="running", stage=1, stage_label=stage_label(1, language))
            if row["mode"] == "upload":
                facts_dir = work_dir
                facts = _upload_facts(
                    settings,
                    storage,
                    upload_id=upload_id,
                    language=language,
                    work_dir=work_dir,
                )
                store.update_report(report_id, stage=4, stage_label=stage_label(4, language))
            elif is_joint:
                facts_by_persona, primary_facts, facts_dir = run_joint_facts()
                facts = primary_facts
                store.update_report(report_id, stage=4, stage_label=stage_label(4, language))
            else:
                viewport = persona.browser.get("viewport", {"width": 1280, "height": 800})
                facts_dir = work_dir
                facts = run_engine(
                    settings,
                    report_dir=work_dir,
                    target_url=row["target_url"],
                    persona_id=persona.id,
                    language=language,
                    custom_goal=row["custom_goal"],
                    max_pages=persona.max_pages,
                    viewport=viewport if isinstance(viewport, dict) else {"width": 1280, "height": 800},
                    is_mobile=bool(persona.browser.get("isMobile")),
                    patience_seconds=persona.patience_seconds,
                    on_progress=progress,
                )
                store.update_report(report_id, stage=4, stage_label=stage_label(4, language))

            if is_joint:
                audits: list[dict[str, Any]] = []
                failed_personas: list[str] = []
                usages: list[dict[str, Any]] = []
                for item in selected:
                    item_facts = facts_by_persona[item.id]
                    try:
                        narrative = writer.write(
                            target=row["target_url"],
                            persona=item,
                            language=language,
                            custom_goal=row["custom_goal"],
                            facts=item_facts,
                        )
                    except LlmError as exc:
                        log.warning("joint audit %s failed persona %s: %s", report_id, item.id, exc.code)
                        failed_personas.append(item.id)
                        continue
                    persona_public = {
                        "id": item.id,
                        "name": item.name_zh if language == "zh" else item.name_en,
                        "tagline": item.tagline_zh if language == "zh" else item.tagline_en,
                    }
                    audits.append(
                        {
                            "persona": persona_public,
                            "personaId": item.id,
                            "score": narrative.data["score"],
                            "verdict": narrative.data["verdict"],
                            "firstImpression": narrative.data["first_impression"],
                            "journey": narrative.data["journey"],
                            "churnPoints": narrative.data["churn_points"],
                            "retentionMoments": narrative.data["retention_moments"],
                            "visualFindings": narrative.data["visual_findings"],
                            "top3": narrative.data["top3"],
                            "closingQuote": narrative.data.get("closing_quote", ""),
                            "churn_points": narrative.data["churn_points"],
                            "retention_moments": narrative.data["retention_moments"],
                            "visual_findings": narrative.data["visual_findings"],
                        }
                    )
                    usages.append(narrative.usage)
                if len(audits) < 2:
                    raise LlmError("JOINT_INSUFFICIENT", "At least two reviewers must finish a joint audit.")
                joint = writer.write_joint(target=row["target_url"], audits=audits, language=language)
                report = assemble_joint_report(
                    report_id=report_id,
                    created_at=row["created_at"],
                    target_url=row["target_url"],
                    language=language,
                    personas=[
                        {
                            "id": item.id,
                            "name": item.name_zh if language == "zh" else item.name_en,
                            "tagline": item.tagline_zh if language == "zh" else item.tagline_en,
                        }
                        for item in selected
                        if item.id not in failed_personas
                    ],
                    audits=audits,
                    comparison=joint.data,
                    facts=facts,
                    usage={"audits": usages, "comparison": joint.usage},
                    partial=bool(failed_personas),
                    failed_personas=failed_personas,
                )
                partial = 1 if failed_personas else 0
            else:
                narrative = writer.write(
                    target=row["target_url"],
                    persona=persona,
                    language=language,
                    custom_goal=row["custom_goal"],
                    facts=facts,
                )
                report = assemble_report(
                    report_id=report_id,
                    created_at=row["created_at"],
                    target_url=row["target_url"],
                    persona=persona,
                    language=language,
                    mode=row["mode"],
                    narrative=narrative.data,
                    facts=facts,
                    usage=narrative.usage,
                )
                partial = 0

            for shot in facts.get("screenshots") or []:
                file_name = str(shot.get("file") or "")
                local_path = facts_dir / "screenshots" / file_name
                if file_name and local_path.is_file():
                    storage.put_bytes(
                        report_key(report_id, "screenshots", file_name),
                        local_path.read_bytes(),
                        mimetypes.guess_type(file_name)[0] or "image/png",
                    )
            storage.put_bytes(
                report_key(report_id, "report.json"),
                report_json(report).encode("utf-8"),
                "application/json",
            )
            storage.put_bytes(
                report_key(report_id, "report.md"),
                render_markdown(report, settings.public_base_url).encode("utf-8"),
                "text/markdown; charset=utf-8",
            )
            store.update_report(
                report_id,
                status="completed",
                stage=4,
                stage_label=stage_label(4, language),
                score=report["score"],
                partial=partial,
                completed_at=db_module.now_iso(),
            )
            if facts.get("degraded"):
                store.refund_trial(report_id, "degraded_report_refund")
            if is_joint and failed_personas:
                store.refund_trial(report_id, "joint_partial_refund")
        except (EngineError, LlmError, VisionError, UploadError) as exc:
            code = getattr(exc, "code", "REPORT_FAILED")
            log.warning("report %s failed: %s", report_id, code)
            _delete_prefix(storage, report_prefix(report_id))
            if upload_id:
                _delete_prefix(storage, upload_prefix(upload_id))
            store.fail_report(report_id, code, str(exc))
            store.refund_trial(report_id, f"failed_{code.lower()}")
        except Exception as exc:  # outer boundary: report a failure, never fake success
            log.exception("report %s failed unexpectedly", report_id)
            _delete_prefix(storage, report_prefix(report_id))
            if upload_id:
                _delete_prefix(storage, upload_prefix(upload_id))
            store.fail_report(report_id, "REPORT_FAILED", type(exc).__name__)
            store.refund_trial(report_id, "failed_unexpected")
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    async def retention_loop() -> None:
        interval = max(300, settings.cleanup_interval_seconds)
        while True:
            await asyncio.sleep(interval)
            try:
                await asyncio.to_thread(_purge_expired, settings, store, storage)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("retention cleanup failed")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _sweep_work_dir(settings)
        _cleanup(settings, store, storage)
        retention_task = asyncio.create_task(retention_loop())
        try:
            yield
        finally:
            retention_task.cancel()
            try:
                await retention_task
            except asyncio.CancelledError:
                pass
            executor.shutdown(wait=False, cancel_futures=True)
            deadline = time.monotonic() + settings.shutdown_grace_seconds
            while _active_job_count() > 0 and time.monotonic() < deadline:
                await asyncio.sleep(0.2)
            shutdown_all()

    app = FastAPI(title="TrialLens", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.store = store
    app.state.storage = storage
    app.state.process_report = process_report

    @app.exception_handler(StorageError)
    async def storage_unavailable(request: Request, exc: StorageError):
        log.warning("storage request failed on %s: %s", request.url.path, exc.code)
        return _error(503, "STORAGE_UNAVAILABLE", "Report storage is temporarily unavailable.")

    @app.exception_handler(RequestValidationError)
    async def request_invalid(request: Request, exc: RequestValidationError):
        return _error(422, "VALIDATION_ERROR", "Check the submitted fields and try again.")

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin", "")
            if origin and not _origin_allowed(origin, request, settings):
                return _error(403, "ORIGIN_BLOCKED", "The request origin is not allowed.")
            if request.url.path != "/api/uploads":
                length = request.headers.get("content-length")
                if length and length.isdigit() and int(length) > 1_000_000:
                    return _error(413, "BODY_TOO_LARGE", "The request body is too large.")
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), camera=(), microphone=(), accelerometer=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; connect-src 'self'; font-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        return response

    # Pages ------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        response = HTMLResponse((settings.static_dir / "index.html").read_text(encoding="utf-8"))
        _identity(request, response, store, settings)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/privacy", response_class=HTMLResponse)
    @app.get("/terms", response_class=HTMLResponse)
    @app.get("/refund", response_class=HTMLResponse)
    async def legal(request: Request):
        path = request.url.path.strip("/")
        response = HTMLResponse((settings.static_dir / f"{path}.html").read_text(encoding="utf-8"))
        _identity(request, response, store, settings)
        return response

    @app.get("/admin", response_class=HTMLResponse)
    async def admin_page(request: Request):
        response = HTMLResponse((settings.static_dir / "admin.html").read_text(encoding="utf-8"))
        _identity(request, response, store, settings)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @app.get("/health")
    async def health():
        try:
            store.ping()
        except Exception:
            log.exception("health check database ping failed")
            return JSONResponse(
                {"ok": False, "service": "triallens", "databaseReady": False},
                status_code=503,
            )
        return {
            "ok": True,
            "service": "triallens",
            "databaseReady": True,
            "llmReady": settings.llm_ready,
            "visionReady": settings.vision_ready,
            "paymentsReady": settings.payments_ready,
        }

    @app.get("/llms.txt", response_class=PlainTextResponse)
    async def llms_txt():
        return PlainTextResponse((settings.static_dir / "llms.txt").read_text(encoding="utf-8"))

    @app.get("/openapi.yaml")
    async def openapi_yaml():
        return FileResponse(settings.static_dir / "openapi.yaml", media_type="application/yaml")

    # Config -----------------------------------------------------------
    @app.get("/api/config")
    async def config(request: Request):
        return {
            "ok": True,
            "personas": [persona.as_dict() for persona in PERSONAS.values()],
            "pricing": PRICING,
            "freeTrial": {
                "perVisitor": settings.free_trials_per_visitor,
                "perIpDay": settings.free_trials_per_ip_day,
                "dailyCap": settings.daily_trial_cap,
            },
            "payments": {
                "ready": settings.payments_ready,
                "stripe": settings.stripe_ready,
                "stripePublishable": bool(settings.stripe_publishable_key),
                "paypal": settings.paypal_ready,
                "methods": [
                    name
                    for name, ready in (
                        ("stripe", settings.stripe_ready),
                        ("paypal", settings.paypal_ready),
                    )
                    if ready
                ],
                "slots": build_payment_slots(
                    payments_ready=settings.payments_ready,
                    stripe_ready=settings.stripe_ready,
                    paypal_ready=settings.paypal_ready,
                ),
                "currencies": ["USD", "EUR", "SEK"],
                "refundDays": 14,
                "plans": ["single", "creator", "creator_monthly"],
            },
            "uploads": {
                "ready": settings.vision_ready,
                "maxMb": settings.max_upload_mb,
            },
            "joint": {
                "maxPersonas": settings.joint_max_personas,
                "defaultPersonas": list(settings.joint_default_personas),
            },
            "followup": {
                "maxRounds": settings.followup_max_rounds,
                "maxQuestionChars": settings.followup_max_question_chars,
            },
            "retentionDays": settings.report_retention_days,
            "storage": {"driver": settings.storage_driver},
            "auth": {
                "email": settings.smtp_ready or settings.env != "production",
                "smtp": settings.smtp_ready,
            },
            "adminReady": settings.admin_ready,
        }

    # Auth -------------------------------------------------------------
    @app.post("/api/auth/magic-link")
    async def auth_magic_link(request: Request, body: MagicLinkRequest):
        if not settings.smtp_ready and settings.env == "production":
            return _error(503, "EMAIL_NOT_AVAILABLE", "Email sign-in is not available right now.")
        email = body.email.strip().lower()
        if not EMAIL_RE.fullmatch(email):
            return _error(422, "EMAIL_INVALID", "Enter a valid email address.")
        ip = _client_ip(request, settings)
        if not limiter.allow(f"magic:{ip}", 5, 3600):
            return _error(429, "RATE_LIMITED", "Too many sign-in emails. Try again later.")
        token = secrets.token_urlsafe(32)
        expires = (
            datetime.now(timezone.utc) + timedelta(minutes=settings.magic_link_ttl_minutes)
        ).isoformat()
        store.create_login_token(
            email=email, token_hash=_session_hash(token), expires_at=expires
        )
        link = f"{settings.public_base_url}/auth/verify?token={token}"
        try:
            await to_thread.run_sync(
                deliver_login_email, settings, email, link, settings.magic_link_ttl_minutes
            )
        except MailError as exc:
            log.warning("magic link delivery failed: %s", exc)
            return _error(
                503,
                "EMAIL_DELIVERY_FAILED",
                "The sign-in email could not be sent. Try again later.",
            )
        return {"ok": True, "sent": True, "expiresIn": settings.magic_link_ttl_minutes * 60}

    @app.get("/auth/verify")
    async def auth_verify(token: str = ""):
        token = token.strip()
        if not LOGIN_TOKEN_RE.fullmatch(token):
            return _auth_redirect("invalid")
        email = store.consume_login_token(_session_hash(token))
        if not email:
            return _auth_redirect("invalid")
        account = store.ensure_account(email)
        session_token = secrets.token_urlsafe(32)
        expires = (
            datetime.now(timezone.utc) + timedelta(days=settings.account_session_days)
        ).isoformat()
        store.create_account_session(
            account_id=str(account["id"]),
            session_hash=_session_hash(session_token),
            expires_at=expires,
        )
        response = _auth_redirect("ok")
        _set_account_cookie(response, settings, session_token)
        return response

    @app.get("/api/auth/me")
    async def auth_me(request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        state = store.visitor_claim_state(visitor_id)
        summary = store.billing_summary(visitor_id, str(account["id"]) if account else None)
        payload = {
            "ok": True,
            "signedIn": bool(account),
            "email": str(account["email"]) if account else None,
            "admin": admin,
            "paidCredits": summary["paid_credits"],
            "claimable": {
                "available": bool(state["paid_credits"] or state["reports"] or state["orders"])
                and not bool(state["account_id"]),
                "paidCredits": state["paid_credits"],
                "reports": state["reports"],
                "orders": state["orders"],
            },
        }
        return _copy_set_cookie(JSONResponse(payload), response)

    @app.post("/api/auth/claim")
    async def auth_claim(request: Request, body: ClaimRequest):
        response = JSONResponse({"ok": True})
        visitor_id, _admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        if account is None:
            return _error(401, "NOT_SIGNED_IN", "Sign in to claim your credits.")
        if not body.confirm:
            return _error(400, "CONFIRM_REQUIRED", "Confirm the claim first.")
        ip = _client_ip(request, settings)
        if not limiter.allow(f"claim:{ip}", 10, 3600):
            return _error(429, "RATE_LIMITED", "Too many claim attempts. Try again later.")
        try:
            result = store.claim_visitor(
                account_id=str(account["id"]), visitor_id=visitor_id
            )
        except ValueError:
            return _error(
                409,
                "VISITOR_CLAIMED",
                "This browser's credits already belong to another account.",
            )
        if result is None:
            return _error(404, "ACCOUNT_NOT_FOUND", "Account not found.")
        return _copy_set_cookie(JSONResponse({"ok": True, **result}), response)

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request):
        token = verify_signed(settings.cookie_secret, request.cookies.get(ACCOUNT_COOKIE, ""))
        if token and LOGIN_TOKEN_RE.fullmatch(token):
            store.delete_account_session(_session_hash(token))
        response = JSONResponse({"ok": True})
        _clear_account_cookie(response)
        return response

    # Billing ----------------------------------------------------------
    @app.post("/api/billing/checkout")
    async def billing_checkout(request: Request, body: CheckoutRequest):
        response = JSONResponse({"ok": True})
        visitor_id, _admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        ip = _client_ip(request, settings)
        if not limiter.allow(f"billing:{ip}", 10, 3600):
            return _error(429, "RATE_LIMITED", "Too many checkout attempts. Try again later.")
        if not settings.payments_ready:
            return _error(503, "PAYMENTS_NOT_READY", "Checkout is not open yet.")
        provider = body.provider.strip().lower()
        if provider not in billing.PROVIDERS:
            return _error(422, "PROVIDER_INVALID", "Choose stripe or paypal.")
        if provider == "stripe" and not settings.stripe_ready:
            return _error(503, "STRIPE_NOT_CONFIGURED", "Stripe is not configured.")
        if provider == "paypal" and not settings.paypal_ready:
            return _error(503, "PAYPAL_NOT_CONFIGURED", "PayPal is not configured.")
        try:
            plan = billing.resolve_plan(body.plan_id, body.currency)
        except BillingError as exc:
            return _error(exc.status, exc.code, str(exc))
        if plan["mode"] == "subscription" and provider != "stripe":
            return _error(
                422,
                "PROVIDER_UNSUPPORTED",
                "Monthly subscriptions are available with Stripe only.",
            )

        order_id = new_id()
        store.create_billing_order(
            order_id=order_id,
            visitor_id=visitor_id,
            plan_id=plan["plan_id"],
            credits_total=plan["credits"],
            currency=plan["currency"],
            amount_minor=plan["amount_minor"],
            provider=provider,
            account_id=str(account["id"]) if account else None,
        )
        success_url = f"{settings.public_base_url}/?billing=success&order={order_id}"
        paypal_return_url = f"{settings.public_base_url}/?billing=paypal&order={order_id}"
        cancel_url = f"{settings.public_base_url}/?billing=cancel&order={order_id}"
        try:
            if provider == "stripe":
                provider_ref, checkout_url = await billing.create_stripe_checkout(
                    settings,
                    order_id=order_id,
                    plan_id=plan["plan_id"],
                    currency=plan["currency"],
                    amount_minor=plan["amount_minor"],
                    description=plan["name"]["en"],
                    success_url=success_url,
                    cancel_url=cancel_url,
                    mode=plan["mode"],
                    interval=plan["interval"],
                )
            else:
                provider_ref, checkout_url = await billing.create_paypal_order(
                    settings,
                    order_id=order_id,
                    plan_id=plan["plan_id"],
                    currency=plan["currency"],
                    amount_minor=plan["amount_minor"],
                    description=plan["name"]["en"],
                    return_url=paypal_return_url,
                    cancel_url=cancel_url,
                )
            store.set_billing_provider_ref(order_id, provider_ref)
        except BillingError as exc:
            return _error(exc.status, exc.code, str(exc))
        except ValueError:
            return _error(409, "BILLING_REF_IN_USE", "This checkout reference is already in use.")
        payload = JSONResponse(
            {
                "ok": True,
                "orderId": order_id,
                "provider": provider,
                "currency": plan["currency"],
                "amountMinor": plan["amount_minor"],
                "credits": plan["credits"],
                "billingModel": "subscription" if plan["mode"] == "subscription" else "one_time",
                "interval": plan["interval"] or "one_time",
                "checkoutUrl": checkout_url,
            },
            status_code=201,
        )
        return _copy_set_cookie(payload, response)

    @app.post("/api/billing/confirm")
    async def billing_confirm(request: Request, body: ConfirmRequest):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        ip = _client_ip(request, settings)
        if not limiter.allow(f"billing-confirm:{ip}", 20, 3600):
            return _error(429, "RATE_LIMITED", "Too many confirmation attempts.")
        order = store.get_billing_order(body.order_id)
        if order is None or not _can_access(order, visitor_id, account, admin):
            return _error(404, "ORDER_NOT_FOUND", "Order not found.")
        if order["status"] == "paid":
            summary = store.billing_summary(
                str(order["visitor_id"]), str(order.get("account_id") or "") or None
            )
            return {"ok": True, "paid": True, "duplicate": True, "paidCredits": summary["paid_credits"]}
        if order["provider"] != "paypal":
            return _error(409, "PROVIDER_INVALID", "Only PayPal orders are confirmed here.")
        if not settings.paypal_ready:
            return _error(503, "PAYPAL_NOT_CONFIGURED", "PayPal is not configured.")
        provider_ref = str(order.get("provider_ref") or "")
        if not provider_ref:
            return _error(409, "ORDER_NOT_READY", "The PayPal order is not ready.")
        try:
            await billing.capture_paypal_order(
                settings,
                provider_ref,
                expected_amount_minor=int(order["amount_minor"]),
                currency=str(order["currency"]),
            )
        except BillingError as exc:
            return _error(exc.status, exc.code, str(exc))
        applied, _ = store.mark_billing_order_paid(order_id=str(order["order_id"]))
        summary = store.billing_summary(
            str(order["visitor_id"]), str(order.get("account_id") or "") or None
        )
        return _copy_set_cookie(
            JSONResponse(
                {
                    "ok": True,
                    "paid": True,
                    "duplicate": not applied,
                    "creditsAdded": int(order["credits_total"]) if applied else 0,
                    "paidCredits": summary["paid_credits"],
                }
            ),
            response,
        )

    @app.post("/api/billing/webhook/stripe")
    async def stripe_billing_webhook(request: Request):
        secret = settings.stripe_webhook_secret.strip()
        if not secret:
            return _error(
                503,
                "STRIPE_WEBHOOK_NOT_CONFIGURED",
                "The Stripe webhook secret is not configured.",
            )
        raw = await request.body()
        if len(raw) > 1_000_000:
            return _error(413, "BODY_TOO_LARGE", "The webhook body is too large.")
        if not billing.verify_stripe_signature(
            raw, request.headers.get("stripe-signature", ""), secret
        ):
            return _error(400, "PAYMENT_SIGNATURE_INVALID", "The Stripe signature is invalid.")
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            return _error(400, "PAYMENT_EVENT_INVALID", "The Stripe event is not valid JSON.")
        if not isinstance(event, dict):
            return _error(400, "PAYMENT_EVENT_INVALID", "The Stripe event is invalid.")
        if event.get("type") == "invoice.paid":
            invoice = (event.get("data") or {}).get("object") or {}
            if not isinstance(invoice, dict):
                return _error(400, "PAYMENT_EVENT_INVALID", "The Stripe event is invalid.")
            # Only renewal cycles top up credits; the first invoice is granted
            # by checkout.session.completed.
            if invoice.get("billing_reason") != "subscription_cycle":
                return {"ok": True, "received": True, "ignored": True}
            details = invoice.get("subscription_details")
            metadata = details.get("metadata") if isinstance(details, dict) else {}
            if not isinstance(metadata, dict):
                metadata = {}
            order_id = metadata.get("order_id")
            if not isinstance(order_id, str) or not REPORT_ID_RE.fullmatch(order_id):
                return _error(400, "ORDER_ID_INVALID", "The Stripe invoice has no order id.")
            order = store.get_billing_order(order_id)
            if order is None:
                return _error(404, "ORDER_NOT_FOUND", "Order not found.")
            if order["provider"] != "stripe" or order["status"] != "paid":
                return {"ok": True, "received": True, "ignored": True}
            try:
                amount_paid = int(invoice.get("amount_paid"))
            except (TypeError, ValueError):
                return _error(422, "PAYMENT_AMOUNT_MISMATCH", "The Stripe amount is missing.")
            currency = str(invoice.get("currency") or "").upper()
            if amount_paid != int(order["amount_minor"]) or currency != str(order["currency"]):
                return _error(
                    422, "PAYMENT_AMOUNT_MISMATCH", "The renewal amount does not match the order."
                )
            invoice_id = invoice.get("id")
            if not isinstance(invoice_id, str) or not invoice_id:
                return _error(400, "PAYMENT_EVENT_INVALID", "The Stripe invoice id is missing.")
            granted, _ = store.grant_billing_renewal(
                order_id=order_id, provider_ref=invoice_id
            )
            return {"ok": True, "received": True, "duplicate": not granted}
        if event.get("type") not in {
            "checkout.session.completed",
            "checkout.session.async_payment_succeeded",
        }:
            return {"ok": True, "received": True, "ignored": True}
        obj = (event.get("data") or {}).get("object") or {}
        if not isinstance(obj, dict):
            return _error(400, "PAYMENT_EVENT_INVALID", "The Stripe event is invalid.")
        if obj.get("payment_status") != "paid":
            return {"ok": True, "received": True, "ignored": True}
        metadata = obj.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        order_id = obj.get("client_reference_id") or metadata.get("order_id")
        if not isinstance(order_id, str) or not REPORT_ID_RE.fullmatch(order_id):
            return _error(400, "ORDER_ID_INVALID", "The Stripe event has no order id.")
        order = store.get_billing_order(order_id)
        if order is None:
            return _error(404, "ORDER_NOT_FOUND", "Order not found.")
        if order["provider"] != "stripe":
            return _error(409, "PROVIDER_INVALID", "This order is not a Stripe order.")
        session_id = obj.get("id")
        if not isinstance(session_id, str) or not session_id:
            return _error(400, "PAYMENT_EVENT_INVALID", "The Stripe session id is missing.")
        stored_ref = str(order.get("provider_ref") or "")
        if stored_ref and stored_ref != session_id:
            return _error(409, "PROVIDER_REF_MISMATCH", "The Stripe session does not match the order.")
        try:
            amount_total = int(obj.get("amount_total"))
        except (TypeError, ValueError):
            return _error(422, "PAYMENT_AMOUNT_MISMATCH", "The Stripe amount is missing.")
        currency = str(obj.get("currency") or "").upper()
        if amount_total != int(order["amount_minor"]) or currency != str(order["currency"]):
            return _error(422, "PAYMENT_AMOUNT_MISMATCH", "The paid amount does not match the order.")
        applied, _ = store.mark_billing_order_paid(
            order_id=order_id, provider_ref=session_id
        )
        return {"ok": True, "received": True, "duplicate": not applied}

    @app.get("/api/billing/me")
    async def billing_me(request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        account_id = str(account["id"]) if account else None
        summary = store.billing_summary(visitor_id, account_id)
        free_limit = settings.free_trials_per_visitor
        payload = {
            "ok": True,
            "free": {
                "limit": free_limit,
                "used": summary["free_used"],
                "remaining": None if admin else max(0, free_limit - summary["free_used"]),
            },
            "paidCredits": summary["paid_credits"],
            "orders": [
                {
                    "orderId": order["order_id"],
                    "planId": order["plan_id"],
                    "credits": order["credits_total"],
                    "currency": order["currency"],
                    "amountMinor": order["amount_minor"],
                    "provider": order["provider"],
                    "status": order["status"],
                    "createdAt": order["created_at"],
                    "paidAt": order["paid_at"],
                }
                for order in store.list_billing_orders(visitor_id, account_id)
            ],
        }
        return _copy_set_cookie(JSONResponse(payload), response)

    # Trials -----------------------------------------------------------
    @app.post("/api/trials")
    async def create_trial(request: Request, body: TrialRequest):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        ip = _client_ip(request, settings)
        if not limiter.allow(f"trial:{ip}", 5, 3600):
            return _error(429, "RATE_LIMITED", "Too many trial requests. Try again later.")
        language = body.language if body.language in {"en", "zh"} else "en"
        requested = body.personas or [body.persona]
        deduped: list[str] = []
        for persona_id in requested:
            if persona_id not in deduped:
                deduped.append(persona_id)
        if not 1 <= len(deduped) <= settings.joint_max_personas:
            return _error(
                422,
                "JOINT_PERSONA_LIMIT",
                f"Choose between 1 and {settings.joint_max_personas} reviewers.",
            )
        selected = [get_persona(persona_id) for persona_id in deduped]
        if any(persona is None for persona in selected):
            return _error(422, "PERSONA_INVALID", "Choose one of the listed reviewer personas.")
        personas = [persona for persona in selected if persona is not None]
        joint = len(personas) > 1
        mode = "joint" if joint else ("upload" if body.mode == "upload" else "url")
        upload_id: str | None = None
        if joint and body.mode == "upload":
            return _error(422, "JOINT_URL_ONLY", "Joint audits support public URLs only.")
        if mode == "upload":
            if not settings.vision_ready:
                return _error(
                    503,
                    "VISION_NOT_CONFIGURED",
                    "Uploaded video and screenshot analysis is not available yet. Paste a public URL instead.",
                )
            upload = load_upload(storage, body.uploadId or "")
            if upload is None:
                return _error(422, "UPLOAD_NOT_FOUND", "Upload a screenshot or video first.")
            upload_id = str(upload["uploadId"])
            owner = store.upload_owner(upload_id)
            if owner is None:
                store.add_upload(upload_id, visitor_id)
            elif owner != visitor_id and not admin:
                return _error(404, "UPLOAD_NOT_FOUND", "Upload not found.")
            target_url = "Uploaded product demo"
        else:
            try:
                target = validate_target_url(body.url or "")
            except UrlRejected as exc:
                return _error(422, exc.code, str(exc))
            target_url = target.url

        report_id = new_id()
        ok, code = store.begin_trial(
            report_id=report_id,
            visitor_id=visitor_id,
            ip_hash=hash_ip(settings.ip_hash_salt, ip),
            target_url=target_url,
            persona=personas[0].id,
            personas=[persona.id for persona in personas],
            language=language,
            custom_goal=(body.customGoal or "").strip(),
            mode=mode,
            upload_id=upload_id,
            free_per_visitor=settings.free_trials_per_visitor,
            free_per_ip_day=settings.free_trials_per_ip_day,
            daily_cap=settings.daily_trial_cap,
            account_id=str(account["id"]) if account else None,
            admin=admin,
        )
        if not ok:
            if code == "FREE_TRIAL_USED":
                return _error(
                    402,
                    "TRIAL_EXHAUSTED",
                    "This visitor has already used the free trial.",
                    legacy_code=code,
                )
            status = 429 if code == "DAILY_IP_LIMIT" else 503
            detail = {
                "DAILY_IP_LIMIT": "The daily trial limit for this network is reached.",
                "DAILY_CAP_REACHED": "TrialLens reached today's review capacity. Try again tomorrow.",
            }.get(code, "The trial could not start.")
            return _error(status, code, detail)

        if settings.queue_mode != "worker":
            executor.submit(_run_report, report_id)
        payload = JSONResponse(
            {"ok": True, "id": report_id, "status": "queued", "mode": mode, "personas": [persona.id for persona in personas]},
            status_code=202,
        )
        return _copy_set_cookie(payload, response)

    @app.get("/api/trials/{report_id}")
    async def trial_status(report_id: str, request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        report = store.get_report(report_id)
        token = _bearer_token(request)
        machine = (
            bool(token)
            and report is not None
            and report["visitor_id"] == _machine_visitor_id(settings, token)
            and _bearer_authorized(request, settings)
        )
        if report is None or (
            not _can_access(report, visitor_id, account, admin) and not machine
        ):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        if report["status"] == "queued" and _seconds_since(report["created_at"]) > settings.queue_max_wait_seconds:
            store.fail_report(report_id, "REPORT_QUEUE_TIMEOUT", "The review waited too long in the queue.")
            store.refund_trial(report_id, "queue_timeout")
            report = store.get_report(report_id) or report
        stage = int(report["stage"] or 0)
        stages = [
            {
                "index": index,
                "label": stage_label(index, report["language"]),
                "state": "done" if stage > index or report["status"] == "completed" else "current" if stage == index else "pending",
            }
            for index in range(1, 5)
        ]
        payload = {
            "ok": True,
            "id": report_id,
            "status": report["status"],
            "stage": stage,
            "stageLabel": report["stage_label"],
            "stages": stages,
            "score": report["score"],
            "mode": report["mode"],
            "partial": bool(report["partial"]),
            "personas": _row_persona_ids(report),
            "error": {"code": report["error_code"], "detail": report["error_detail"]}
            if report["status"] == "failed"
            else None,
            "url": report["target_url"],
            "shareUrl": f"{settings.public_base_url}/r/{report_id}",
        }
        return _copy_set_cookie(JSONResponse(payload), response)

    @app.get("/api/trials/{report_id}/ask")
    async def ask_history(report_id: str, request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        report_row = store.get_report(report_id)
        if report_row is None or not _can_access(report_row, visitor_id, account, admin):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        if report_row["status"] != "completed":
            return _error(409, "REPORT_NOT_READY", "The report is still being written.")
        report = _load_report_json(storage, report_id)
        if report is None:
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        personas = _report_personas(report, report_row)
        selected = request.query_params.get("personaId") or personas[0]["id"]
        if selected not in {item["id"] for item in personas}:
            return _error(422, "PERSONA_INVALID", "Unknown reviewer for this report.")
        messages = store.list_messages(report_id, selected)
        remaining = max(0, settings.followup_max_rounds - len(messages))
        payload = {
            "ok": True,
            "maxRounds": settings.followup_max_rounds,
            "remaining": remaining,
            "personas": personas,
            "personaId": selected,
            "messages": [
                {
                    "id": item["id"],
                    "question": item["question"],
                    "answer": item["answer"],
                    "evidence": item["evidence"],
                    "createdAt": item["created_at"],
                }
                for item in messages
            ],
            "suggestions": _ask_suggestions(report.get("language", "en")),
        }
        return _copy_set_cookie(JSONResponse(payload), response)

    @app.post("/api/trials/{report_id}/ask")
    async def ask_reviewer(report_id: str, body: AskRequest, request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        report_row = store.get_report(report_id)
        if report_row is None or not _can_access(report_row, visitor_id, account, admin):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        if report_row["status"] != "completed":
            return _error(409, "REPORT_NOT_READY", "The report is still being written.")
        ip = _client_ip(request, settings)
        if not limiter.allow(f"ask:{ip}", settings.followup_rate_per_hour, 3600):
            return _error(429, "RATE_LIMITED", "Too many follow-up questions. Try again later.")
        report = _load_report_json(storage, report_id)
        if report is None:
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        personas = _report_personas(report, report_row)
        persona_id = body.personaId or personas[0]["id"]
        persona = next((item for item in personas if item["id"] == persona_id), None)
        if persona is None:
            return _error(422, "PERSONA_INVALID", "Unknown reviewer for this report.")
        question = (body.question or "").strip()
        if len(question) < 3:
            return _error(422, "QUESTION_TOO_SHORT", "Ask a slightly longer question.")
        if len(question) > settings.followup_max_question_chars:
            return _error(422, "QUESTION_TOO_LONG", "Keep the question shorter.")
        used = store.count_messages(report_id, persona_id)
        if used >= settings.followup_max_rounds:
            return _error(429, "FOLLOWUP_LIMIT", "This reviewer has answered the maximum number of follow-ups.")
        history = store.list_messages(report_id, persona_id, settings.followup_max_rounds)
        try:
            answer = writer.answer_followup(
                report=report,
                persona=get_persona(persona_id) or PERSONAS[DEFAULT_PERSONA],
                question=question,
                history=history,
                language=report.get("language", "en"),
            )
        except LlmError as exc:
            log.warning("followup %s failed: %s", report_id, exc.code)
            return _error(503, "FOLLOWUP_UNAVAILABLE", "The reviewer could not answer right now; no round was used.")
        evidence = _evidence_with_index(report, persona_id, answer.data.get("evidence") or [])
        usage = answer.usage or {}
        store.add_message(
            report_id=report_id,
            visitor_id=visitor_id,
            persona_id=persona_id,
            question=question,
            answer=answer.data["answer"],
            evidence=evidence,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )
        remaining = max(0, settings.followup_max_rounds - (used + 1))
        return _copy_set_cookie(
            JSONResponse(
                {
                    "ok": True,
                    "answer": answer.data["answer"],
                    "evidence": evidence,
                    "remaining": remaining,
                    "persona": persona,
                }
            ),
            response,
        )

    @app.get("/api/reports")
    async def list_reports(request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        rows = store.list_reports(visitor_id, str(account["id"]) if account else None)
        items = [
            {
                "id": row["id"],
                "url": row["target_url"],
                "status": row["status"],
                "score": row["score"],
                "persona": row["persona"],
                "createdAt": row["created_at"],
                "shareEnabled": bool(row["share_enabled"]),
            }
            for row in rows
        ]
        return _copy_set_cookie(JSONResponse({"ok": True, "reports": items, "admin": admin}), response)

    @app.post("/api/reports/{report_id}/share")
    async def share_report(report_id: str, body: ShareRequest, request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        report = store.get_report(report_id)
        if report is None or not _can_access(report, visitor_id, account, admin):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        if report["status"] != "completed":
            return _error(409, "REPORT_NOT_READY", "The report is still being written.")
        store.update_report(report_id, share_enabled=1 if body.enabled else 0)
        return _copy_set_cookie(
            JSONResponse(
                {
                    "ok": True,
                    "shareEnabled": body.enabled,
                    "shareUrl": f"{settings.public_base_url}/r/{report_id}",
                }
            ),
            response,
        )

    @app.delete("/api/reports/{report_id}")
    async def delete_report(report_id: str, request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        report = store.get_report(report_id)
        if report is None or not _can_access(report, visitor_id, account, admin):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        removed = store.delete_report(report_id)
        if removed:
            _remove_report_files(storage, removed)
        return _copy_set_cookie(JSONResponse({"ok": True}), response)

    @app.delete("/api/reports")
    async def delete_all_reports(request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        removed = store.delete_reports_for(
            visitor_id, str(account["id"]) if account else None
        )
        for report in removed:
            _remove_report_files(storage, report)
        return _copy_set_cookie(JSONResponse({"ok": True, "deleted": len(removed)}), response)

    @app.get("/r/{report_id}.md")
    async def export_markdown(report_id: str, request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        row = store.get_report(report_id)
        if row is None or row["status"] != "completed":
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        is_owner = _can_access(row, visitor_id, account, admin)
        if not is_owner and not bool(row["share_enabled"]):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        report = _load_report_json(storage, report_id)
        if report is None:
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        return PlainTextResponse(
            render_markdown(report, settings.public_base_url),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="triallens-{report_id}.md"',
                "Cache-Control": "no-store",
            },
        )

    @app.get("/r/{report_id}")
    async def view_report(report_id: str, request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        row = store.get_report(report_id)
        if row is None or row["status"] != "completed":
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        is_owner = _can_access(row, visitor_id, account, admin)
        if not is_owner and not bool(row["share_enabled"]):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        report = _load_report_json(storage, report_id)
        if report is None:
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        html = render_report_html(
            report,
            is_owner=is_owner,
            share_enabled=bool(row["share_enabled"]),
            share_url=f"{settings.public_base_url}/r/{report_id}",
        )
        return HTMLResponse(
            html,
            headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
        )

    @app.get("/media/{report_id}/{filename}")
    async def report_media(report_id: str, filename: str, request: Request):
        response = JSONResponse({"ok": True})
        visitor_id, admin = _identity(request, response, store, settings)
        account = _account(request, store, settings)
        row = store.get_report(report_id)
        if row is None or row["status"] != "completed":
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        is_owner = _can_access(row, visitor_id, account, admin)
        if not is_owner and not bool(row["share_enabled"]):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        if Path(filename).name != filename or not re.fullmatch(r"[0-9a-zA-Z._-]{1,120}\.(png|jpe?g|webp)", filename):
            return _error(404, "MEDIA_NOT_FOUND", "Media not found.")
        stored = storage.open_stream(report_key(report_id, "screenshots", filename))
        if stored is None:
            return _error(404, "MEDIA_NOT_FOUND", "Media not found.")

        def stream():
            try:
                while True:
                    chunk = stored.stream.read(64 * 1024)
                    if not chunk:
                        break
                    yield chunk
            finally:
                stored.stream.close()

        return StreamingResponse(
            stream(),
            media_type=stored.content_type,
            headers={"Cache-Control": "private, max-age=300"},
        )

    # Uploads, waitlist, analytics ------------------------------------
    @app.post("/api/uploads")
    async def upload_demo(request: Request, file: UploadFile = File(...), language: str = Form("en")):
        response = JSONResponse({"ok": True})
        visitor_id, _admin_ = _identity(request, response, store, settings)
        ip = _client_ip(request, settings)
        if not limiter.allow(f"upload:{ip}", 10, 3600):
            return _error(429, "RATE_LIMITED", "Too many uploads. Try again later.")
        if not settings.vision_ready:
            return _error(
                503,
                "VISION_NOT_CONFIGURED",
                "Uploaded video and screenshot analysis is not available yet. Paste a public URL instead.",
            )
        cap = settings.max_upload_mb * 1024 * 1024
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > cap:
                return _error(413, "UPLOAD_TOO_LARGE", f"The file must be under {settings.max_upload_mb} MB.")
            chunks.append(chunk)
        upload_work = Path(tempfile.mkdtemp(prefix="triallens-upload-", dir=str(settings.work_dir)))
        try:
            metadata = save_upload(
                data=b"".join(chunks),
                filename=file.filename or "upload",
                storage=storage,
                ffmpeg=settings.ffmpeg_path,
                language=language if language in {"en", "zh"} else "en",
                work_dir=upload_work,
            )
        except UploadError as exc:
            return _error(422, exc.code, str(exc))
        finally:
            shutil.rmtree(upload_work, ignore_errors=True)
        store.add_upload(str(metadata["uploadId"]), visitor_id)
        return _copy_set_cookie(
            JSONResponse(
                {
                    "ok": True,
                    "uploadId": metadata["uploadId"],
                    "kind": metadata["kind"],
                    "frames": len(metadata.get("frames", [])),
                }
            ),
            response,
        )

    @app.post("/api/waitlist")
    async def join_waitlist(request: Request, body: WaitlistRequest):
        ip = _client_ip(request, settings)
        if not limiter.allow(f"waitlist:{ip}", 5, 3600):
            return _error(429, "RATE_LIMITED", "Too many requests. Try again later.")
        email = body.email.strip().lower()
        if not EMAIL_RE.fullmatch(email):
            return _error(422, "EMAIL_INVALID", "Enter a valid email address.")
        language = body.language if body.language in {"en", "zh"} else "en"
        store.add_waitlist(email, language)
        return {"ok": True}

    @app.post("/api/feedback")
    async def submit_feedback(request: Request, body: FeedbackRequest):
        ip = _client_ip(request, settings)
        if normalize_feedback_text(body.website):
            return {"ok": True}
        if not limiter.allow("feedback-global", settings.feedback_daily_cap, 86400):
            return _error(
                429,
                "FEEDBACK_DAILY_CAP",
                "Feedback is at capacity today. Try again tomorrow.",
            )
        if not limiter.allow(f"feedback:{ip}", 5, 3600):
            return _error(429, "RATE_LIMITED", "Too many notes from this network. Try again later.")

        if len(body.message) > 2000:
            return _error(422, "FEEDBACK_TOO_LONG", "Please keep the note under 500 characters.")
        message = normalize_feedback_text(body.message)
        if len(message) < 5:
            return _error(422, "FEEDBACK_TOO_SHORT", "Please add at least 5 characters.")
        if len(message) > 500:
            return _error(422, "FEEDBACK_TOO_LONG", "Please keep the note under 500 characters.")

        contact = normalize_feedback_text(body.contact)[:200] or None
        page = normalize_feedback_page(body.page)
        report_id = normalize_feedback_report_id(body.reportId)
        language = body.language if body.language in {"en", "zh"} else "en"

        try:
            record = save_feedback(
                settings,
                message=message,
                page=page,
                report_id=report_id,
                contact=contact,
                language=language,
                ip_hash=hash_ip(settings.ip_hash_salt, ip),
                user_agent=request.headers.get("user-agent", ""),
            )
        except OSError:
            log.exception("feedback write failed")
            return _error(503, "FEEDBACK_UNAVAILABLE", "Feedback is temporarily unavailable.")

        return {"ok": True, "id": record["id"]}

    @app.post("/api/analytics/event")
    async def analytics_event(request: Request, body: EventRequest):
        ip = _client_ip(request, settings)
        if not limiter.allow(f"event:{ip}", 120, 60):
            return _error(429, "RATE_LIMITED", "Too many events.")
        if body.name not in ALLOWED_EVENTS:
            return _error(422, "EVENT_INVALID", "Unknown event.")
        store.add_event(
            body.name,
            body.path,
            body.lang,
            body.product,
            body.method,
        )
        return Response(status_code=204)

    # Admin ------------------------------------------------------------
    @app.post("/api/admin/login")
    async def admin_login(body: AdminLoginRequest, request: Request):
        ip = _client_ip(request, settings)
        if not limiter.allow(f"admin:{ip}", 8, 600):
            return _error(429, "RATE_LIMITED", "Too many sign-in attempts. Try again later.")
        if not settings.admin_ready:
            return _error(503, "ADMIN_NOT_CONFIGURED", "Admin access is not configured.")
        username = body.username.strip().lower()
        if not (safe_equal(username, settings.admin_username) and safe_equal(body.password, settings.admin_password)):
            return _error(401, "ADMIN_INVALID", "Invalid credentials.")
        expiry = int(datetime.now(timezone.utc).timestamp()) + ADMIN_TTL_SECONDS
        response = JSONResponse({"ok": True, "expiresIn": ADMIN_TTL_SECONDS})
        response.set_cookie(
            ADMIN_COOKIE,
            signed_value(settings.cookie_secret, f"admin:{expiry}"),
            max_age=ADMIN_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=settings.secure_cookies,
            path="/",
        )
        return response

    @app.post("/api/admin/logout")
    async def admin_logout():
        response = JSONResponse({"ok": True})
        response.delete_cookie(ADMIN_COOKIE, path="/")
        return response

    @app.get("/api/admin/session")
    async def admin_session(request: Request):
        return {"ok": True, "admin": _is_admin(request, settings)}

    @app.get("/api/admin/stats")
    async def admin_stats(request: Request):
        if not _is_admin(request, settings):
            return _error(403, "ADMIN_REQUIRED", "Admin access is required.")
        return {"ok": True, "stats": store.stats()}

    @app.get("/api/admin/reports")
    async def admin_reports(request: Request):
        if not _is_admin(request, settings):
            return _error(403, "ADMIN_REQUIRED", "Admin access is required.")
        rows = store.list_all_reports()
        return {
            "ok": True,
            "reports": [
                {
                    "id": row["id"],
                    "url": row["target_url"],
                    "persona": row["persona"],
                    "language": row["language"],
                    "status": row["status"],
                    "score": row["score"],
                    "createdAt": row["created_at"],
                    "shareEnabled": bool(row["share_enabled"]),
                }
                for row in rows
            ],
        }

    # Machine API ------------------------------------------------------
    @app.get("/api/v1/trials")
    async def machine_discovery():
        return {
            "service": "triallens",
            "version": "0.1.0",
            "capability": "Human-style website trial report with screenshots, timings and conversion advice.",
            "auth": {
                "human": "browser session cookie",
                "agent": "Authorization: Bearer <TRIALLENS_API_KEYS> (x402 challenge is published; proof verification is not implemented)",
            },
            "pricing": {
                "per_report_usdt": settings.x402_price_usdt,
                "network": "polygon",
                "asset": "USDT",
            },
            "paymentsReady": settings.payments_ready,
            "x402Ready": bool(settings.x402_address),
            "x402ProofVerification": False,
            "endpoints": {"create": "POST /api/v1/trials", "status": "GET /api/v1/trials/{id} with Bearer, or GET /api/trials/{id} in the browser"},
        }

    @app.get("/api/v1/trials/{report_id}")
    async def machine_trial_status(report_id: str, request: Request):
        if not _bearer_authorized(request, settings):
            if settings.x402_address:
                return JSONResponse(
                    {
                        "x402Version": 1,
                        "error": "Payment required",
                        "accepts": [
                            {
                                "scheme": "exact",
                                "network": "polygon",
                                "asset": "USDT",
                                "maxAmountRequired": settings.x402_price_usdt,
                                "payTo": settings.x402_address,
                                "resource": f"{settings.public_base_url}/api/v1/trials/{report_id}",
                                "description": "Read one TrialLens trial report",
                                "mimeType": "application/json",
                            }
                        ],
                    },
                    status_code=402,
                )
            if settings.api_keys:
                return _error(401, "AUTH_REQUIRED", "A valid Bearer API key is required.")
            return _error(
                503,
                "PAYMENTS_NOT_CONFIGURED",
                "Machine billing is not configured yet.",
            )
        report = store.get_report(report_id)
        if report is None or report["visitor_id"] != _machine_visitor_id(settings, _bearer_token(request)):
            return _error(404, "REPORT_NOT_FOUND", "Report not found.")
        payload = {
            "ok": True,
            "id": report_id,
            "status": report["status"],
            "stage": report["stage"],
            "stageLabel": report["stage_label"],
            "score": report["score"],
            "mode": report["mode"],
            "partial": bool(report["partial"]),
            "personas": _row_persona_ids(report),
            "url": report["target_url"],
            "error": {"code": report["error_code"], "detail": report["error_detail"]}
            if report["status"] == "failed"
            else None,
        }
        if report["status"] == "completed":
            payload["report"] = _load_report_json(storage, report_id)
        return payload

    @app.post("/api/v1/trials")
    async def machine_trial(request: Request, body: TrialRequest):
        token = _bearer_token(request)
        authorized = _bearer_authorized(request, settings)
        if not authorized:
            if settings.x402_address:
                return JSONResponse(
                    {
                        "x402Version": 1,
                        "error": "Payment required",
                        "accepts": [
                            {
                                "scheme": "exact",
                                "network": "polygon",
                                "asset": "USDT",
                                "maxAmountRequired": settings.x402_price_usdt,
                                "payTo": settings.x402_address,
                                "resource": f"{settings.public_base_url}/api/v1/trials",
                                "description": "One TrialLens human-style trial report",
                                "mimeType": "application/json",
                            }
                        ],
                    },
                    status_code=402,
                )
            return _error(
                503,
                "PAYMENTS_NOT_CONFIGURED",
                "Machine billing is not configured yet. Use the human UI or contact the operator.",
            )
        persona = get_persona(body.persona)
        if persona is None:
            return _error(422, "PERSONA_INVALID", "Unknown persona.")
        try:
            target = validate_target_url(body.url or "")
        except UrlRejected as exc:
            return _error(422, exc.code, str(exc))
        language = body.language if body.language in {"en", "zh"} else "en"
        report_id = new_id()
        visitor_id = _machine_visitor_id(settings, token)
        ok, code = store.begin_trial(
            report_id=report_id,
            visitor_id=visitor_id,
            ip_hash=hash_ip(settings.ip_hash_salt, f"api:{visitor_id}"),
            target_url=target.url,
            persona=persona.id,
            language=language,
            custom_goal=(body.customGoal or "").strip(),
            mode="url",
            upload_id=None,
            free_per_visitor=settings.free_trials_per_visitor,
            free_per_ip_day=settings.free_trials_per_ip_day,
            daily_cap=settings.daily_trial_cap,
            bypass_visitor_quota=True,
            bypass_ip_quota=True,
        )
        if not ok:
            return _error(503, code, "TrialLens reached today's review capacity.")
        if settings.queue_mode != "worker":
            executor.submit(_run_report, report_id)
        return JSONResponse(
            {"ok": True, "id": report_id, "status": "queued", "statusUrl": f"/api/v1/trials/{report_id}"},
            status_code=202,
        )

    app.include_router(build_rant_router(settings))

    if settings.static_dir.exists():
        app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")
    return app


app = create_app()
