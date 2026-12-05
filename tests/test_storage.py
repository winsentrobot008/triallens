import sqlite3
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import DatabaseConfigError, SCHEMA_POSTGRES, Store, _translate_postgres
from app.main import _cleanup, _purge_expired, create_app
from app.storage import LocalStorage, S3Storage, StorageError, create_storage, report_key, upload_key
from tests.helpers import make_settings, no_jobs, seed_completed_report, visitor_from_client


def test_report_and_media_read_from_storage(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    settings = make_settings(
        tmp_path,
        data_dir=tmp_path / "data",
        storage_root=tmp_path / "objects",
        db_path=tmp_path / "data" / "db.sqlite3",
    )
    application = create_app(settings)
    with TestClient(application) as client:
        client.get("/")
        visitor_id = visitor_from_client(client)
        report_id = "c" * 32
        seed_completed_report(application, visitor_id, report_id)
        report_bytes = (settings.data_dir / "reports" / report_id / "report.json").read_bytes()
        shot_bytes = (settings.data_dir / "reports" / report_id / "screenshots" / "01-entry.png").read_bytes()
        application.state.storage.put_bytes(report_key(report_id, "report.json"), report_bytes)
        application.state.storage.put_bytes(report_key(report_id, "screenshots", "01-entry.png"), shot_bytes)
        application.state.store.update_report(report_id, share_enabled=1)

        assert client.get(f"/r/{report_id}").status_code == 200
        media = client.get(f"/media/{report_id}/01-entry.png")
        assert media.status_code == 200
        assert media.content == shot_bytes
        assert client.get(f"/r/{report_id}.md").status_code == 200


def test_delete_route_reclaims_storage_keys(tmp_path, monkeypatch):
    no_jobs(monkeypatch)
    settings = make_settings(
        tmp_path,
        data_dir=tmp_path / "data",
        storage_root=tmp_path / "objects",
        db_path=tmp_path / "data" / "db.sqlite3",
    )
    application = create_app(settings)
    with TestClient(application) as client:
        client.get("/")
        visitor_id = visitor_from_client(client)
        report_id = "d" * 32
        seed_completed_report(application, visitor_id, report_id)
        application.state.storage.put_bytes(report_key(report_id, "report.json"), b"{}")
        application.state.storage.put_bytes(report_key(report_id, "screenshots", "01-entry.png"), b"png")

        assert client.delete(f"/api/reports/{report_id}").status_code == 200
        assert application.state.store.get_report(report_id) is None
        assert application.state.storage.list_keys(report_key(report_id)) == []


def test_invalid_database_url_fails_closed(tmp_path):
    with pytest.raises(DatabaseConfigError) as error:
        Store(tmp_path / "db.sqlite3", "mysql://user:pass@db/triallens")
    assert error.value.code == "DATABASE_URL_INVALID"


def test_postgres_sql_translation_keeps_sqlite_fallback_unchanged():
    sql = (
        "BEGIN IMMEDIATE; "
        "INSERT OR IGNORE INTO visitors(id, created_at) VALUES (?, ?); "
        "SELECT COUNT(*) FROM reports WHERE substr(created_at, 1, 10) = ?; "
        "UPDATE visitors SET free_used = MAX(free_used - 1, 0) WHERE id = ?;"
    )
    translated = _translate_postgres(sql)
    assert "%s" in translated and "?" not in translated
    assert "pg_advisory_xact_lock" in translated
    assert "BEGIN IMMEDIATE" not in translated
    assert "ON CONFLICT DO NOTHING" in translated
    assert "LEFT(created_at, 10)" in translated
    assert "GREATEST(free_used - 1, 0)" in translated
    assert "AUTOINCREMENT" not in SCHEMA_POSTGRES
    assert "SERIAL PRIMARY KEY" in SCHEMA_POSTGRES


def test_local_storage_roundtrip_and_prefix_delete(tmp_path):
    storage = LocalStorage(tmp_path / "objects")
    storage.put_bytes("reports/a/report.json", b"{}", "application/json")
    storage.put_bytes("reports/a/screenshots/01.png", b"png", "image/png")
    storage.put_bytes("uploads/u/frames/01.jpg", b"jpg", "image/jpeg")

    assert storage.get_bytes("reports/a/report.json") == b"{}"
    assert storage.exists("reports/a/screenshots/01.png")
    assert storage.list_keys("reports/a") == [
        "reports/a/report.json",
        "reports/a/screenshots/01.png",
    ]
    stream = storage.open_stream("reports/a/report.json")
    assert stream is not None and stream.content_type == "application/json"
    assert stream.stream.read() == b"{}"
    stream.stream.close()
    extra = storage.get_stream("reports/a/report.json")
    assert extra is not None
    extra.stream.close()

    storage.delete_keys(["reports/a/report.json"])
    assert not storage.exists("reports/a/report.json")
    storage.delete_prefix("reports/a")
    assert storage.list_keys("reports/a") == []
    assert storage.exists("uploads/u/frames/01.jpg")


def test_local_storage_rejects_path_escape(tmp_path):
    storage = LocalStorage(tmp_path / "objects")
    for key in ("../secrets", "/etc/passwd", "reports/../../x"):
        with pytest.raises(StorageError):
            storage.put_bytes(key, b"x")


def test_storage_config_and_driver_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIALLENS_STORAGE_DRIVER", "s3")
    monkeypatch.setenv("TRIALLENS_S3_BUCKET", "triallens-test")
    monkeypatch.setenv("TRIALLENS_S3_ENDPOINT", "https://r2.example")
    monkeypatch.setenv("TRIALLENS_S3_PREFIX", "prod")
    monkeypatch.setenv("TRIALLENS_DATABASE_URL", "postgresql://user:pass@db/triallens")
    monkeypatch.setenv("TRIALLENS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TRIALLENS_WORK_DIR", str(tmp_path / "work"))
    settings = Settings()
    assert settings.storage_driver == "s3"
    assert settings.s3_bucket == "triallens-test"
    assert settings.s3_endpoint == "https://r2.example"
    assert settings.s3_prefix == "prod"
    assert settings.database_url.startswith("postgresql://")
    assert settings.work_dir == tmp_path / "work"

    local = make_settings(tmp_path, storage_driver="local", storage_root=tmp_path / "objects")
    assert isinstance(create_storage(local), LocalStorage)
    with pytest.raises(StorageError):
        create_storage(make_settings(tmp_path, storage_driver="s3", s3_bucket=""))


class _FakeBody:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.closed = False

    def read(self) -> bytes:
        return self.data

    def close(self) -> None:
        self.closed = True


class _FakeClientError(Exception):
    def __init__(self, code: str) -> None:
        self.response = {
            "Error": {"Code": code},
            "ResponseMetadata": {"HTTPStatusCode": 404 if code in {"NoSuchKey", "404"} else 500},
        }
        super().__init__(code)


class _FakePaginator:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    def paginate(self, Bucket, Prefix=""):
        yield {"Contents": [{"Key": key} for key in sorted(self.objects) if key.startswith(Prefix)]}


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_object(self, Bucket, Key, Body, ContentType):
        assert Bucket == "bucket"
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _FakeClientError("NoSuchKey")
        return {"Body": _FakeBody(self.objects[Key]), "ContentType": "application/octet-stream"}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _FakeClientError("NoSuchKey")
        return {}

    def delete_objects(self, Bucket, Delete):
        for item in Delete["Objects"]:
            self.objects.pop(item["Key"], None)

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return _FakePaginator(self.objects)


def test_s3_storage_adapter_with_fake_client(monkeypatch):
    fake_client = _FakeS3Client()
    fake_boto3 = types.ModuleType("boto3")
    fake_boto3.client = lambda *args, **kwargs: fake_client
    fake_config = types.ModuleType("botocore.config")
    fake_config.Config = lambda **kwargs: kwargs
    fake_exceptions = types.ModuleType("botocore.exceptions")
    fake_exceptions.ClientError = _FakeClientError
    fake_botocore = types.ModuleType("botocore")
    fake_botocore.config = fake_config
    fake_botocore.exceptions = fake_exceptions
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    monkeypatch.setitem(sys.modules, "botocore", fake_botocore)
    monkeypatch.setitem(sys.modules, "botocore.config", fake_config)
    monkeypatch.setitem(sys.modules, "botocore.exceptions", fake_exceptions)

    settings = make_settings(
        Path("."),
        storage_driver="s3",
        s3_bucket="bucket",
        s3_prefix="prod",
        s3_region="auto",
    )
    storage = S3Storage(settings)
    storage.put_bytes("reports/a/report.json", b"{}", "application/json")
    assert fake_client.objects == {"prod/reports/a/report.json": b"{}"}
    assert storage.get_bytes("reports/a/report.json") == b"{}"
    assert storage.exists("reports/a/report.json")
    assert storage.list_keys("reports/a") == ["reports/a/report.json"]
    assert storage.open_stream("reports/a/report.json").stream.read() == b"{}"
    storage.delete_prefix("reports/a")
    assert fake_client.objects == {}


def test_cleanup_removes_expired_report_and_messages_from_storage(tmp_path):
    storage = LocalStorage(tmp_path / "objects")
    settings = make_settings(
        tmp_path,
        data_dir=tmp_path,
        storage_root=tmp_path / "objects",
        db_path=tmp_path / "db.sqlite3",
        report_retention_days=30,
    )
    store = Store(settings.db_path)
    report_id = "e" * 32
    upload_id = "b" * 32
    ok, code = store.begin_trial(
        report_id=report_id,
        visitor_id="visitor",
        ip_hash="ip",
        target_url="https://example.com/",
        persona="paid-buyer",
        language="en",
        custom_goal="",
        mode="upload",
        upload_id=upload_id,
        free_per_visitor=1,
        free_per_ip_day=2,
        daily_cap=10,
    )
    assert ok, code
    store.add_message(
        report_id=report_id,
        visitor_id="visitor",
        persona_id="paid-buyer",
        question="q",
        answer="a",
        evidence=[],
        prompt_tokens=1,
        completion_tokens=1,
    )
    storage.put_bytes(report_key(report_id, "report.json"), b"{}")
    storage.put_bytes(report_key(report_id, "screenshots", "01.png"), b"png")
    storage.put_bytes(upload_key(upload_id, "metadata.json"), b"{}")
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("UPDATE reports SET created_at = ? WHERE id = ?", (old, report_id))
        conn.commit()

    _cleanup(settings, store, storage)

    assert store.get_report(report_id) is None
    assert store.count_messages(report_id) == 0
    assert storage.list_keys(f"reports/{report_id}") == []
    assert storage.list_keys(f"uploads/{upload_id}") == []


def test_upload_ownership_and_orphan_purge(tmp_path):
    settings = make_settings(
        tmp_path,
        data_dir=tmp_path,
        storage_root=tmp_path / "objects",
        db_path=tmp_path / "db.sqlite3",
        report_retention_days=30,
    )
    store = Store(settings.db_path)
    used_upload = "a" * 32
    orphan_upload = "b" * 32
    store.add_upload(used_upload, "visitor-a")
    store.add_upload(orphan_upload, "visitor-b")
    assert store.upload_owner(used_upload) == "visitor-a"

    ok, code = store.begin_trial(
        report_id="2" * 32,
        visitor_id="visitor-a",
        ip_hash="ip-a",
        target_url="Uploaded product demo",
        persona="paid-buyer",
        language="en",
        custom_goal="",
        mode="upload",
        upload_id=used_upload,
        free_per_visitor=5,
        free_per_ip_day=20,
        daily_cap=50,
    )
    assert ok, code

    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("UPDATE uploads SET created_at = ?", (old,))
        conn.commit()

    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    assert store.purge_orphan_uploads(cutoff) == [orphan_upload]
    assert store.upload_owner(used_upload) == "visitor-a"
    assert store.upload_owner(orphan_upload) is None
    storage = LocalStorage(tmp_path / "objects")
    settings = make_settings(
        tmp_path,
        data_dir=tmp_path,
        storage_root=tmp_path / "objects",
        db_path=tmp_path / "db.sqlite3",
        report_retention_days=30,
    )
    store = Store(settings.db_path)
    expired_id = "f" * 32
    active_id = "1" * 32
    for index, report_id in enumerate((expired_id, active_id)):
        ok, code = store.begin_trial(
            report_id=report_id,
            visitor_id=f"visitor-{index}",
            ip_hash=f"ip-{index}",
            target_url="https://example.com/",
            persona="paid-buyer",
            language="en",
            custom_goal="",
            mode="url",
            upload_id=None,
            free_per_visitor=1,
            free_per_ip_day=2,
            daily_cap=10,
        )
        assert ok, code
    store.update_report(expired_id, status="completed", stage=4, score=70)
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("UPDATE reports SET created_at = ? WHERE id = ?", (old, expired_id))
        conn.commit()
    storage.put_bytes(report_key(expired_id, "report.json"), b"{}")
    storage.put_bytes(report_key(active_id, "report.json"), b"{}")

    _purge_expired(settings, store, storage)

    assert store.get_report(expired_id) is None
    assert storage.list_keys(f"reports/{expired_id}") == []
    active = store.get_report(active_id)
    assert active is not None and active["status"] == "queued"
    assert storage.exists(report_key(active_id, "report.json"))
