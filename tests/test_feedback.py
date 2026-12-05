import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import PRODUCT_DIR
from app.feedback_store import (
    normalize_feedback_page,
    normalize_feedback_text,
    resolve_feedback_root,
)
from app.main import create_app

from .helpers import make_settings, no_jobs, seed_completed_report, visitor_from_client


def new_client(tmp_path, monkeypatch, **overrides):
    no_jobs(monkeypatch)
    app = create_app(make_settings(tmp_path, **overrides))
    return app, TestClient(app)


def post_feedback(client: TestClient, **overrides):
    payload = {
        "message": "I waited six seconds and could not find the price.",
        "page": "/",
        "reportId": None,
        "contact": "",
        "language": "en",
        "website": "",
    }
    payload.update(overrides)
    return client.post("/api/feedback", json=payload)


def test_feedback_text_and_page_normalization():
    assert normalize_feedback_text("  a\n\n\n  b  ") == "a b"
    assert normalize_feedback_text("\x00a\x07b") == "ab"
    assert normalize_feedback_page("/r/" + "a" * 32 + "?x=1#y") == "/r/" + "a" * 32
    assert normalize_feedback_page("//evil.example/path") == "/"
    assert normalize_feedback_page("not-a-path") == "/"


def test_feedback_saves_normalized_note(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    report_id = "b" * 32
    with client:
        response = post_feedback(
            client,
            message="  I\n\nwaited   six seconds  ",
            page=f"/r/{report_id}?from=share#top",
            reportId=report_id,
        )
        assert response.status_code == 200, response.text
        feedback_id = response.json()["id"]
        assert len(feedback_id) == 32

    files = list((tmp_path / "feedback").glob(f"*/feedback-{feedback_id}.json"))
    assert len(files) == 1
    record = json.loads(files[0].read_text(encoding="utf-8"))
    assert record["message"] == "I waited six seconds"
    assert record["page"] == f"/r/{report_id}"
    assert record["reportId"] == report_id
    assert record["contact"] is None

    index = (tmp_path / "feedback" / "index.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(index) == 1
    line = json.loads(index[0])
    assert line["id"] == feedback_id
    assert line["hasContact"] is False
    assert line["preview"] == "I waited six seconds"


def test_feedback_normalizes_contact_and_report_id(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        response = post_feedback(
            client,
            contact="  buyer@example.com  ",
            reportId="not-a-report-id",
            page="https://example.com/private",
        )
        assert response.status_code == 200, response.text
        feedback_id = response.json()["id"]

    record = json.loads(
        next((tmp_path / "feedback").glob(f"*/feedback-{feedback_id}.json")).read_text(
            encoding="utf-8"
        )
    )
    assert record["contact"] == "buyer@example.com"
    assert record["reportId"] is None
    assert record["page"] == "/"


def test_feedback_short_message_uses_app_error_shape(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        response = post_feedback(client, message="a\n\n\n b")
        assert response.status_code == 422
        body = response.json()
        assert body["ok"] is False
        assert body["code"] == "FEEDBACK_TOO_SHORT"
        assert isinstance(body["detail"], str)


def test_feedback_pydantic_error_uses_app_error_shape(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        response = client.post("/api/feedback", json={"message": 123})
        assert response.status_code == 422
        body = response.json()
        assert body["ok"] is False
        assert body["code"] == "VALIDATION_ERROR"
        assert isinstance(body["detail"], str)


def test_feedback_honeypot_is_silent(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        response = post_feedback(client, website="https://spam.example")
        assert response.status_code == 200
        assert response.json()["ok"] is True
    assert not list((tmp_path / "feedback").glob("*/feedback-*.json"))


def test_feedback_hourly_rate_limit(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        for index in range(5):
            response = post_feedback(client, message=f"Valid note number {index}.")
            assert response.status_code == 200, response.text
        blocked = post_feedback(client, message="This one should be blocked.")
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "RATE_LIMITED"


def test_feedback_global_daily_cap(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch, feedback_daily_cap=1)
    with client:
        first = post_feedback(client, message="First note for today.")
        assert first.status_code == 200, first.text
        second = post_feedback(client, message="Second note for today.")
        assert second.status_code == 429
        assert second.json()["code"] == "FEEDBACK_DAILY_CAP"


def test_feedback_root_rejects_app_tree_in_production(tmp_path):
    inside = make_settings(tmp_path, env="production", storage_root=PRODUCT_DIR)
    with pytest.raises(RuntimeError):
        resolve_feedback_root(inside)

    outside = make_settings(tmp_path, env="production", storage_root=tmp_path)
    assert resolve_feedback_root(outside) == (tmp_path / "feedback").resolve()


def test_index_page_has_008ai_link_and_feedback_dialog(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        page = client.get("/")
        assert page.status_code == 200
        html = page.text
        assert 'href="https://008ai.online"' in html
        assert 'id="feedback-open"' in html
        assert '<form id="feedback-form" method="dialog"' in html
        assert 'id="feedback-submit" disabled' in html
        assert "mailto:hello@008ai.online" in html


def test_report_page_has_008ai_link_and_feedback_dialog(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        client.get("/api/reports")
        seed_completed_report(app, visitor_from_client(client))
        page = client.get(f"/r/{'a' * 32}")
        assert page.status_code == 200
        html = page.text
        assert 'href="https://008ai.online"' in html
        assert "008AI Home" in html
        assert "Back to 008AI" in html
        assert 'id="feedback-open"' in html
        assert '<form id="feedback-form" method="dialog"' in html

