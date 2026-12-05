import pytest

from app.services.deepseek import LlmError, _validate
from app.services.reporting import render_markdown, render_report_html


def narrative(**overrides):
    data = {
        "score": 82,
        "verdict": "Clear offer; the price page needs a refund promise.",
        "first_impression": "I knew what it was within seconds.",
        "journey": [
            {"step": "Landing", "detail": "Scanned the headline.", "wait_seconds": 1.0, "feeling": "smooth"},
            {"step": "Pricing", "detail": "Hesitated over what is included.", "wait_seconds": 3.2, "feeling": "hesitated"},
        ],
        "visual_findings": [{"issue": "Crowded hero", "impact": "The CTA competes with three links."}],
        "top3": [
            {"title": "One primary CTA", "why": "Reduce choice", "expected_effect": "More clicks"},
            {"title": "Show the refund", "why": "Reduce risk", "expected_effect": "More checkouts"},
            {"title": "Increase body text", "why": "Readability", "expected_effect": "Better comprehension"},
        ],
        "closing_quote": "I would try it.",
    }
    data.update(overrides)
    return data


def test_validation_accepts_good_payload_and_clamps_score():
    result = _validate(narrative(score=180), "en")
    assert result["score"] == 100
    assert len(result["top3"]) == 3
    assert result["journey"][1]["feeling"] == "hesitated"


def test_validation_rejects_missing_three_fixes():
    with pytest.raises(LlmError) as error:
        _validate(narrative(top3=narrative()["top3"][:2]), "en")
    assert error.value.code == "LLM_BAD_OUTPUT"


def test_validation_rejects_empty_verdict():
    with pytest.raises(LlmError):
        _validate(narrative(verdict=""), "en")


def test_html_escapes_model_and_user_content():
    report = {
        "id": "a" * 32,
        "createdAt": "2026-11-30T10:00:00+00:00",
        "targetUrl": "https://example.com/<script>alert(1)</script>",
        "language": "en",
        "persona": {"name": "<b>Reviewer</b>", "tagline": "Tester"},
        "score": 70,
        "verdict": "<script>alert('x')</script>",
        "firstImpression": "<img src=x onerror=alert(1)>",
        "journey": [{"step": "<b>Step</b>", "detail": "<script>x</script>", "wait_seconds": 1, "feeling": "smooth"}],
        "visualFindings": [{"issue": "<svg onload=alert(1)>", "impact": "<script>y</script>"}],
        "churnPoints": [{"step": "/pricing", "moment": "<script>m</script>", "why_it_almost_lost_me": "nearly left", "severity": "high"}],
        "retentionMoments": [{"moment": "found refund", "why_i_stayed": "stayed"}],
        "top3": [
            {"title": "<script>a</script>", "why": "b", "expected_effect": "c"},
            {"title": "d", "why": "e", "expected_effect": "f"},
            {"title": "g", "why": "h", "expected_effect": "i"},
        ],
        "closingQuote": "<script>z</script>",
        "screenshots": [],
        "metrics": {"pages": 1},
    }
    html = render_report_html(report, is_owner=True, share_enabled=False, share_url="")
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html
    assert "&lt;img src=x" in html
    assert "&lt;svg onload" in html
    assert "Where I almost left" in html
    assert "Why I stayed" in html


def test_html_includes_keyframe_replay_when_screenshots_exist():
    report = {
        "id": "a" * 32,
        "createdAt": "2026-12-02T10:00:00+00:00",
        "targetUrl": "https://example.com/",
        "language": "en",
        "persona": {"name": "Reviewer", "tagline": "Tester"},
        "score": 80,
        "verdict": "Clear offer.",
        "firstImpression": "Understood quickly.",
        "journey": [
            {"step": "Landing", "detail": "Scanned the headline.", "wait_seconds": 1.0, "feeling": "smooth"},
            {"step": "Pricing", "detail": "Hesitated over the refund.", "wait_seconds": 3.0, "feeling": "hesitated"},
        ],
        "visualFindings": [{"issue": "Crowded hero", "impact": "CTA competes."}],
        "churnPoints": [
            {"step": "Pricing", "moment": "No refund promise", "why_it_almost_lost_me": "I nearly left", "severity": "high"}
        ],
        "retentionMoments": [],
        "top3": [
            {"title": "One CTA", "why": "Reduce choice", "expected_effect": "More clicks"},
            {"title": "Show refund", "why": "Reduce risk", "expected_effect": "More checkouts"},
            {"title": "Bigger text", "why": "Readability", "expected_effect": "Better comprehension"},
        ],
        "closingQuote": "I would try it.",
        "screenshots": [
            {"file": "01-entry.png", "label": "First screen", "caption": "The first screen"},
            {"file": "02-pricing.png", "label": "Pricing", "caption": "Pricing page"},
        ],
        "timeline": [
            {"atSeconds": 1.2, "phase": "enter", "action": "Opened the homepage", "detail": "", "waitSeconds": 1.2},
        ],
        "metrics": {"pages": 2},
    }
    html = render_report_html(report, is_owner=True, share_enabled=False, share_url="")
    assert 'id="keyframe-replay"' in html
    assert 'id="replay-data"' in html
    assert 'id="replay-track"' in html
    assert 'aria-pressed="false"' in html
    assert f'/media/{"a" * 32}/01-entry.png' in html
    assert 'id="replay-ask"' in html


def test_html_omits_keyframe_replay_without_usable_screenshots():
    base = {
        "id": "b" * 32,
        "createdAt": "2026-12-02T10:00:00+00:00",
        "targetUrl": "https://example.com/",
        "language": "en",
        "persona": {"name": "Reviewer", "tagline": "Tester"},
        "score": 70,
        "verdict": "Clear offer.",
        "firstImpression": "Understood quickly.",
        "journey": [{"step": "Landing", "detail": "Read.", "wait_seconds": 1.0, "feeling": "smooth"}],
        "visualFindings": [],
        "top3": [
            {"title": "A", "why": "B", "expected_effect": "C"},
            {"title": "D", "why": "E", "expected_effect": "F"},
            {"title": "G", "why": "H", "expected_effect": "I"},
        ],
        "closingQuote": "Done.",
        "metrics": {"pages": 1},
    }
    for screenshots in ([], [{"file": "../secret.png", "label": "Bad", "caption": "Bad"}]):
        html = render_report_html(
            {**base, "screenshots": screenshots},
            is_owner=True,
            share_enabled=False,
            share_url="",
        )
        assert 'id="keyframe-replay"' not in html


def test_replay_payload_escapes_script_end_tags():
    report = {
        "id": "c" * 32,
        "createdAt": "2026-12-02T10:00:00+00:00",
        "targetUrl": "https://example.com/",
        "language": "en",
        "persona": {"name": "Reviewer", "tagline": "Tester"},
        "score": 70,
        "verdict": "Clear offer.",
        "firstImpression": "Understood quickly.",
        "journey": [{"step": "Landing", "detail": "Read.", "wait_seconds": 1.0, "feeling": "smooth"}],
        "visualFindings": [],
        "top3": [
            {"title": "A", "why": "B", "expected_effect": "C"},
            {"title": "D", "why": "E", "expected_effect": "F"},
            {"title": "G", "why": "H", "expected_effect": "I"},
        ],
        "closingQuote": "Done.",
        "screenshots": [{"file": "01-entry.png", "label": "First", "caption": "</script><script>alert(1)</script>"}],
        "metrics": {"pages": 1},
    }
    html = render_report_html(report, is_owner=False, share_enabled=False, share_url="")
    assert "</script><script>alert" not in html
    assert "<\\/script><script>alert" in html


def test_markdown_contains_human_report_sections():
    report = {
        "id": "a" * 32,
        "createdAt": "2026-11-30T10:00:00+00:00",
        "targetUrl": "https://example.com/",
        "language": "en",
        "persona": {"name": "Impatient first-timer", "tagline": "Five seconds"},
        "score": 82,
        "verdict": "Clear offer.",
        "firstImpression": "I knew what it was.",
        "journey": [{"step": "Landing", "detail": "Read the headline.", "wait_seconds": 1.0, "feeling": "smooth"}],
        "visualFindings": [{"issue": "Crowded hero", "impact": "CTA competes."}],
        "churnPoints": [{"step": "/pricing", "moment": "I could not see the pack price", "why_it_almost_lost_me": "I nearly left", "severity": "high"}],
        "retentionMoments": [{"moment": "The refund policy was easy to find", "why_i_stayed": "It reduced my risk"}],
        "top3": [
            {"title": "One CTA", "why": "Reduce choice", "expected_effect": "More clicks"},
            {"title": "Show refund", "why": "Reduce risk", "expected_effect": "More checkouts"},
            {"title": "Bigger text", "why": "Readability", "expected_effect": "Better comprehension"},
        ],
        "closingQuote": "I would try it.",
        "screenshots": [{"file": "01.png", "label": "First", "caption": "First screen"}],
        "metrics": {"pages": 1, "entry_load_ms": 900},
    }
    markdown = render_markdown(report)
    assert "## First impression" in markdown
    assert "## The walkthrough" in markdown
    assert "## Top 3 changes worth making first" in markdown
    assert "## Where I almost left" in markdown
    assert "## Why I stayed" in markdown
    assert "![First screen]" in markdown
