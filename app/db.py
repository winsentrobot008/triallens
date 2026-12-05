"""SQLite persistence for visitors, reports, quota and waitlist."""

from __future__ import annotations

import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS visitors (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  free_used INTEGER NOT NULL DEFAULT 0,
  paid_credits INTEGER NOT NULL DEFAULT 0,
  is_admin INTEGER NOT NULL DEFAULT 0,
  account_id TEXT
);
CREATE TABLE IF NOT EXISTS reports (
  id TEXT PRIMARY KEY,
  visitor_id TEXT NOT NULL,
  account_id TEXT,
  target_url TEXT NOT NULL,
  persona TEXT NOT NULL,
  personas TEXT NOT NULL DEFAULT '[]',
  language TEXT NOT NULL DEFAULT 'en',
  custom_goal TEXT NOT NULL DEFAULT '',
  mode TEXT NOT NULL DEFAULT 'url',
  upload_id TEXT,
  ip_hash TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'queued',
  stage INTEGER NOT NULL DEFAULT 0,
  stage_label TEXT NOT NULL DEFAULT '',
  score INTEGER,
  error_code TEXT,
  error_detail TEXT,
  share_enabled INTEGER NOT NULL DEFAULT 0,
  refunded INTEGER NOT NULL DEFAULT 0,
  charged INTEGER NOT NULL DEFAULT 1,
  paid_charge INTEGER NOT NULL DEFAULT 0,
  partial INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_reports_visitor ON reports(visitor_id, created_at);
CREATE INDEX IF NOT EXISTS idx_reports_created ON reports(created_at);
CREATE TABLE IF NOT EXISTS billing_orders (
  order_id TEXT PRIMARY KEY,
  app_id TEXT NOT NULL DEFAULT 'triallens',
  visitor_id TEXT NOT NULL,
  account_id TEXT,
  plan_id TEXT NOT NULL,
  credits_total INTEGER NOT NULL,
  currency TEXT NOT NULL,
  amount_minor INTEGER NOT NULL,
  provider TEXT NOT NULL,
  provider_ref TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL,
  paid_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_billing_orders_visitor ON billing_orders(visitor_id, created_at);
CREATE TABLE IF NOT EXISTS report_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  report_id TEXT NOT NULL,
  visitor_id TEXT NOT NULL,
  persona_id TEXT NOT NULL,
  question TEXT NOT NULL,
  answer TEXT NOT NULL,
  evidence TEXT NOT NULL DEFAULT '[]',
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY(report_id) REFERENCES reports(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_report_messages_report ON report_messages(report_id, created_at);
CREATE TABLE IF NOT EXISTS uploads (
  upload_id TEXT PRIMARY KEY,
  visitor_id TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_uploads_created ON uploads(created_at);
CREATE TABLE IF NOT EXISTS ip_usage (
  ip_hash TEXT NOT NULL,
  day TEXT NOT NULL,
  count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (ip_hash, day)
);
CREATE TABLE IF NOT EXISTS quota_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  visitor_id TEXT NOT NULL,
  report_id TEXT,
  delta INTEGER NOT NULL,
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS waitlist (
  email TEXT PRIMARY KEY,
  language TEXT NOT NULL DEFAULT 'en',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS analytics_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  path TEXT NOT NULL DEFAULT '',
  lang TEXT NOT NULL DEFAULT 'en',
  product TEXT NOT NULL DEFAULT '',
  method TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  paid_credits INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS login_tokens (
  token_hash TEXT PRIMARY KEY,
  email TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_login_tokens_email ON login_tokens(email, created_at);
CREATE TABLE IF NOT EXISTS account_sessions (
  session_hash TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_account_sessions_account ON account_sessions(account_id);
"""

SCHEMA_POSTGRES = SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")


class DatabaseConfigError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _translate_postgres(sql: str) -> str:
    value = sql.strip()
    value = value.replace("?", "%s")
    # SQLite's BEGIN IMMEDIATE serialises quota changes. Postgres uses a
    # transaction-scoped advisory lock so multiple web containers cannot
    # over-grant a free trial or daily quota at the same time.
    value = value.replace("BEGIN IMMEDIATE", "SELECT pg_advisory_xact_lock(748392017)")
    value = re.sub(
        r"INSERT\s+OR\s+IGNORE\s+INTO\s+([a-zA-Z_]+)\s*\(([^)]*)\)\s*VALUES\s*\(([^)]*)\)",
        lambda match: f"INSERT INTO {match.group(1)}({match.group(2)}) VALUES ({match.group(3)}) ON CONFLICT DO NOTHING",
        value,
        flags=re.IGNORECASE,
    )
    value = value.replace("substr(created_at, 1, 10)", "LEFT(created_at, 10)")
    value = re.sub(r"MAX\(([^()]*?),\s*0\)", r"GREATEST(\1, 0)", value, flags=re.IGNORECASE)
    return value


class _CompatCursor:
    def __init__(self, cursor: Any, dialect: str) -> None:
        self.cursor = cursor
        self.dialect = dialect

    @property
    def rowcount(self) -> int:
        return int(getattr(self.cursor, "rowcount", 0) or 0)

    def fetchone(self) -> Any:
        return self.cursor.fetchone()

    def fetchall(self) -> Any:
        return self.cursor.fetchall()


class _CompatConnection:
    def __init__(self, connection: Any, dialect: str) -> None:
        self.connection = connection
        self.dialect = dialect

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _CompatCursor:
        if self.dialect == "postgres":
            return _CompatCursor(self.connection.execute(_translate_postgres(sql), params), self.dialect)
        return self.connection.execute(sql, params)

    def executescript(self, script: str) -> None:
        if self.dialect == "postgres":
            for statement in script.split(";"):
                if statement.strip():
                    self.connection.execute(statement)
            return
        self.connection.executescript(script)

    def commit(self) -> None:
        self.connection.commit()

    def rollback(self) -> None:
        self.connection.rollback()

    def close(self) -> None:
        self.connection.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | None, database_url: str = "") -> None:
        self.path = path
        self.database_url = (database_url or "").strip()
        if self.database_url and not self.database_url.startswith(("postgres://", "postgresql://")):
            raise DatabaseConfigError(
                "DATABASE_URL_INVALID",
                "TRIALLENS_DATABASE_URL must be a postgres:// or postgresql:// URL.",
            )
        self.dialect = "postgres" if self.database_url else "sqlite"
        self._lock = threading.Lock()
        if self.dialect == "sqlite":
            if path is None:
                raise DatabaseConfigError("DATABASE_NOT_CONFIGURED", "A SQLite path is required.")
            self.path = path
            self.path.parent.mkdir(parents=True, exist_ok=True)
        elif not self.database_url:
            raise DatabaseConfigError("DATABASE_NOT_CONFIGURED", "A database URL is required.")
        with self._connect() as conn:
            # Web and worker start together and would otherwise run DDL
            # concurrently, which Postgres can deadlock on (pg_type index).
            schema_locked = False
            if self.dialect == "postgres":
                conn.execute("SELECT pg_advisory_lock(8095001)")
                schema_locked = True
            try:
                conn.executescript(SCHEMA_POSTGRES if self.dialect == "postgres" else SCHEMA)
                for table, definitions in (
                    (
                        "reports",
                        (
                            ("personas", "TEXT NOT NULL DEFAULT '[]'"),
                            ("charged", "INTEGER NOT NULL DEFAULT 1"),
                            ("partial", "INTEGER NOT NULL DEFAULT 0"),
                            ("paid_charge", "INTEGER NOT NULL DEFAULT 0"),
                            ("account_id", "TEXT"),
                        ),
                    ),
                    ("visitors", (("paid_credits", "INTEGER NOT NULL DEFAULT 0"), ("account_id", "TEXT"))),
                    ("billing_orders", (("account_id", "TEXT"),)),
                ):
                    existing = self._columns(conn, table)
                    for name, definition in definitions:
                        if name not in existing:
                            prefix = "IF NOT EXISTS " if self.dialect == "postgres" else ""
                            conn.execute(f"ALTER TABLE {table} ADD COLUMN {prefix}{name} {definition}")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_reports_account ON reports(account_id, created_at)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_billing_orders_account ON billing_orders(account_id, created_at)"
                )
                conn.commit()
            finally:
                if schema_locked:
                    try:
                        conn.execute("SELECT pg_advisory_unlock(8095001)")
                        conn.commit()
                    except Exception:
                        pass

    def _columns(self, conn: _CompatConnection, table: str) -> set[str]:
        if self.dialect == "postgres":
            rows = conn.execute(
                "SELECT column_name AS name FROM information_schema.columns WHERE table_name = ?",
                (table,),
            ).fetchall()
            return {str(row["name"]) for row in rows}
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(row["name"]) for row in rows}

    @contextmanager
    def _connect(self) -> Iterator[_CompatConnection]:
        if self.dialect == "postgres":
            try:
                import psycopg
                from psycopg.rows import dict_row
            except ImportError as exc:
                raise DatabaseConfigError(
                    "DATABASE_DRIVER_MISSING",
                    "Install psycopg to use TRIALLENS_DATABASE_URL.",
                ) from exc
            try:
                conn = psycopg.connect(
                    self.database_url,
                    row_factory=dict_row,
                    autocommit=False,
                    connect_timeout=5,
                )
            except Exception as exc:
                raise DatabaseConfigError("DATABASE_UNAVAILABLE", "Could not connect to the configured database.") from exc
            wrapped = _CompatConnection(conn, "postgres")
            try:
                yield wrapped
            finally:
                wrapped.close()
            return

        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.isolation_level = None
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        wrapped = _CompatConnection(conn, "sqlite")
        try:
            yield wrapped
        finally:
            wrapped.close()

    def ping(self) -> bool:
        with self._connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return True

    # Visitors ---------------------------------------------------------
    def ensure_visitor(self, visitor_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO visitors(id, created_at) VALUES (?, ?)",
                (visitor_id, now_iso()),
            )
            conn.commit()

    def get_visitor(self, visitor_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM visitors WHERE id = ?", (visitor_id,)).fetchone()
            return dict(row) if row else None

    # Accounts ---------------------------------------------------------
    def ensure_account(self, email: str) -> dict[str, Any]:
        normalized = (email or "").strip().lower()
        stamp = now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO accounts(id, email, created_at) VALUES (?, ?, ?)",
                (new_id(), normalized, stamp),
            )
            row = conn.execute("SELECT * FROM accounts WHERE email = ?", (normalized,)).fetchone()
            conn.commit()
            return dict(row)

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return dict(row) if row else None

    def create_login_token(self, *, email: str, token_hash: str, expires_at: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM login_tokens WHERE expires_at < ?", (now_iso(),))
            conn.execute(
                "INSERT INTO login_tokens(token_hash, email, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash, email, now_iso(), expires_at),
            )
            conn.commit()

    def consume_login_token(self, token_hash: str) -> str | None:
        stamp = now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT email, expires_at, used_at FROM login_tokens WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if row is None or row["used_at"] or str(row["expires_at"]) <= stamp:
                conn.rollback()
                return None
            updated = conn.execute(
                "UPDATE login_tokens SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
                (stamp, token_hash),
            )
            if updated.rowcount == 0:
                conn.rollback()
                return None
            conn.commit()
            return str(row["email"])

    def create_account_session(self, *, account_id: str, session_hash: str, expires_at: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM account_sessions WHERE expires_at < ?", (now_iso(),))
            conn.execute(
                "INSERT INTO account_sessions(session_hash, account_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (session_hash, account_id, now_iso(), expires_at),
            )
            conn.commit()

    def account_for_session(self, session_hash: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT a.* FROM account_sessions s JOIN accounts a ON a.id = s.account_id "
                "WHERE s.session_hash = ? AND s.expires_at > ?",
                (session_hash, now_iso()),
            ).fetchone()
            return dict(row) if row else None

    def delete_account_session(self, session_hash: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM account_sessions WHERE session_hash = ?", (session_hash,))
            conn.commit()

    def visitor_claim_state(self, visitor_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            visitor = conn.execute(
                "SELECT paid_credits, account_id FROM visitors WHERE id = ?", (visitor_id,)
            ).fetchone()
            reports = conn.execute(
                "SELECT COUNT(*) AS count FROM reports WHERE visitor_id = ? AND account_id IS NULL",
                (visitor_id,),
            ).fetchone()["count"]
            orders = conn.execute(
                "SELECT COUNT(*) AS count FROM billing_orders WHERE visitor_id = ? AND account_id IS NULL",
                (visitor_id,),
            ).fetchone()["count"]
        return {
            "paid_credits": int(visitor["paid_credits"]) if visitor else 0,
            "reports": int(reports),
            "orders": int(orders),
            "account_id": str(visitor["account_id"]) if visitor and visitor["account_id"] else None,
        }

    def claim_visitor(self, *, account_id: str, visitor_id: str) -> dict[str, Any] | None:
        stamp = now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            account = conn.execute(
                "SELECT id, paid_credits FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
            if account is None:
                conn.rollback()
                return None
            visitor = conn.execute(
                "SELECT paid_credits, account_id FROM visitors WHERE id = ?", (visitor_id,)
            ).fetchone()
            if visitor is None:
                conn.execute(
                    "INSERT INTO visitors(id, created_at) VALUES (?, ?)", (visitor_id, stamp)
                )
                visitor = conn.execute(
                    "SELECT paid_credits, account_id FROM visitors WHERE id = ?", (visitor_id,)
                ).fetchone()
            owner = visitor["account_id"] if visitor else None
            if owner and str(owner) != account_id:
                conn.rollback()
                raise ValueError("VISITOR_CLAIMED")
            credits = int(visitor["paid_credits"]) if visitor else 0
            reports = conn.execute(
                "SELECT COUNT(*) AS count FROM reports WHERE visitor_id = ? AND account_id IS NULL",
                (visitor_id,),
            ).fetchone()["count"]
            orders = conn.execute(
                "SELECT COUNT(*) AS count FROM billing_orders WHERE visitor_id = ? AND account_id IS NULL",
                (visitor_id,),
            ).fetchone()["count"]
            if credits:
                conn.execute(
                    "UPDATE accounts SET paid_credits = paid_credits + ? WHERE id = ?",
                    (credits, account_id),
                )
            conn.execute(
                "UPDATE visitors SET paid_credits = 0, account_id = ? WHERE id = ?",
                (account_id, visitor_id),
            )
            conn.execute(
                "UPDATE reports SET account_id = ? WHERE visitor_id = ? AND account_id IS NULL",
                (account_id, visitor_id),
            )
            conn.execute(
                "UPDATE billing_orders SET account_id = ? WHERE visitor_id = ? AND account_id IS NULL",
                (account_id, visitor_id),
            )
            conn.commit()
            return {
                "credits": credits,
                "reports": int(reports),
                "orders": int(orders),
                "paid_credits": int(account["paid_credits"]) + credits,
            }

    # Quota ------------------------------------------------------------
    def begin_trial(
        self,
        *,
        report_id: str,
        visitor_id: str,
        ip_hash: str,
        target_url: str,
        persona: str,
        language: str,
        custom_goal: str,
        mode: str,
        upload_id: str | None,
        personas: list[str] | None = None,
        free_per_visitor: int,
        free_per_ip_day: int,
        daily_cap: int,
        account_id: str | None = None,
        admin: bool = False,
        bypass_visitor_quota: bool = False,
        bypass_ip_quota: bool = False,
    ) -> tuple[bool, str]:
        today = datetime.now(timezone.utc).date().isoformat()
        stamp = now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            visitor = conn.execute(
                "SELECT free_used, paid_credits FROM visitors WHERE id = ?", (visitor_id,)
            ).fetchone()
            if visitor is None:
                conn.execute(
                    "INSERT INTO visitors(id, created_at) VALUES (?, ?)", (visitor_id, stamp)
                )
                free_used = 0
                paid_credits = 0
            else:
                free_used = int(visitor["free_used"])
                paid_credits = int(visitor["paid_credits"])

            account = None
            if account_id:
                account = conn.execute(
                    "SELECT id, paid_credits FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
                if account is None:
                    account_id = None

            consume_paid = False
            consume_account = False
            if not admin and not bypass_visitor_quota and free_used >= free_per_visitor:
                if paid_credits > 0:
                    consume_paid = True
                elif account is not None and int(account["paid_credits"]) > 0:
                    consume_account = True
                else:
                    conn.rollback()
                    return False, "FREE_TRIAL_USED"

            if not admin and not bypass_visitor_quota and not consume_paid:
                ip_row = conn.execute(
                    "SELECT count FROM ip_usage WHERE ip_hash = ? AND day = ?", (ip_hash, today)
                ).fetchone()
                if (
                    not bypass_ip_quota
                    and ip_row is not None
                    and int(ip_row["count"]) >= free_per_ip_day
                ):
                    conn.rollback()
                    return False, "DAILY_IP_LIMIT"

            used_today = conn.execute(
                "SELECT COUNT(*) AS count FROM reports WHERE substr(created_at, 1, 10) = ? AND status != 'failed'",
                (today,),
            ).fetchone()["count"]
            if not admin and int(used_today) >= daily_cap:
                conn.rollback()
                return False, "DAILY_CAP_REACHED"

            import json

            conn.execute(
                "INSERT INTO reports(id, visitor_id, account_id, target_url, persona, personas, language, custom_goal, mode, upload_id, ip_hash, charged, paid_charge, status, stage, stage_label, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, 'Queued', ?, ?)",
                (
                    report_id,
                    visitor_id,
                    account_id,
                    target_url,
                    persona,
                    json.dumps(personas or [persona]),
                    language,
                    custom_goal,
                    mode,
                    upload_id,
                    ip_hash,
                    0 if (admin or bypass_visitor_quota or consume_paid or consume_account) else 1,
                    1 if (consume_paid or consume_account) else 0,
                    stamp,
                    stamp,
                ),
            )
            if consume_paid or consume_account:
                if consume_account:
                    deducted = conn.execute(
                        "UPDATE accounts SET paid_credits = paid_credits - 1 WHERE id = ? AND paid_credits > 0",
                        (account_id,),
                    )
                else:
                    deducted = conn.execute(
                        "UPDATE visitors SET paid_credits = paid_credits - 1 WHERE id = ? AND paid_credits > 0",
                        (visitor_id,),
                    )
                if deducted.rowcount == 0:
                    conn.rollback()
                    return False, "FREE_TRIAL_USED"
                conn.execute(
                    "INSERT INTO quota_events(visitor_id, report_id, delta, reason, created_at) VALUES (?, ?, -1, 'paid_credit_used', ?)",
                    (visitor_id, report_id, stamp),
                )
            elif not admin and not bypass_visitor_quota:
                conn.execute(
                    "UPDATE visitors SET free_used = free_used + 1 WHERE id = ?", (visitor_id,)
                )
                conn.execute(
                    "INSERT INTO ip_usage(ip_hash, day, count) VALUES (?, ?, 1) "
                    "ON CONFLICT(ip_hash, day) DO UPDATE SET count = ip_usage.count + 1",
                    (ip_hash, today),
                )
                conn.execute(
                    "INSERT INTO quota_events(visitor_id, report_id, delta, reason, created_at) VALUES (?, ?, -1, 'trial_started', ?)",
                    (visitor_id, report_id, stamp),
                )
            conn.commit()
            return True, "OK"

    def refund_trial(self, report_id: str, reason: str) -> bool:
        stamp = now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            report = conn.execute(
                "SELECT visitor_id, account_id, refunded, charged, paid_charge, created_at, ip_hash FROM reports WHERE id = ?",
                (report_id,),
            ).fetchone()
            if report is None or int(report["refunded"]) == 1:
                conn.rollback()
                return False
            day = str(report["created_at"])[:10]
            visitor_id = str(report["visitor_id"])
            ip_hash = str(report["ip_hash"] or "")
            charged = int(report["charged"] or 0)
            paid_charge = int(report["paid_charge"] or 0)
            conn.execute("UPDATE reports SET refunded = 1 WHERE id = ?", (report_id,))
            if paid_charge:
                account_id = str(report["account_id"]) if report["account_id"] else ""
                if account_id:
                    conn.execute(
                        "UPDATE accounts SET paid_credits = paid_credits + 1 WHERE id = ?",
                        (account_id,),
                    )
                else:
                    conn.execute(
                        "UPDATE visitors SET paid_credits = paid_credits + 1 WHERE id = ?",
                        (visitor_id,),
                    )
                delta = 1
                event_reason = "paid_credit_refund"
            else:
                if charged:
                    conn.execute(
                        "UPDATE visitors SET free_used = MAX(free_used - 1, 0) WHERE id = ?", (visitor_id,)
                    )
                    if ip_hash:
                        conn.execute(
                            "UPDATE ip_usage SET count = MAX(count - 1, 0) WHERE day = ? AND ip_hash = ?",
                            (day, ip_hash),
                        )
                delta = 1 if charged else 0
                event_reason = reason
            conn.execute(
                "INSERT INTO quota_events(visitor_id, report_id, delta, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                (visitor_id, report_id, delta, event_reason, stamp),
            )
            conn.commit()
            return True

    # Billing ----------------------------------------------------------
    def create_billing_order(
        self,
        *,
        order_id: str,
        visitor_id: str,
        plan_id: str,
        credits_total: int,
        currency: str,
        amount_minor: int,
        provider: str,
        account_id: str | None = None,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO billing_orders(order_id, app_id, visitor_id, account_id, plan_id, credits_total, currency, amount_minor, provider, status, created_at) "
                "VALUES (?, 'triallens', ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                (
                    order_id,
                    visitor_id,
                    account_id,
                    plan_id,
                    credits_total,
                    currency.upper(),
                    amount_minor,
                    provider,
                    now_iso(),
                ),
            )
            conn.commit()

    def set_billing_provider_ref(self, order_id: str, provider_ref: str) -> None:
        with self._lock, self._connect() as conn:
            try:
                conn.execute(
                    "UPDATE billing_orders SET provider_ref = ? WHERE order_id = ?",
                    (provider_ref, order_id),
                )
                conn.commit()
            except Exception as exc:
                conn.rollback()
                raise ValueError("BILLING_REF_IN_USE") from exc

    def get_billing_order(self, order_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM billing_orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_billing_order_by_ref(self, provider_ref: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM billing_orders WHERE provider_ref = ?", (provider_ref,)
            ).fetchone()
            return dict(row) if row else None

    def mark_billing_order_paid(
        self, *, order_id: str | None = None, provider_ref: str | None = None
    ) -> tuple[bool, dict[str, Any] | None]:
        stamp = now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if order_id:
                row = conn.execute(
                    "SELECT * FROM billing_orders WHERE order_id = ?", (order_id,)
                ).fetchone()
            elif provider_ref:
                row = conn.execute(
                    "SELECT * FROM billing_orders WHERE provider_ref = ?", (provider_ref,)
                ).fetchone()
            else:
                conn.rollback()
                return False, None
            if row is None:
                conn.rollback()
                return False, None
            order = dict(row)
            if order["status"] == "paid":
                conn.commit()
                return False, order
            if order["status"] != "pending":
                conn.rollback()
                return False, order
            if provider_ref and order["provider_ref"] and order["provider_ref"] != provider_ref:
                conn.rollback()
                return False, order

            visitor_id = str(order["visitor_id"])
            account_id = str(order["account_id"]) if order.get("account_id") else ""
            credits = int(order["credits_total"])
            conn.execute(
                "UPDATE billing_orders SET status = 'paid', paid_at = ?, provider_ref = COALESCE(provider_ref, ?) WHERE order_id = ?",
                (stamp, provider_ref, order["order_id"]),
            )
            if account_id:
                conn.execute(
                    "UPDATE accounts SET paid_credits = paid_credits + ? WHERE id = ?",
                    (credits, account_id),
                )
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO visitors(id, created_at) VALUES (?, ?)",
                    (visitor_id, stamp),
                )
                conn.execute(
                    "UPDATE visitors SET paid_credits = paid_credits + ? WHERE id = ?",
                    (credits, visitor_id),
                )
            conn.execute(
                "INSERT INTO quota_events(visitor_id, report_id, delta, reason, created_at) VALUES (?, ?, ?, 'billing_credit_grant', ?)",
                (visitor_id, order["order_id"], credits, stamp),
            )
            conn.commit()
            order["status"] = "paid"
            order["paid_at"] = stamp
            if provider_ref and not order.get("provider_ref"):
                order["provider_ref"] = provider_ref
            return True, order

    def grant_billing_renewal(
        self, *, order_id: str, provider_ref: str
    ) -> tuple[bool, dict[str, Any] | None]:
        """Grant one subscription renewal's credits, once per provider invoice."""
        stamp = now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM billing_orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            if row is None:
                conn.rollback()
                return False, None
            order = dict(row)
            if order["status"] != "paid":
                conn.rollback()
                return False, order
            seen = conn.execute(
                "SELECT 1 FROM quota_events WHERE reason = 'billing_renewal_grant' AND report_id = ?",
                (provider_ref,),
            ).fetchone()
            if seen is not None:
                conn.commit()
                return False, order
            visitor_id = str(order["visitor_id"])
            account_id = str(order["account_id"]) if order.get("account_id") else ""
            credits = int(order["credits_total"])
            if account_id:
                conn.execute(
                    "UPDATE accounts SET paid_credits = paid_credits + ? WHERE id = ?",
                    (credits, account_id),
                )
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO visitors(id, created_at) VALUES (?, ?)",
                    (visitor_id, stamp),
                )
                conn.execute(
                    "UPDATE visitors SET paid_credits = paid_credits + ? WHERE id = ?",
                    (credits, visitor_id),
                )
            conn.execute(
                "INSERT INTO quota_events(visitor_id, report_id, delta, reason, created_at) VALUES (?, ?, ?, 'billing_renewal_grant', ?)",
                (visitor_id, provider_ref, credits, stamp),
            )
            conn.commit()
            return True, order

    def billing_summary(self, visitor_id: str, account_id: str | None = None) -> dict[str, int]:
        with self._connect() as conn:
            visitor = conn.execute(
                "SELECT free_used, paid_credits FROM visitors WHERE id = ?", (visitor_id,)
            ).fetchone()
            paid_credits = int(visitor["paid_credits"]) if visitor else 0
            free_used = int(visitor["free_used"]) if visitor else 0
            if account_id:
                account = conn.execute(
                    "SELECT paid_credits FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
                paid_credits = int(account["paid_credits"]) if account else 0
        return {"free_used": free_used, "paid_credits": paid_credits}

    def list_billing_orders(
        self, visitor_id: str, account_id: str | None = None, limit: int = 10
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if account_id:
                rows = conn.execute(
                    "SELECT * FROM billing_orders WHERE account_id = ? "
                    "OR (visitor_id = ? AND account_id IS NULL) ORDER BY created_at DESC LIMIT ?",
                    (account_id, visitor_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM billing_orders WHERE visitor_id = ? AND account_id IS NULL "
                    "ORDER BY created_at DESC LIMIT ?",
                    (visitor_id, limit),
                ).fetchall()
            return [dict(row) for row in rows]

    # Reports ----------------------------------------------------------
    def get_report(self, report_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
            return dict(row) if row else None

    def list_reports(
        self, visitor_id: str, account_id: str | None = None, limit: int = 30
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if account_id:
                rows = conn.execute(
                    "SELECT * FROM reports WHERE account_id = ? "
                    "OR (visitor_id = ? AND account_id IS NULL) ORDER BY created_at DESC LIMIT ?",
                    (account_id, visitor_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM reports WHERE visitor_id = ? AND account_id IS NULL "
                    "ORDER BY created_at DESC LIMIT ?",
                    (visitor_id, limit),
                ).fetchall()
            return [dict(row) for row in rows]

    def list_active_reports(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reports WHERE status IN ('queued', 'running') ORDER BY created_at ASC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def claim_next_report(self) -> dict[str, Any] | None:
        """Atomically move the oldest queued report to running and return it."""
        with self._lock, self._connect() as conn:
            if self.dialect == "postgres":
                row = conn.execute(
                    "UPDATE reports SET status = 'running', updated_at = ? WHERE id = ("
                    "SELECT id FROM reports WHERE status = 'queued' "
                    "ORDER BY created_at ASC LIMIT 1 FOR UPDATE SKIP LOCKED"
                    ") RETURNING *",
                    (now_iso(),),
                ).fetchone()
                conn.commit()
                return dict(row) if row else None
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM reports WHERE status = 'queued' ORDER BY created_at ASC LIMIT 1"
                ).fetchone()
                if row is None:
                    conn.commit()
                    return None
                conn.execute(
                    "UPDATE reports SET status = 'running', updated_at = ? WHERE id = ? AND status = 'queued'",
                    (now_iso(), row["id"]),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            return dict(row)

    def list_all_reports(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reports ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(row) for row in rows]

    def update_report(self, report_id: str, **fields: Any) -> None:
        allowed = {
            "status",
            "stage",
            "stage_label",
            "score",
            "error_code",
            "error_detail",
            "share_enabled",
            "personas",
            "partial",
            "completed_at",
        }
        values = {key: value for key, value in fields.items() if key in allowed}
        if not values:
            return
        values["updated_at"] = now_iso()
        assignments = ", ".join(f"{key} = ?" for key in values)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE reports SET {assignments} WHERE id = ?",
                (*values.values(), report_id),
            )
            conn.commit()

    def fail_report(self, report_id: str, code: str, detail: str) -> None:
        self.update_report(
            report_id,
            status="failed",
            error_code=code,
            error_detail=detail[:500],
        )

    def delete_report(self, report_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            conn.commit()
            return dict(row)

    def purge_reports_before(self, cutoff_iso: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, upload_id FROM reports WHERE created_at < ?", (cutoff_iso,)
            ).fetchall()
            claimed: list[dict[str, Any]] = []
            for row in rows:
                deleted = conn.execute(
                    "DELETE FROM reports WHERE id = ? AND created_at < ?",
                    (row["id"], cutoff_iso),
                )
                if deleted.rowcount > 0:
                    claimed.append(dict(row))
            conn.commit()
            return claimed

    def add_upload(self, upload_id: str, visitor_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO uploads(upload_id, visitor_id, created_at) VALUES (?, ?, ?)",
                (upload_id, visitor_id, now_iso()),
            )
            conn.commit()

    def upload_owner(self, upload_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT visitor_id FROM uploads WHERE upload_id = ?", (upload_id,)
            ).fetchone()
            return str(row["visitor_id"]) if row else None

    def purge_orphan_uploads(self, cutoff_iso: str) -> list[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT upload_id FROM uploads WHERE created_at < ? "
                "AND NOT EXISTS (SELECT 1 FROM reports WHERE reports.upload_id = uploads.upload_id)",
                (cutoff_iso,),
            ).fetchall()
            claimed: list[str] = []
            for row in rows:
                deleted = conn.execute(
                    "DELETE FROM uploads WHERE upload_id = ? AND created_at < ? "
                    "AND NOT EXISTS (SELECT 1 FROM reports WHERE reports.upload_id = uploads.upload_id)",
                    (row["upload_id"], cutoff_iso),
                )
                if deleted.rowcount > 0:
                    claimed.append(str(row["upload_id"]))
            conn.commit()
            return claimed

    def delete_reports_for(
        self, visitor_id: str, account_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if account_id:
                rows = conn.execute(
                    "SELECT * FROM reports WHERE account_id = ? "
                    "OR (visitor_id = ? AND account_id IS NULL)",
                    (account_id, visitor_id),
                ).fetchall()
                conn.execute(
                    "DELETE FROM reports WHERE account_id = ? "
                    "OR (visitor_id = ? AND account_id IS NULL)",
                    (account_id, visitor_id),
                )
            else:
                rows = conn.execute(
                    "SELECT * FROM reports WHERE visitor_id = ? AND account_id IS NULL",
                    (visitor_id,),
                ).fetchall()
                conn.execute(
                    "DELETE FROM reports WHERE visitor_id = ? AND account_id IS NULL",
                    (visitor_id,),
                )
            conn.commit()
            return [dict(row) for row in rows]

    # Waitlist and analytics ------------------------------------------
    def add_waitlist(self, email: str, language: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO waitlist(email, language, created_at) VALUES (?, ?, ?)",
                (email, language, now_iso()),
            )
            conn.commit()

    def add_event(self, name: str, path: str, lang: str, product: str, method: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO analytics_events(name, path, lang, product, method, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (name, path[:200], lang[:8], product[:80], method[:24], now_iso()),
            )
            conn.commit()

    def add_message(
        self,
        *,
        report_id: str,
        visitor_id: str,
        persona_id: str,
        question: str,
        answer: str,
        evidence: list[dict[str, Any]],
        prompt_tokens: int,
        completion_tokens: int,
    ) -> int:
        import json

        with self._lock, self._connect() as conn:
            row = conn.execute(
                "INSERT INTO report_messages(report_id, visitor_id, persona_id, question, answer, evidence, prompt_tokens, completion_tokens, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                (
                    report_id,
                    visitor_id,
                    persona_id,
                    question,
                    answer,
                    json.dumps(evidence, ensure_ascii=False),
                    int(prompt_tokens),
                    int(completion_tokens),
                    now_iso(),
                ),
            ).fetchone()
            conn.commit()
            return int(row["id"])

    def list_messages(self, report_id: str, persona_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        import json

        with self._connect() as conn:
            if persona_id:
                rows = conn.execute(
                    "SELECT * FROM report_messages WHERE report_id = ? AND persona_id = ? ORDER BY id ASC LIMIT ?",
                    (report_id, persona_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM report_messages WHERE report_id = ? ORDER BY id ASC LIMIT ?",
                    (report_id, limit),
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["evidence"] = json.loads(item.get("evidence") or "[]")
            except (TypeError, ValueError):
                item["evidence"] = []
            result.append(item)
        return result

    def count_messages(self, report_id: str, persona_id: str | None = None) -> int:
        with self._connect() as conn:
            if persona_id:
                row = conn.execute(
                    "SELECT COUNT(*) AS count FROM report_messages WHERE report_id = ? AND persona_id = ?",
                    (report_id, persona_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS count FROM report_messages WHERE report_id = ?", (report_id,)
                ).fetchone()
            return int(row["count"])

    def stats(self) -> dict[str, int]:
        today = datetime.now(timezone.utc).date().isoformat()
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) AS count FROM reports").fetchone()["count"]
            completed = conn.execute(
                "SELECT COUNT(*) AS count FROM reports WHERE status = 'completed'"
            ).fetchone()["count"]
            today_count = conn.execute(
                "SELECT COUNT(*) AS count FROM reports WHERE substr(created_at, 1, 10) = ?", (today,)
            ).fetchone()["count"]
            visitors = conn.execute("SELECT COUNT(*) AS count FROM visitors").fetchone()["count"]
        return {
            "reports_total": int(total),
            "reports_completed": int(completed),
            "reports_today": int(today_count),
            "visitors": int(visitors),
        }


def new_id() -> str:
    return uuid.uuid4().hex
