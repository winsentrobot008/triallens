from fastapi.testclient import TestClient

from app.main import create_app

from .helpers import (
    PNG_1PX,
    make_settings,
    no_jobs,
    seed_completed_report,
    visitor_from_client,
)


def new_client(tmp_path, monkeypatch, **overrides):
    no_jobs(monkeypatch)
    app = create_app(make_settings(tmp_path, **overrides))
    return app, TestClient(app)


def test_trial_requires_public_url_and_uses_free_quota(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch, free_trials_per_visitor=1)
    with client:
        client.get("/api/reports")
        response = client.post(
            "/api/trials",
            json={"url": "https://github.com/", "persona": "impatient-newbie", "language": "en"},
        )
        assert response.status_code == 202, response.text
        report_id = response.json()["id"]
        assert len(report_id) == 32

        second = client.post(
            "/api/trials",
            json={"url": "https://github.com/", "persona": "paid-buyer", "language": "en"},
        )
        assert second.status_code == 402
        assert second.json()["code"] == "TRIAL_EXHAUSTED"
        assert second.json()["legacy_code"] == "FREE_TRIAL_USED"

        local = client.post(
            "/api/trials",
            json={"url": "http://127.0.0.1:8095/", "persona": "impatient-newbie"},
        )
        assert local.status_code == 422
        assert local.json()["code"] == "URL_PRIVATE_HOST"


def test_status_is_owner_only(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        client.get("/api/reports")
        created = client.post(
            "/api/trials",
            json={"url": "https://github.com/", "persona": "visual-critic"},
        )
        assert created.status_code == 202
        report_id = created.json()["id"]
        status = client.get(f"/api/trials/{report_id}")
        assert status.status_code == 200
        assert status.json()["status"] in {"queued", "running"}
        assert status.json()["mode"] == "url"
        assert status.json()["personas"] == ["visual-critic"]
        assert status.json()["partial"] is False

        other = TestClient(app)
        with other:
            assert other.get(f"/api/trials/{report_id}").status_code == 404


def test_private_report_share_and_delete_permissions(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    settings = app.state.settings
    with client:
        client.get("/api/reports")
        visitor_id = visitor_from_client(client)
        report_id = "a" * 32
        seed_completed_report(app, visitor_id, report_id)

        owner_view = client.get(f"/r/{report_id}")
        assert owner_view.status_code == 200
        assert "&lt;" not in owner_view.text or "score" in owner_view.text

        other = TestClient(app)
        with other:
            assert other.get(f"/r/{report_id}").status_code == 404
            assert other.get(f"/media/{report_id}/01-entry.png").status_code == 404
            assert other.delete(f"/api/reports/{report_id}").status_code == 404

        shared = client.post(f"/api/reports/{report_id}/share", json={"enabled": True})
        assert shared.status_code == 200
        assert shared.json()["shareUrl"].endswith(f"/r/{report_id}")

        with TestClient(app) as anon:
            public_view = anon.get(f"/r/{report_id}")
            assert public_view.status_code == 200
            assert anon.get(f"/media/{report_id}/01-entry.png").status_code == 200
            assert anon.delete(f"/api/reports/{report_id}").status_code == 404

        deleted = client.delete(f"/api/reports/{report_id}")
        assert deleted.status_code == 200
        assert not (settings.data_dir / "reports" / report_id).exists()
        with TestClient(app) as anon:
            assert anon.get(f"/r/{report_id}").status_code == 404


def test_machine_endpoint_fails_closed_without_payment_config(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        response = client.post(
            "/api/v1/trials",
            json={"url": "https://github.com/", "persona": "impatient-newbie"},
        )
        assert response.status_code == 503
        assert response.json()["code"] == "PAYMENTS_NOT_CONFIGURED"


def test_machine_endpoint_returns_402_when_x402_is_configured(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch, x402_address="0x0000000000000000000000000000000000000000")
    with client:
        response = client.post(
            "/api/v1/trials",
            json={"url": "https://github.com/", "persona": "impatient-newbie"},
        )
        assert response.status_code == 402
        payload = response.json()
        assert payload["x402Version"] == 1
        assert payload["accepts"][0]["asset"] == "USDT"


def test_machine_endpoint_accepts_bearer_key(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch, api_keys=("machine-key",))
    with client:
        response = client.post(
            "/api/v1/trials",
            headers={"Authorization": "Bearer machine-key"},
            json={"url": "https://github.com/", "persona": "paid-buyer"},
        )
        assert response.status_code == 202, response.text
        report_id = response.json()["id"]
        status = client.get(
            f"/api/v1/trials/{report_id}",
            headers={"Authorization": "Bearer machine-key"},
        )
        assert status.status_code == 200
        assert status.json()["status"] == "queued"
        unauthorized = client.get(f"/api/v1/trials/{report_id}")
        assert unauthorized.status_code == 401
        assert unauthorized.json()["code"] == "AUTH_REQUIRED"


def test_machine_key_cannot_read_another_keys_report(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch, api_keys=("machine-key", "other-key"))
    with client:
        created = client.post(
            "/api/v1/trials",
            headers={"Authorization": "Bearer machine-key"},
            json={"url": "https://github.com/", "persona": "paid-buyer"},
        )
        assert created.status_code == 202, created.text
        report_id = created.json()["id"]

        owned = client.get(
            f"/api/v1/trials/{report_id}",
            headers={"Authorization": "Bearer machine-key"},
        )
        assert owned.status_code == 200
        foreign = client.get(
            f"/api/v1/trials/{report_id}",
            headers={"Authorization": "Bearer other-key"},
        )
        assert foreign.status_code == 404
        browser_route = client.get(
            f"/api/trials/{report_id}",
            headers={"Authorization": "Bearer other-key"},
        )
        assert browser_route.status_code == 404


def test_admin_login_and_stats(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        session = client.get("/api/admin/session")
        assert session.status_code == 200
        assert session.json()["admin"] is False
        wrong = client.post("/api/admin/login", json={"username": "admin", "password": "nope"})
        assert wrong.status_code == 401
        good = client.post("/api/admin/login", json={"username": "admin", "password": "admin-secret"})
        assert good.status_code == 200
        assert client.get("/api/admin/session").json()["admin"] is True
        stats = client.get("/api/admin/stats")
        assert stats.status_code == 200
        assert "reports_total" in stats.json()["stats"]
        reports = client.get("/api/admin/reports")
        assert reports.status_code == 200
        assert isinstance(reports.json()["reports"], list)


def test_foreign_origin_is_rejected(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        response = client.post(
            "/api/trials",
            headers={"Origin": "https://evil.example"},
            json={"url": "https://github.com/", "persona": "impatient-newbie"},
        )
        assert response.status_code == 403
        assert response.json()["code"] == "ORIGIN_BLOCKED"


def test_upload_fails_closed_without_vision(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        response = client.post(
            "/api/uploads",
            files={"file": ("shot.png", PNG_1PX, "image/png")},
            data={"language": "en"},
        )
        assert response.status_code == 503
        assert response.json()["code"] == "VISION_NOT_CONFIGURED"


def test_legal_and_machine_documents_are_served(tmp_path, monkeypatch):
    app, client = new_client(tmp_path, monkeypatch)
    with client:
        config = client.get("/api/config").json()
        assert len(config["personas"]) == 5
        assert any(item["id"] == "skeptical-veteran" for item in config["personas"])
        assert config["retentionDays"] == 30
        assert config["storage"]["driver"] == "local"
        assert config["payments"]["paypal"] is False
        assert config["payments"]["methods"] == []
        assert client.get("/privacy").status_code == 200
        assert client.get("/terms").status_code == 200
        assert client.get("/refund").status_code == 200
        assert client.get("/llms.txt").status_code == 200
        assert client.get("/openapi.yaml").status_code == 200
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["paymentsReady"] is False
