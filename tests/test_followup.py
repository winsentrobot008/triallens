import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.deepseek import FollowupAnswer, LlmError, ReportWriter

from .helpers import make_settings, no_jobs, seed_completed_report, visitor_from_client


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    app = create_app(make_settings(tmp_path, followup_max_rounds=5))
    with TestClient(app) as client:
        yield client, app


def fake_answer(self, **kwargs):
    return FollowupAnswer(
        data={"answer": "因为价格藏得太深，我在第 2 步停住了。", "evidence": [{"label": "首页首屏", "step": "首页初看"}]},
        usage={"prompt_tokens": 80, "completion_tokens": 40},
    )


def test_followup_owner_permissions_and_rounds(app_client, monkeypatch):
    client, app = app_client
    monkeypatch.setattr(ReportWriter, "answer_followup", fake_answer)
    client.get("/api/reports")
    visitor_id = visitor_from_client(client)
    report_id = "b" * 32
    seed_completed_report(app, visitor_id, report_id)

    history = client.get(f"/api/trials/{report_id}/ask")
    assert history.status_code == 200
    payload = history.json()
    assert payload["remaining"] == 5
    assert payload["messages"] == []
    assert payload["personas"][0]["id"] == "impatient-newbie"

    answer = client.post(
        f"/api/trials/{report_id}/ask",
        json={"question": "为什么第 2 步犹豫？"},
    )
    assert answer.status_code == 200, answer.text
    assert "价格" in answer.json()["answer"]
    assert answer.json()["remaining"] == 4
    assert answer.json()["evidence"][0]["step"] == "首页初看"

    history = client.get(f"/api/trials/{report_id}/ask").json()
    assert len(history["messages"]) == 1
    assert history["remaining"] == 4

    other = TestClient(app)
    with other:
        assert other.get(f"/api/trials/{report_id}/ask").status_code == 404
        assert other.post(f"/api/trials/{report_id}/ask", json={"question": "hello"}).status_code == 404


def test_followup_limit_and_failure_does_not_consume(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    app = create_app(make_settings(tmp_path, followup_max_rounds=1))
    with TestClient(app) as client:
        client.get("/api/reports")
        visitor_id = visitor_from_client(client)
        report_id = "c" * 32
        seed_completed_report(app, visitor_id, report_id)

        def failing(self, **kwargs):
            raise LlmError("LLM_UNAVAILABLE", "model down")

        monkeypatch.setattr(ReportWriter, "answer_followup", failing)
        failed = client.post(f"/api/trials/{report_id}/ask", json={"question": "why?"})
        assert failed.status_code == 503
        assert client.get(f"/api/trials/{report_id}/ask").json()["remaining"] == 1

        monkeypatch.setattr(ReportWriter, "answer_followup", fake_answer)
        ok = client.post(f"/api/trials/{report_id}/ask", json={"question": "why?"})
        assert ok.status_code == 200
        assert ok.json()["remaining"] == 0
        blocked = client.post(f"/api/trials/{report_id}/ask", json={"question": "again?"})
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "FOLLOWUP_LIMIT"


def test_public_report_does_not_expose_private_ask_panel(app_client):
    client, app = app_client
    client.get("/api/reports")
    visitor_id = visitor_from_client(client)
    report_id = "d" * 32
    seed_completed_report(app, visitor_id, report_id)
    client.post(f"/api/reports/{report_id}/share", json={"enabled": True})

    owner_html = client.get(f"/r/{report_id}").text
    assert 'id="ask-panel"' in owner_html
    with TestClient(app) as anon:
        public_html = anon.get(f"/r/{report_id}").text
        assert 'id="ask-panel"' not in public_html
