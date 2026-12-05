import json

from fastapi.testclient import TestClient

from app.db import Store
from app.main import create_app
from app.services.deepseek import LlmError, _validate_joint, fallback_comparison
from app.services.joint_reporting import assemble_joint_report
from app.services.reporting import render_markdown, render_report_html

from .helpers import make_settings, no_jobs


def audit(persona_id, name, score, top3_title):
    churn = [
        {
            "step": "/pricing",
            "moment": "I could not find the pack price.",
            "why_it_almost_lost_me": "I nearly left.",
            "severity": "high",
        }
    ]
    retention = [{"moment": "I found the refund policy.", "why_i_stayed": "It lowered my risk."}]
    visual = [{"issue": "Tiny fine print", "impact": "Hard to read."}]
    top3 = [
        {"title": top3_title, "why": "It removes friction.", "expected_effect": "More conversions."},
        {"title": "Show proof", "why": "It builds trust.", "expected_effect": "More checkout starts."},
        {"title": "Reduce choices", "why": "It speeds the decision.", "expected_effect": "Higher completion."},
    ]
    return {
        "persona": {"id": persona_id, "name": name, "tagline": "tester"},
        "personaId": persona_id,
        "score": score,
        "verdict": f"{name} verdict",
        "firstImpression": f"{name} first impression",
        "journey": [
            {"step": "Landing", "detail": "Read the headline.", "wait_seconds": 1.0, "feeling": "smooth"},
            {"step": "Pricing", "detail": "Hesitated at the price.", "wait_seconds": 3.0, "feeling": "hesitated"},
        ],
        "churnPoints": churn,
        "retentionMoments": retention,
        "visualFindings": visual,
        "top3": top3,
        "closingQuote": f"{name} quote",
        "churn_points": churn,
        "retention_moments": retention,
        "visual_findings": visual,
    }


def comparison():
    return {
        "summary": "All three reviewers found the price hard to locate.",
        "consensus": [
            {"title": "Price is hidden", "detail": "Everyone stalled at pricing.", "personas": ["Impatient", "Buyer", "Skeptic"]}
        ],
        "divergences": [
            {
                "topic": "Speed",
                "positions": [{"persona": "Impatient", "position": "Fast enough"}, {"persona": "Buyer", "position": "Need proof"}],
                "why_it_matters": "The lowest patience persona leaves first.",
            }
        ],
        "top3": [
            {"title": "Put the price first", "why": "Everyone looked for it.", "expected_effect": "Less hesitation."},
            {"title": "Show refund proof", "why": "Buyer and skeptic need it.", "expected_effect": "More trust."},
            {"title": "One primary CTA", "why": "Impatient user needs a path.", "expected_effect": "More clicks."},
        ],
        "fallback": False,
    }


def joint_report():
    audits = [
        audit("impatient-newbie", "Impatient", 70, "Price first"),
        audit("paid-buyer", "Buyer", 58, "Refund near price"),
        audit("skeptical-veteran", "Skeptic", 62, "Show limits"),
    ]
    facts = {
        "screenshots": [{"file": "01-entry.png", "label": "First screen", "caption": "First screen"}],
        "timeline": [],
        "blockers": [],
        "pages": [{"path": "/", "title": "Demo", "status": 200, "timing": {}, "layout": {}}],
    }
    return assemble_joint_report(
        report_id="e" * 32,
        created_at="2026-11-30T10:00:00+00:00",
        target_url="https://example.com/",
        language="zh",
        personas=[item["persona"] for item in audits],
        audits=audits,
        comparison=comparison(),
        facts=facts,
        usage={},
        partial=False,
        failed_personas=[],
    )


def test_joint_report_has_overview_tabs_and_public_privacy():
    report = joint_report()
    assert report["mode"] == "joint"
    assert report["score"] == 63
    assert len(report["audits"]) == 3
    html = render_report_html(report, is_owner=True, share_enabled=False, share_url="")
    assert "联合会诊总览" in html
    assert 'class="audit-tabs"' in html
    assert 'id="ask-panel"' in html
    assert 'data-audit="impatient-newbie"' in html
    public = render_report_html(report, is_owner=False, share_enabled=True, share_url="")
    assert 'id="ask-panel"' not in public
    assert "联合会诊总览" in public

    markdown = render_markdown(report, "https://trial.example")
    assert "联合会诊总览" in markdown
    assert "Impatient — 70/100" in markdown
    assert "跨角色 Top 3" in markdown


def test_joint_validation_and_fallback():
    valid = comparison()
    result = _validate_joint(valid, "en")
    assert len(result["top3"]) == 3
    bad = dict(valid)
    bad["top3"] = valid["top3"][:2]
    try:
        _validate_joint(bad, "en")
    except LlmError as exc:
        assert exc.code == "LLM_BAD_OUTPUT"
    else:
        raise AssertionError("joint validation should reject two top3 items")
    fallback = fallback_comparison([audit("a", "A", 50, "x"), audit("b", "B", 70, "y")], "zh")
    assert len(fallback["top3"]) == 3
    assert fallback["fallback"] is True


def test_store_stores_personas_and_cascades_messages(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    ok, code = store.begin_trial(
        report_id="f" * 32,
        visitor_id="v",
        ip_hash="ip",
        target_url="https://example.com/",
        persona="paid-buyer",
        personas=["impatient-newbie", "paid-buyer", "skeptical-veteran"],
        language="zh",
        custom_goal="",
        mode="joint",
        upload_id=None,
        free_per_visitor=1,
        free_per_ip_day=2,
        daily_cap=10,
    )
    assert ok, code
    row = store.get_report("f" * 32)
    assert json.loads(row["personas"]) == ["impatient-newbie", "paid-buyer", "skeptical-veteran"]
    store.add_message(
        report_id="f" * 32,
        visitor_id="v",
        persona_id="paid-buyer",
        question="why?",
        answer="because",
        evidence=[],
        prompt_tokens=1,
        completion_tokens=2,
    )
    assert store.count_messages("f" * 32) == 1
    store.delete_report("f" * 32)
    assert store.count_messages("f" * 32) == 0


def test_joint_trial_api_validation(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        ok = client.post(
            "/api/trials",
            json={
                "url": "https://github.com/",
                "personas": ["impatient-newbie", "paid-buyer", "skeptical-veteran"],
                "language": "zh",
            },
        )
        assert ok.status_code == 202, ok.text
        assert ok.json()["mode"] == "joint"
        row = app.state.store.get_report(ok.json()["id"])
        assert json.loads(row["personas"]) == ["impatient-newbie", "paid-buyer", "skeptical-veteran"]

        too_many = client.post(
            "/api/trials",
            json={"url": "https://github.com/", "personas": ["impatient-newbie", "visual-critic", "paid-buyer", "mobile-thumb"]},
        )
        assert too_many.status_code == 422
        assert too_many.json()["code"] == "JOINT_PERSONA_LIMIT"

        upload = client.post(
            "/api/trials",
            json={"personas": ["impatient-newbie", "paid-buyer"], "mode": "upload", "uploadId": "x"},
        )
        assert upload.status_code == 422
        assert upload.json()["code"] == "JOINT_URL_ONLY"


def test_retention_purge_removes_messages(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone

    store = Store(tmp_path / "db.sqlite3")
    ok, code = store.begin_trial(
        report_id="9" * 32,
        visitor_id="v",
        ip_hash="ip",
        target_url="https://example.com/",
        persona="paid-buyer",
        personas=["paid-buyer"],
        language="zh",
        custom_goal="",
        mode="url",
        upload_id=None,
        free_per_visitor=1,
        free_per_ip_day=2,
        daily_cap=10,
    )
    assert ok, code
    store.add_message(
        report_id="9" * 32,
        visitor_id="v",
        persona_id="paid-buyer",
        question="q",
        answer="a",
        evidence=[],
        prompt_tokens=1,
        completion_tokens=1,
    )
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    with sqlite3.connect(tmp_path / "db.sqlite3") as conn:
        conn.execute("UPDATE reports SET created_at = ? WHERE id = ?", (old, "9" * 32))
        conn.commit()
    purged = store.purge_reports_before((datetime.now(timezone.utc) - timedelta(days=30)).isoformat())
    assert any(item["id"] == "9" * 32 for item in purged)
    assert store.get_report("9" * 32) is None
    assert store.count_messages("9" * 32) == 0
