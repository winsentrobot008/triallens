import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import PRODUCT_DIR, Settings
from app.main import create_app
from app.services.reporting import assemble_report
from app.personas import PERSONAS
from app.security import signed_value
from app.services.reporting import report_json

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values = dict(
        data_dir=tmp_path,
        storage_root=tmp_path,
        db_path=tmp_path / "triallens.sqlite3",
        work_dir=tmp_path / "work",
        static_dir=PRODUCT_DIR / "app" / "static",
        engine_dir=PRODUCT_DIR / "engine",
        cookie_secret="test-cookie-secret",
        admin_username="admin",
        admin_password="admin-secret",
        llm_api_key="test-llm-key",
        llm_base_url="http://127.0.0.1:9",
        llm_model="test-model",
        trust_proxy=False,
        free_trials_per_visitor=5,
        free_trials_per_ip_day=20,
        daily_trial_cap=50,
    )
    values.update(overrides)
    return Settings(**values)


def no_jobs(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(ThreadPoolExecutor, "submit", lambda self, fn, *args, **kwargs: None)


def visitor_from_client(client: TestClient) -> str:
    token = client.cookies.get("tl_visitor")
    assert token, "the identity route must set the visitor cookie"
    return token.rsplit(".", 1)[0]


def seed_completed_report(app, visitor_id: str, report_id: str = "a" * 32) -> dict:
    store = app.state.store
    settings = app.state.settings
    ok, code = store.begin_trial(
        report_id=report_id,
        visitor_id=visitor_id,
        ip_hash="test-ip",
        target_url="https://example.com/",
        persona="impatient-newbie",
        language="en",
        custom_goal="",
        mode="url",
        upload_id=None,
        free_per_visitor=5,
        free_per_ip_day=20,
        daily_cap=50,
    )
    assert ok, code
    review_dir = settings.data_dir / "reports" / report_id
    (review_dir / "screenshots").mkdir(parents=True, exist_ok=True)
    (review_dir / "screenshots" / "01-entry.png").write_bytes(PNG_1PX)
    narrative = {
        "score": 78,
        "verdict": "I understood the offer, but the price page made me hesitate.",
        "first_impression": "The first screen was clear and loaded quickly.",
        "journey": [
            {"step": "Landing", "detail": "Read the headline.", "wait_seconds": 1.2, "feeling": "smooth"},
            {"step": "Pricing", "detail": "Could not find the refund promise.", "wait_seconds": 2.0, "feeling": "hesitated"},
        ],
        "visual_findings": [{"issue": "Small body text", "impact": "Harder to scan on a laptop."}],
        "top3": [
            {"title": "Show the outcome above the fold", "why": "It answers the first question.", "expected_effect": "More people continue."},
            {"title": "Put the refund promise near the price", "why": "It removes purchase fear.", "expected_effect": "Higher checkout starts."},
            {"title": "Raise the smallest body text", "why": "It is hard to read.", "expected_effect": "Better comprehension."},
        ],
        "closing_quote": "I would try it, but tell me the refund rule first.",
    }
    facts = {
        "schema": "triallens.facts/1",
        "pages": [
            {
                "path": "/",
                "title": "Example",
                "status": 200,
                "timing": {"loadMs": 900, "lcpMs": 1100, "cls": 0.02},
                "layout": {"horizontalOverflowPx": 0, "smallTargets": []},
                "visual": {"imagesWithoutAlt": 1},
            }
        ],
        "screenshots": [
            {"file": "01-entry.png", "label": "First screen", "caption": "The first screen"}
        ],
        "timeline": [],
    }
    report = assemble_report(
        report_id=report_id,
        created_at="2026-11-30T10:00:00+00:00",
        target_url="https://example.com/",
        persona=PERSONAS["impatient-newbie"],
        language="en",
        mode="url",
        narrative=narrative,
        facts=facts,
        usage={"total_tokens": 900},
    )
    (review_dir / "report.json").write_text(report_json(report), encoding="utf-8")
    store.update_report(
        report_id,
        status="completed",
        stage=4,
        score=78,
        completed_at="2026-11-30T10:01:00+00:00",
    )
    return report


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    application = create_app(make_settings(tmp_path))
    with TestClient(application) as client:
        yield client, application
