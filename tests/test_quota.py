from app.db import Store


def start(store, report_id, visitor_id, ip_hash="ip-a", visitor_limit=1, ip_limit=3, cap=10):
    return store.begin_trial(
        report_id=report_id,
        visitor_id=visitor_id,
        ip_hash=ip_hash,
        target_url="https://example.com/",
        persona="impatient-newbie",
        language="en",
        custom_goal="",
        mode="url",
        upload_id=None,
        free_per_visitor=visitor_limit,
        free_per_ip_day=ip_limit,
        daily_cap=cap,
    )


def test_free_trial_is_granted_once_and_refunded(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    ok, code = start(store, "a" * 32, "visitor-1")
    assert ok and code == "OK"
    ok, code = start(store, "b" * 32, "visitor-1")
    assert not ok and code == "FREE_TRIAL_USED"

    assert store.refund_trial("a" * 32, "test_refund")
    assert not store.refund_trial("a" * 32, "duplicate")
    visitor = store.get_visitor("visitor-1")
    assert visitor["free_used"] == 0

    ok, code = start(store, "c" * 32, "visitor-1")
    assert ok, code


def test_ip_day_limit_applies_across_visitors(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    ok, _ = start(store, "a" * 32, "visitor-1", ip_hash="shared", ip_limit=1)
    assert ok
    ok, code = start(store, "b" * 32, "visitor-2", ip_hash="shared", ip_limit=1)
    assert not ok and code == "DAILY_IP_LIMIT"

    store.refund_trial("a" * 32, "test_refund")
    ok, code = start(store, "c" * 32, "visitor-2", ip_hash="shared", ip_limit=1)
    assert ok, code


def test_daily_cap_counts_only_non_failed_reports(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    ok, _ = start(store, "a" * 32, "visitor-1", ip_limit=10, cap=1)
    assert ok
    ok, code = start(store, "b" * 32, "visitor-2", ip_limit=10, cap=1)
    assert not ok and code == "DAILY_CAP_REACHED"

    store.fail_report("a" * 32, "TEST", "failed")
    store.refund_trial("a" * 32, "test_refund")
    ok, code = start(store, "c" * 32, "visitor-2", ip_limit=10, cap=1)
    assert ok, code


def test_admin_bypasses_limits_but_machine_bypass_is_explicit(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    for index in range(3):
        ok, code = start(store, f"{index:032x}", f"visitor-{index}", ip_limit=1, cap=1)
        if index == 0:
            assert ok, code
        else:
            assert not ok
    ok, code = store.begin_trial(
        report_id="f" * 32,
        visitor_id="admin-visitor",
        ip_hash="admin-ip",
        target_url="https://example.com/",
        persona="impatient-newbie",
        language="en",
        custom_goal="",
        mode="url",
        upload_id=None,
        free_per_visitor=1,
        free_per_ip_day=1,
        daily_cap=1,
        admin=True,
    )
    assert ok, code


def test_admin_or_bypass_refund_does_not_touch_free_quota(tmp_path):
    import sqlite3

    store = Store(tmp_path / "db.sqlite3")
    ok, _ = start(store, "1" * 32, "normal-visitor", ip_hash="shared", ip_limit=10, cap=10)
    assert ok
    ok, code = store.begin_trial(
        report_id="2" * 32,
        visitor_id="admin-visitor",
        ip_hash="shared",
        target_url="https://example.com/",
        persona="paid-buyer",
        personas=["impatient-newbie", "paid-buyer", "skeptical-veteran"],
        language="zh",
        custom_goal="",
        mode="joint",
        upload_id=None,
        free_per_visitor=1,
        free_per_ip_day=10,
        daily_cap=10,
        admin=True,
    )
    assert ok, code
    assert store.refund_trial("2" * 32, "joint_partial_refund")
    visitor = store.get_visitor("admin-visitor")
    assert visitor["free_used"] == 0
    with sqlite3.connect(tmp_path / "db.sqlite3") as conn:
        count = conn.execute(
            "SELECT count FROM ip_usage WHERE ip_hash = ? AND day = date('now')", ("shared",)
        ).fetchone()
    assert count is None or count[0] == 1
