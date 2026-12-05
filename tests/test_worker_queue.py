from types import SimpleNamespace

from app.config import Settings
from app.db import Store
from app.main import _sweep_work_dir
from app.worker import _recover_running


def _insert_queued(store: Store, report_id: str) -> None:
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO reports (id, visitor_id, target_url, persona, language, created_at, updated_at) "
            "VALUES (?, 'v1', 'https://example.com', 'impatient-newbie', 'en', "
            "'2026-12-02T00:00:00+00:00', '2026-12-02T00:00:00+00:00')",
            (report_id,),
        )
        conn.commit()


def test_claim_next_report_is_single_claim(tmp_path):
    store = Store(tmp_path / "queue.sqlite3")
    _insert_queued(store, "r-1")

    claimed = store.claim_next_report()
    assert claimed is not None and claimed["id"] == "r-1"
    assert store.get_report("r-1")["status"] == "running"
    assert store.claim_next_report() is None


def test_queue_mode_defaults_inline(monkeypatch):
    monkeypatch.delenv("TRIALLENS_QUEUE_MODE", raising=False)
    assert Settings().queue_mode == "inline"


def test_shutdown_grace_seconds_clamped(monkeypatch):
    monkeypatch.setenv("TRIALLENS_SHUTDOWN_GRACE_SECONDS", "1")
    assert Settings().shutdown_grace_seconds == 5
    monkeypatch.setenv("TRIALLENS_SHUTDOWN_GRACE_SECONDS", "9999")
    assert Settings().shutdown_grace_seconds == 600


def test_sweep_work_dir_removes_stale_entries(tmp_path):
    work = tmp_path / "work"
    (work / "stale" / "nested").mkdir(parents=True)
    (work / "stale.txt").write_text("x", encoding="utf-8")

    _sweep_work_dir(SimpleNamespace(work_dir=work))

    assert work.is_dir()
    assert list(work.iterdir()) == []


def test_recover_running_fails_refunds_and_cleans_storage():
    report_id = "a" * 32

    class StoreStub:
        def __init__(self):
            self.failed = []
            self.refunded = []

        def list_active_reports(self):
            return [{"id": report_id, "status": "running", "upload_id": None}]

        def fail_report(self, rid, code, detail):
            self.failed.append((rid, code))

        def refund_trial(self, rid, reason):
            self.refunded.append((rid, reason))

    class StorageStub:
        def __init__(self):
            self.deleted = []

        def delete_prefix(self, prefix):
            self.deleted.append(prefix)

    store = StoreStub()
    storage = StorageStub()

    _recover_running(store, storage)

    assert store.failed == [(report_id, "INTERRUPTED")]
    assert store.refunded == [(report_id, "interrupted_refund")]
    assert storage.deleted == [f"reports/{report_id}"]
