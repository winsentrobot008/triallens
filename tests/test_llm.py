import pytest

from app.services.deepseek import _extract_json, _validate, LlmError


def good():
    return {
        "score": 76,
        "verdict": "Useful, but the price page needs reassurance.",
        "first_impression": "The offer was understandable within seconds.",
        "journey": [
            {"step": "Landing", "detail": "Read the headline.", "wait_seconds": 1.0, "feeling": "smooth"},
            {"step": "Pricing", "detail": "Hesitated at the refund rule.", "wait_seconds": 2.5, "feeling": "hesitated"},
        ],
        "visual_findings": [{"issue": "Crowded hero", "impact": "The CTA competes with links."}],
        "top3": [
            {"title": "One CTA", "why": "Reduce choice", "expected_effect": "More clicks"},
            {"title": "Show refund", "why": "Reduce risk", "expected_effect": "More checkouts"},
            {"title": "Bigger text", "why": "Readability", "expected_effect": "Better comprehension"},
        ],
        "closing_quote": "I would try it.",
    }


def test_extracts_fenced_json():
    payload = '```json\n{"score": 70}\n```'
    assert _extract_json(payload)["score"] == 70


def test_extracts_json_with_prose_around_it():
    payload = 'Here is the report: {"score": 70, "ok": true} Thanks.'
    assert _extract_json(payload)["ok"] is True


def test_rejects_non_json():
    with pytest.raises(LlmError):
        _extract_json("no json here")


def test_caps_oversized_journey_and_visuals():
    data = good()
    data["journey"] = data["journey"] * 12
    data["visual_findings"] = [{"issue": f"i{index}", "impact": "x"} for index in range(20)]
    result = _validate(data, "en")
    assert len(result["journey"]) <= 10
    assert len(result["visual_findings"]) <= 8


def test_unknown_feeling_becomes_hesitated():
    data = good()
    data["journey"][0]["feeling"] = "angry"
    result = _validate(data, "en")
    assert result["journey"][0]["feeling"] == "hesitated"


def test_accepts_explicit_churn_and_retention():
    data = good()
    data["churn_points"] = [
        {"step": "/pricing", "moment": "I could not see the pack price", "why_it_almost_lost_me": "I nearly left", "severity": "high"}
    ]
    data["retention_moments"] = [{"moment": "The refund policy was easy to find", "why_i_stayed": "It reduced my risk"}]
    result = _validate(data, "en")
    assert result["churn_points"][0]["severity"] == "high"
    assert result["retention_moments"][0]["moment"].startswith("The refund policy")


def test_falls_back_to_engine_signals_for_chinese():
    data = good()
    facts = {
        "signals": {
            "behavior": {
                "churnCandidates": [
                    {"code": "slow_load", "step": "/", "reason": "The page took 9s.", "severity": "high"}
                ],
                "retentionCandidates": [{"code": "price_visible", "path": "/pricing"}],
            }
        }
    }
    result = _validate(data, "zh", facts)
    assert result["churn_points"][0]["moment"] == "在 / 等页面出现"
    assert result["retention_moments"][0]["moment"].startswith("看到可读的价格信号")
