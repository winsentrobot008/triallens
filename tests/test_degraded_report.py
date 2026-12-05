from pathlib import Path

from app.personas import PERSONAS
from app.services.engine_runner import _validate_result
from app.services.reporting import assemble_report, render_markdown, render_report_html
from tests.helpers import PNG_1PX


def degraded_facts() -> dict:
    return {
        "schema": "triallens.facts/1",
        "target": "https://example.com/",
        "mode": "url",
        "persona": "impatient-newbie",
        "language": "en",
        "generatedAt": "2026-12-05T18:00:00.000Z",
        "viewport": {"width": 1024, "height": 1024, "isMobile": False},
        "degraded": True,
        "degradeReason": "The browser could not load any page from the target.",
        "pages": [
            {
                "path": "/",
                "title": "Example Domain",
                "status": 200,
                "headings": ["Example Domain"],
                "textExcerpt": "This domain is for use in documentation examples.",
                "timing": {"loadMs": 120},
                "layout": {"horizontalOverflowPx": None, "smallTargets": []},
                "visual": {"imagesWithoutAlt": 0, "images": 0},
                "interactions": [],
                "firstViewportControls": [],
                "priceSignals": [],
                "trustSignals": [],
                "detail": {"degraded": True, "issues": [], "landmarks": {"main": 1}},
                "dwellSeconds": 0,
                "firstActionDelaySeconds": None,
                "repeatClicks": 0,
                "backtracks": 0,
            }
        ],
        "timeline": [],
        "personaObservations": [],
        "signals": {"behavior": {}, "detail": {}},
        "screenshots": [
            {
                "file": "degraded.png",
                "label": "Structure-only review",
                "caption": "Browser rendering was unavailable.",
            }
        ],
        "blockers": [{"kind": "degraded", "detail": "Browser rendering was unavailable."}],
        "guardBlocked": [],
    }


def narrative() -> dict:
    return {
        "score": 40,
        "verdict": "The site could not be fully rendered.",
        "first_impression": "Only the served HTML could be reviewed.",
        "journey": [{"step": "HTML", "detail": "Parsed the document.", "wait_seconds": 0.0, "feeling": "stuck"}],
        "visual_findings": [{"issue": "No rendered view", "impact": "Layout was not verified."}],
        "top3": [
            {"title": "Check hosting", "why": "The page did not render.", "expected_effect": "A full review is possible."},
            {"title": "Add a main landmark", "why": "Structure lacked main.", "expected_effect": "Better navigation."},
            {"title": "Add a lang attribute", "why": "Screen readers guess.", "expected_effect": "Correct pronunciation."},
        ],
        "closing_quote": "I could only read the HTML.",
    }


def test_degraded_facts_pass_engine_validation(tmp_path: Path):
    report_dir = tmp_path / "report"
    shots = report_dir / "screenshots"
    shots.mkdir(parents=True)
    (shots / "degraded.png").write_bytes(PNG_1PX)
    result = _validate_result(degraded_facts(), report_dir)
    assert result["degraded"] is True
    assert result["screenshots"][0]["file"] == "degraded.png"


def test_degraded_report_is_marked_and_bannered():
    report = assemble_report(
        report_id="a" * 32,
        created_at="2026-12-05T18:00:00+00:00",
        target_url="https://example.com/",
        persona=next(iter(PERSONAS.values())),
        language="en",
        mode="url",
        narrative=narrative(),
        facts=degraded_facts(),
        usage={},
    )
    assert report["degraded"] is True
    html = render_report_html(report, is_owner=True, share_enabled=False, share_url="")
    assert "Structure-only report" in html
    assert "This trial was not charged." in html
    markdown = render_markdown(report)
    assert "Structure-only report" in markdown
