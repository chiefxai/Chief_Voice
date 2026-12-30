"""Durable call lifecycle and provider usage for the inbound pilot."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from uuid import uuid4


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True, slots=True)
class CallRecord:
    session_id: str
    provider: str
    provider_call_id: str
    answered_observed_at: str | None
    stream_id: str | None
    media_connected_at: str | None
    media_closed_at: str | None
    media_close_reason: str | None
    hangup_observed_at: str | None
    duration_seconds: int | None
    bill_duration_seconds: int | None
    admission_rejected_reason: str | None = None
    customer_id: str = "default"
    number_id: str | None = "default"
    channel: str = "telephony"
    outbound_job_id: str | None = None
    outcome: str | None = None
    websocket_profile_id: str | None = None
    created_by_user_id: str | None = None
    provider_cost: float | None = None
    provider_cost_currency: str | None = None
    provider_cost_status: str = "not_requested"

    @property
    def state(self) -> str:
        if self.hangup_observed_at is not None:
            return "ended"
        if self.admission_rejected_reason is not None:
            return "rejected"
        if self.media_closed_at is not None:
            return "media_closed"
        if self.media_connected_at is not None:
            return "active"
        return "answered"


@dataclass(frozen=True, slots=True)
class RecordingRecord:
    session_id: str
    mode: str
    status: str
    duration_ms: int | None = None
    provider_id: str | None = None
    provider_url: str | None = None
    failure_reason: str | None = None
    storage_key: str | None = None


class CallStore:
    """Use one short SQLite transaction per operation.

    Call these synchronous methods through asyncio.to_thread in an async app.
    Observed callback times are platform timestamps. Durations are the carrier's
    reported values and stay unknown until the corresponding values arrive.
    """

    def __init__(self, path: str | Path) -> None:
        if str(path) in {"", ":memory:"}:
            raise ValueError("CallStore requires a file path")
        self.path = database_location(path)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(db_connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def initialize(self) -> None:
        ensure_database_parent(self.path)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS calls (
                    session_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    provider_call_id TEXT NOT NULL,
                    answered_observed_at TEXT,
                    stream_id TEXT,
                    media_connected_at TEXT,
                    media_closed_at TEXT,
                    media_close_reason TEXT,
                    hangup_observed_at TEXT,
                    duration_seconds INTEGER CHECK (duration_seconds >= 0),
                    bill_duration_seconds INTEGER CHECK (bill_duration_seconds >= 0),
                    admission_rejected_reason TEXT,
                    customer_id TEXT NOT NULL DEFAULT 'default',
                    number_id TEXT DEFAULT 'default',
                    channel TEXT NOT NULL DEFAULT 'telephony',
                    outbound_job_id TEXT,
                    outcome TEXT,
                    websocket_profile_id TEXT,
                    provider_cost REAL CHECK (provider_cost >= 0),
                    provider_cost_currency TEXT,
                    provider_cost_status TEXT NOT NULL DEFAULT 'not_requested',
                    UNIQUE (provider, provider_call_id),
                    UNIQUE (provider, stream_id)
                )
                """
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(calls)")}
            if "admission_rejected_reason" not in columns:
                db.execute("ALTER TABLE calls ADD COLUMN admission_rejected_reason TEXT")
            for column, definition in (
                ("customer_id", "TEXT NOT NULL DEFAULT 'default'"),
                ("number_id", "TEXT DEFAULT 'default'"),
                ("channel", "TEXT NOT NULL DEFAULT 'telephony'"),
                ("outbound_job_id", "TEXT"),
                ("outcome", "TEXT"),
                ("websocket_profile_id", "TEXT"),
                ("created_by_user_id", "TEXT"),
                ("provider_cost", "REAL"),
                ("provider_cost_currency", "TEXT"),
                ("provider_cost_status", "TEXT NOT NULL DEFAULT 'not_requested'"),
            ):
                if column not in columns:
                    db.execute(f"ALTER TABLE calls ADD COLUMN {column} {definition}")
            db.execute("CREATE INDEX IF NOT EXISTS calls_created_by_user_idx ON calls(created_by_user_id)")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS recordings (
                    session_id TEXT PRIMARY KEY REFERENCES calls(session_id),
                    mode TEXT NOT NULL CHECK (mode IN ('off', 'provider', 'platform')),
                    status TEXT NOT NULL CHECK (status IN ('off', 'pending', 'recording', 'ready', 'failed')),
                    duration_ms INTEGER CHECK (duration_ms >= 0),
                    provider_id TEXT,
                    provider_url TEXT,
                    failure_reason TEXT,
                    storage_key TEXT
                )
                """
            )

            db.execute(
                """
                CREATE TABLE IF NOT EXISTS customer_recording_settings (
                    customer_id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL CHECK (mode IN ('off', 'provider', 'platform')),
                    recording_notice_enabled INTEGER NOT NULL DEFAULT 1,
                    default_test_mode TEXT NOT NULL DEFAULT 'web',
                    show_external_telephony_cost INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )
            customer_recording_columns = {row["name"] for row in db.execute("PRAGMA table_info(customer_recording_settings)")}
            if "recording_notice_enabled" not in customer_recording_columns:
                db.execute("ALTER TABLE customer_recording_settings ADD COLUMN recording_notice_enabled INTEGER NOT NULL DEFAULT 1")
            if "default_test_mode" not in customer_recording_columns:
                db.execute("ALTER TABLE customer_recording_settings ADD COLUMN default_test_mode TEXT NOT NULL DEFAULT 'web'")
            if "show_external_telephony_cost" not in customer_recording_columns:
                db.execute("ALTER TABLE customer_recording_settings ADD COLUMN show_external_telephony_cost INTEGER NOT NULL DEFAULT 0")
            recording_columns = {row["name"] for row in db.execute("PRAGMA table_info(recordings)")}
            if "storage_key" not in recording_columns:
                db.execute("ALTER TABLE recordings ADD COLUMN storage_key TEXT")
            db.execute(
                """
                UPDATE recordings SET status = 'failed', failure_reason = 'worker_restarted'
                WHERE mode = 'platform' AND status = 'recording'
                """
            )

    def update_provider_cost(self, provider: str, provider_call_id: str, *, cost: float | None,
                             currency: str | None, status: str) -> bool:
        if status not in {"pending", "available", "unavailable", "failed"}:
            raise ValueError("Invalid provider cost status")
        with self._connection() as db:
            return db.execute("""UPDATE calls SET provider_cost=?, provider_cost_currency=?,
                provider_cost_status=? WHERE provider=? AND provider_call_id=?""",
                (cost, currency, status, provider, provider_call_id)).rowcount == 1

    def configure_recording(self, session_id: str, mode: str) -> RecordingRecord:
        with self._connection() as db:
            db.execute(
                "INSERT INTO recordings (session_id, mode, status) VALUES (?, ?, ?) ON CONFLICT (session_id) DO NOTHING",
                (session_id, mode, "off" if mode == "off" else "pending"),
            )
            row = db.execute("SELECT * FROM recordings WHERE session_id = ?", (session_id,)).fetchone()
            return RecordingRecord(**dict(row))

    def set_customer_recording_mode(self, customer_id: str, mode: str) -> str:
        if not customer_id or mode not in {"off", "provider", "platform"}:
            raise ValueError("Recording mode must be off, provider, or platform")
        with self._connection() as db:
            db.execute(
                """
                INSERT INTO customer_recording_settings (customer_id, mode, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT (customer_id) DO UPDATE SET mode = excluded.mode, updated_at = excluded.updated_at
                """,
                (customer_id, mode, _utc_now()),
            )
            return mode

    def get_customer_recording_mode(self, customer_id: str) -> str | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT mode FROM customer_recording_settings WHERE customer_id = ?", (customer_id,),
            ).fetchone()
            return row["mode"] if row else None

    def get_customer_recording_notice_enabled(self, customer_id: str) -> bool:
        with self._connection() as db:
            row = db.execute(
                "SELECT recording_notice_enabled FROM customer_recording_settings WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()
            return bool(row["recording_notice_enabled"]) if row else True

    def set_customer_recording_notice_enabled(self, customer_id: str, enabled: bool, mode: str = "off") -> bool:
        if mode not in {"off", "provider", "platform"}:
            raise ValueError("Recording mode must be off, provider, or platform")
        with self._connection() as db:
            db.execute(
                """INSERT INTO customer_recording_settings (customer_id, mode, recording_notice_enabled, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT (customer_id) DO UPDATE SET
                     recording_notice_enabled = excluded.recording_notice_enabled,
                     updated_at = excluded.updated_at""",
                (customer_id, mode, int(enabled), _utc_now()),
            )
        return bool(enabled)

    def get_customer_default_test_mode(self, customer_id: str) -> str:
        with self._connection() as db:
            row = db.execute(
                "SELECT default_test_mode FROM customer_recording_settings WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()
            return str(row["default_test_mode"]) if row else "web"

    def get_show_external_telephony_cost(self, customer_id: str) -> bool:
        with self._connection() as db:
            row = db.execute("SELECT show_external_telephony_cost FROM customer_recording_settings WHERE customer_id=?",
                             (customer_id,)).fetchone()
            return bool(row[0]) if row else False

    def set_show_external_telephony_cost(self, customer_id: str, enabled: bool, mode: str = "off") -> bool:
        with self._connection() as db:
            db.execute("""INSERT INTO customer_recording_settings
                (customer_id, mode, show_external_telephony_cost, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(customer_id) DO UPDATE SET show_external_telephony_cost=excluded.show_external_telephony_cost,
                updated_at=excluded.updated_at""", (customer_id, mode, int(enabled), _utc_now()))
        return bool(enabled)

    def set_customer_default_test_mode(self, customer_id: str, test_mode: str, recording_mode: str) -> str:
        if not customer_id or test_mode not in {"web", "phone"}:
            raise ValueError("Default test mode must be web or phone")
        if recording_mode not in {"off", "provider", "platform"}:
            raise ValueError("Recording mode must be off, provider, or platform")
        with self._connection() as db:
            db.execute(
                """INSERT INTO customer_recording_settings
                     (customer_id, mode, default_test_mode, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT (customer_id) DO UPDATE SET
                     default_test_mode = excluded.default_test_mode,
                     updated_at = excluded.updated_at""",
                (customer_id, recording_mode, test_mode, _utc_now()),
            )
        return test_mode

    def get_recording(self, session_id: str) -> RecordingRecord:
        with self._connection() as db:
            row = db.execute("SELECT * FROM recordings WHERE session_id = ?", (session_id,)).fetchone()
            return RecordingRecord(**dict(row)) if row else RecordingRecord(session_id, "off", "off")

    def platform_recording_status(
        self, session_id: str, status: str, duration_ms: int | None = None,
        reason: str | None = None, storage_key: str | None = None,
    ) -> None:
        with self._connection() as db:
            db.execute(
                """
                UPDATE recordings SET status = ?, duration_ms = ?, failure_reason = ?,
                    storage_key = COALESCE(?, storage_key)
                WHERE session_id = ? AND mode = 'platform' AND status IN ('pending', 'recording')
                """,
                (status, duration_ms, reason, storage_key, session_id),
            )

    def complete_provider_recording(
        self, provider: str, provider_call_id: str, recording_id: str,
        url: str, duration_ms: int | None,
    ) -> str | None:
        with self._connection() as db:
            row = db.execute(
                """
                UPDATE recordings SET status = 'ready', provider_id = ?, provider_url = ?,
                    duration_ms = COALESCE(duration_ms, ?)
                WHERE session_id = (
                    SELECT session_id FROM calls WHERE provider = ? AND provider_call_id = ?
                ) AND mode = 'provider' AND (provider_id IS NULL OR provider_id = ?)
                RETURNING session_id
                """,
                (recording_id, url, duration_ms, provider, provider_call_id, recording_id),
            ).fetchone()
            return row["session_id"] if row else None

    def reject_admission(self, session_id: str, reason: str) -> None:
        with self._connection() as db:
            db.execute(
                """
                UPDATE calls SET admission_rejected_reason = ?
                WHERE session_id = ? AND stream_id IS NULL AND admission_rejected_reason IS NULL
                """,
                (reason, session_id),
            )

    def get(self, session_id: str) -> CallRecord | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM calls WHERE session_id = ?", (session_id,)
            ).fetchone()
            return CallRecord(**dict(row)) if row else None

    def get_provider_call(self, provider: str, provider_call_id: str) -> CallRecord | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM calls WHERE provider = ? AND provider_call_id = ?", (provider, provider_call_id),
            ).fetchone()
            return CallRecord(**dict(row)) if row else None

    def list_customer_calls(self, customer_id: str, limit: int = 50, offset: int = 0,
                            direction: str | None = None) -> list[CallRecord]:
        direction_filter = {
            "inbound": " AND channel = 'telephony' AND outbound_job_id IS NULL",
            "outbound": " AND channel = 'telephony' AND outbound_job_id IS NOT NULL",
            "direct": " AND channel IN ('web', 'mobile')",
        }.get(direction, "")
        with self._connection() as db:
            rows = db.execute(
                "SELECT * FROM calls WHERE customer_id = ?" + direction_filter + " "
                "ORDER BY COALESCE(hangup_observed_at, answered_observed_at) DESC, session_id DESC LIMIT ? OFFSET ?",
                (customer_id, limit, offset),
            )
            return [CallRecord(**dict(row)) for row in rows]

    def count_customer_calls(self, customer_id: str, direction: str | None = None) -> int:
        direction_filter = {
            "inbound": " AND channel = 'telephony' AND outbound_job_id IS NULL",
            "outbound": " AND channel = 'telephony' AND outbound_job_id IS NOT NULL",
            "direct": " AND channel IN ('web', 'mobile')",
        }.get(direction, "")
        with self._connection() as db:
            row = db.execute("SELECT COUNT(*) FROM calls WHERE customer_id = ?" + direction_filter, (customer_id,)).fetchone()
            return int(row[0])

    def list_customer_calls_page(self, customer_id: str, limit: int = 50, offset: int = 0,
                                 direction: str | None = None, date_from: str | None = None,
                                 date_to: str | None = None) -> tuple[list[CallRecord], int]:
        direction_filter = {
            "inbound": " AND channel = 'telephony' AND outbound_job_id IS NULL",
            "outbound": " AND channel = 'telephony' AND outbound_job_id IS NOT NULL",
            "direct": " AND channel IN ('web', 'mobile')",
        }.get(direction, "")
        date_expression = "substr(COALESCE(hangup_observed_at, answered_observed_at), 1, 10)"
        date_filter = ""
        params: list[object] = [customer_id]
        if date_from is not None or date_to is not None:
            date_filter += f" AND {date_expression} IS NOT NULL"
            if date_from is not None:
                date_filter += f" AND {date_expression} >= ?"
                params.append(date_from)
            if date_to is not None:
                date_filter += f" AND {date_expression} <= ?"
                params.append(date_to)
        where = " WHERE customer_id = ?" + direction_filter + date_filter
        with self._connection() as db:
            total = int(db.execute("SELECT COUNT(*) FROM calls" + where, params).fetchone()[0])
            rows = db.execute(
                "SELECT * FROM calls" + where + " "
                "ORDER BY COALESCE(hangup_observed_at, answered_observed_at) DESC, session_id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            return [CallRecord(**dict(row)) for row in rows], total

    def platform_analytics(self, limit: int = 50, offset: int = 0,
                           date_from: str | None = None, date_to: str | None = None) -> dict:
        """Return platform-wide, non-identifying usage totals for super-admins."""
        today = datetime.now(timezone.utc).date()
        first_day = date.fromisoformat(date_from) if date_from else today - timedelta(days=6)
        last_day = date.fromisoformat(date_to) if date_to else today
        start = first_day.isoformat()
        end = last_day.isoformat()
        date_expression = "substr(COALESCE(hangup_observed_at, answered_observed_at), 1, 10)"
        date_filter = ""
        date_params: list[str] = []
        if date_from is not None or date_to is not None:
            date_filter = f" WHERE {date_expression} IS NOT NULL"
            if date_from is not None:
                date_filter += f" AND {date_expression} >= ?"
                date_params.append(date_from)
            if date_to is not None:
                date_filter += f" AND {date_expression} <= ?"
                date_params.append(date_to)
        with self._connection() as db:
            summary = db.execute("""SELECT COUNT(*) AS total_calls,
                    COUNT(DISTINCT customer_id) AS workspaces_with_calls,
                    SUM(CASE WHEN answered_observed_at IS NOT NULL AND hangup_observed_at IS NULL THEN 1 ELSE 0 END) AS active_calls,
                    SUM(COALESCE(duration_seconds, 0)) AS call_seconds,
                    SUM(COALESCE(bill_duration_seconds, 0)) AS billable_seconds
                FROM calls""" + date_filter, date_params).fetchone()
            workspaces = db.execute("SELECT COUNT(DISTINCT workspace_id) AS total FROM workspace_memberships").fetchone()
            users = db.execute("SELECT COUNT(*) AS total FROM auth_users").fetchone()
            user_usage_rows = db.execute("""SELECT u.id AS user_id, u.display_name, u.email,
                    COALESCE(m.workspace_count, 0) AS workspace_count,
                    COALESCE(c.call_sessions, 0) AS call_sessions,
                    COALESCE(c.call_seconds, 0) AS call_seconds,
                    COALESCE(c.billable_seconds, 0) AS billable_seconds,
                    c.last_activity_at
                FROM auth_users u
                LEFT JOIN (
                    SELECT user_id, COUNT(DISTINCT workspace_id) AS workspace_count
                    FROM workspace_memberships GROUP BY user_id
                ) m ON m.user_id = u.id
                LEFT JOIN (
                    SELECT created_by_user_id AS user_id, COUNT(*) AS call_sessions,
                        SUM(COALESCE(duration_seconds, 0)) AS call_seconds,
                        SUM(COALESCE(bill_duration_seconds, 0)) AS billable_seconds,
                        MAX(COALESCE(hangup_observed_at, answered_observed_at)) AS last_activity_at
                    FROM calls WHERE created_by_user_id IS NOT NULL""" +
                    (date_filter.replace(" WHERE ", " AND ", 1) if date_filter else "") +
                    " GROUP BY created_by_user_id\n"
                    ") c ON c.user_id = u.id\n"
                    "ORDER BY call_sessions DESC, u.display_name, u.email LIMIT ? OFFSET ?",
                (*date_params, limit, offset)).fetchall()
            daily_rows = db.execute("""SELECT substr(COALESCE(hangup_observed_at, answered_observed_at), 1, 10) AS day,
                    COUNT(*) AS total
                FROM calls
                WHERE COALESCE(hangup_observed_at, answered_observed_at) IS NOT NULL
                    AND substr(COALESCE(hangup_observed_at, answered_observed_at), 1, 10) >= ?
                    AND substr(COALESCE(hangup_observed_at, answered_observed_at), 1, 10) <= ?
                GROUP BY substr(COALESCE(hangup_observed_at, answered_observed_at), 1, 10)""", (start, end)).fetchall()
            channel_rows = db.execute("""SELECT CASE
                    WHEN channel IN ('web', 'mobile') THEN 'Direct'
                    WHEN outbound_job_id IS NOT NULL THEN 'Outbound'
                    ELSE 'Inbound' END AS label, COUNT(*) AS calls
                FROM calls""" + date_filter + " GROUP BY label ORDER BY label", date_params).fetchall()
        daily = {row["day"]: int(row["total"] or 0) for row in daily_rows}
        return {
            "total_calls": int(summary["total_calls"] or 0),
            "workspaces": int(workspaces["total"] or 0),
            "workspaces_with_calls": int(summary["workspaces_with_calls"] or 0),
            "users": int(users["total"] or 0),
            "user_usage_pagination": {"limit": limit, "offset": offset,
                                      "total": int(users["total"] or 0),
                                      "has_more": offset + limit < int(users["total"] or 0),
                                      "next_offset": offset + limit if offset + limit < int(users["total"] or 0) else None},
            "user_usage": [{"user_id": row["user_id"], "display_name": row["display_name"],
                            "email": row["email"], "workspace_count": int(row["workspace_count"] or 0),
                            "call_sessions": int(row["call_sessions"] or 0),
                            "call_seconds": int(row["call_seconds"] or 0),
                            "billable_seconds": int(row["billable_seconds"] or 0),
                            "last_activity_at": row["last_activity_at"]}
                           for row in user_usage_rows],
            "active_calls": int(summary["active_calls"] or 0),
            "call_seconds": int(summary["call_seconds"] or 0),
            "billable_seconds": int(summary["billable_seconds"] or 0),
            "daily_calls": [{"date": (first_day + timedelta(days=offset)).isoformat(),
                             "calls": daily.get((first_day + timedelta(days=offset)).isoformat(), 0)}
                            for offset in range((last_day - first_day).days + 1)],
            "channel_mix": [{"label": row["label"], "calls": int(row["calls"] or 0)}
                            for row in channel_rows],
        }

    def open_carrier_calls(self) -> list[CallRecord]:
        with self._connection() as db:
            rows = db.execute(
                "SELECT * FROM calls WHERE channel = 'telephony' AND stream_id IS NOT NULL AND hangup_observed_at IS NULL"
            )
            return [CallRecord(**dict(row)) for row in rows]

    def active_capacity_session_ids(self) -> set[str]:
        """Return sessions that can still use a live media runtime."""
        recent_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(timespec="milliseconds")
        with self._connection() as db:
            rows = db.execute(
                """SELECT session_id FROM calls
                   WHERE answered_observed_at IS NOT NULL AND hangup_observed_at IS NULL
                     AND admission_rejected_reason IS NULL AND media_closed_at IS NULL
                     AND (stream_id IS NOT NULL OR answered_observed_at >= ?)""",
                (recent_cutoff,),
            )
            return {str(row["session_id"]) for row in rows}

    def stale_capacity_session_ids(self) -> set[str]:
        """Return persisted call leases that can no longer own runtime capacity."""
        recent_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(timespec="milliseconds")
        with self._connection() as db:
            rows = db.execute(
                """SELECT session_id FROM calls
                   WHERE hangup_observed_at IS NOT NULL OR admission_rejected_reason IS NOT NULL
                      OR media_closed_at IS NOT NULL
                      OR (answered_observed_at IS NOT NULL AND stream_id IS NULL
                          AND answered_observed_at < ?)
                   ORDER BY COALESCE(media_closed_at, hangup_observed_at, answered_observed_at) DESC
                   LIMIT 1000""",
                (recent_cutoff,),
            )
            return {str(row["session_id"]) for row in rows}

    def open_direct_calls(self) -> list[CallRecord]:
        """Find direct sessions whose worker exited while media was attached."""
        with self._connection() as db:
            rows = db.execute(
                """
                SELECT * FROM calls WHERE channel IN ('web', 'mobile')
                    AND stream_id IS NOT NULL AND hangup_observed_at IS NULL
                """
            )
            return [CallRecord(**dict(row)) for row in rows]

    def unconnected_direct_calls(self, before: str) -> list[CallRecord]:
        """Find expired web/mobile tickets that never claimed their reservation."""
        with self._connection() as db:
            rows = db.execute(
                """
                SELECT * FROM calls
                WHERE channel IN ('web', 'mobile') AND stream_id IS NULL
                    AND hangup_observed_at IS NULL AND answered_observed_at <= ?
                """,
                (before,),
            )
            return [CallRecord(**dict(row)) for row in rows]

    def expire_direct_call(self, session_id: str) -> CallRecord | None:
        """End a direct session only if no WebSocket claimed it concurrently."""
        with self._connection() as db:
            row = db.execute(
                """
                UPDATE calls SET hangup_observed_at = ?, outcome = 'failed'
                WHERE session_id = ? AND channel IN ('web', 'mobile')
                    AND stream_id IS NULL AND hangup_observed_at IS NULL
                RETURNING *
                """,
                (_utc_now(), session_id),
            ).fetchone()
            return CallRecord(**dict(row)) if row else None

    def observe_answer(
        self, provider: str, provider_call_id: str, *, customer_id: str = "default",
        number_id: str | None = "default", channel: str = "telephony", outbound_job_id: str | None = None,
        websocket_profile_id: str | None = None, created_by_user_id: str | None = None,
    ) -> CallRecord:
        with self._connection() as db:
            row = db.execute(
                """
                INSERT INTO calls (session_id, provider, provider_call_id, answered_observed_at,
                    customer_id, number_id, channel, outbound_job_id, websocket_profile_id, created_by_user_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (provider, provider_call_id) DO UPDATE SET
                    answered_observed_at = COALESCE(calls.answered_observed_at, excluded.answered_observed_at),
                    created_by_user_id = COALESCE(calls.created_by_user_id, excluded.created_by_user_id)
                RETURNING *
                """,
                (str(uuid4()), provider, provider_call_id, _utc_now(), customer_id, number_id, channel,
                 outbound_job_id, websocket_profile_id, created_by_user_id),
            ).fetchone()
            return CallRecord(**dict(row))

    def attach_stream(
        self, session_id: str, provider: str, provider_call_id: str, stream_id: str
    ) -> bool:
        # Permanently associate a single stream with the pilot session. A
        # reconnect would need a new epoch with explicit stale audio handling.
        with self._connection() as db:
            result = db.execute(
                """
                UPDATE calls SET stream_id = ?, media_connected_at = ?
                WHERE session_id = ? AND provider = ? AND provider_call_id = ?
                    AND answered_observed_at IS NOT NULL
                    AND hangup_observed_at IS NULL AND stream_id IS NULL
                    AND admission_rejected_reason IS NULL
                    AND NOT EXISTS (SELECT 1 FROM calls WHERE provider = ? AND stream_id = ?)
                """,
                (stream_id, _utc_now(), session_id, provider, provider_call_id, provider, stream_id),
            )
            return result.rowcount == 1

    def close_stream(self, session_id: str, stream_id: str, reason: str) -> None:
        with self._connection() as db:
            db.execute(
                """
                UPDATE calls SET media_closed_at = ?, media_close_reason = ?
                WHERE session_id = ? AND stream_id = ? AND media_closed_at IS NULL
                """,
                (_utc_now(), reason, session_id, stream_id),
            )

    def observe_hangup(
        self,
        provider: str,
        provider_call_id: str,
        duration_seconds: int | None = None,
        bill_duration_seconds: int | None = None,
        *, customer_id: str = "default", number_id: str | None = "default",
        channel: str = "telephony", outbound_job_id: str | None = None,
        outcome: str | None = None, created_by_user_id: str | None = None,
    ) -> CallRecord:
        # Retries preserve the first observed times and can fill previously
        # absent provider durations. A late answer never reopens the session.
        with self._connection() as db:
            row = db.execute(
                """
                INSERT INTO calls (
                    session_id, provider, provider_call_id, hangup_observed_at,
                    duration_seconds, bill_duration_seconds, customer_id, number_id, channel, outbound_job_id, outcome,
                    created_by_user_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (provider, provider_call_id) DO UPDATE SET
                    hangup_observed_at = COALESCE(calls.hangup_observed_at, excluded.hangup_observed_at),
                    duration_seconds = COALESCE(calls.duration_seconds, excluded.duration_seconds),
                    bill_duration_seconds = COALESCE(calls.bill_duration_seconds, excluded.bill_duration_seconds),
                    outcome = COALESCE(calls.outcome, excluded.outcome),
                    created_by_user_id = COALESCE(calls.created_by_user_id, excluded.created_by_user_id)
                RETURNING *
                """,
                (str(uuid4()), provider, provider_call_id, _utc_now(), duration_seconds, bill_duration_seconds,
                 customer_id, number_id, channel, outbound_job_id, outcome, created_by_user_id),
            ).fetchone()
            if row["stream_id"] is None:
                db.execute(
                    """
                    UPDATE recordings SET status = 'failed', failure_reason = 'media_unavailable'
                    WHERE session_id = ? AND mode = 'platform' AND status = 'pending'
                    """,
                    (row["session_id"],),
                )
            return CallRecord(**dict(row))
