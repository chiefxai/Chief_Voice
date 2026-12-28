"""Reusable workspace call-capacity plans managed by platform admins."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from .database import connect as db_connect, database_location, ensure_database_parent


DEFAULT_PLANS = (
    ("starter", "Starter", 4, 20),
    ("team", "Team", 10, 50),
    ("growth", "Growth", 20, 100),
    ("scale", "Scale", 50, 200),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class PlatformCallCapacityStore:
    def __init__(self, path: str | Path) -> None:
        self.path = database_location(path)

    def _connection(self):
        db = db_connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def initialize(self) -> None:
        ensure_database_parent(self.path)
        with closing(self._connection()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS platform_call_capacity_plans (
                    plan_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    concurrent_calls INTEGER NOT NULL CHECK(concurrent_calls >= 0),
                    call_starts_per_minute INTEGER NOT NULL DEFAULT 20 CHECK(call_starts_per_minute >= 1),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS platform_call_capacity_meta (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    default_plan_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workspace_call_capacity_plans (
                    workspace_id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL,
                    assignment_source TEXT NOT NULL DEFAULT 'default',
                    external_reference TEXT,
                    updated_by TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workspace_call_start_events (
                    event_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    occurred_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS workspace_call_start_events_window
                    ON workspace_call_start_events (workspace_id, occurred_at);
            """)
            plan_columns = {row[1] for row in db.execute("PRAGMA table_info(platform_call_capacity_plans)")}
            if "call_starts_per_minute" not in plan_columns:
                db.execute("ALTER TABLE platform_call_capacity_plans ADD COLUMN call_starts_per_minute INTEGER NOT NULL DEFAULT 20")
                # Bring the original seeded plan in line with the current Starter tier,
                # while leaving any deliberate admin changes intact.
                db.execute("UPDATE platform_call_capacity_plans SET concurrent_calls = 4 WHERE plan_id = 'starter' AND concurrent_calls = 1")
                for plan_id, _, _, starts in DEFAULT_PLANS:
                    db.execute("UPDATE platform_call_capacity_plans SET call_starts_per_minute = ? WHERE plan_id = ?",
                               (starts, plan_id))
            columns = {row[1] for row in db.execute("PRAGMA table_info(workspace_call_capacity_plans)")}
            if "assignment_source" not in columns:
                db.execute("ALTER TABLE workspace_call_capacity_plans ADD COLUMN assignment_source TEXT NOT NULL DEFAULT 'default'")
            if "external_reference" not in columns:
                db.execute("ALTER TABLE workspace_call_capacity_plans ADD COLUMN external_reference TEXT")
            if "updated_by" not in columns:
                db.execute("ALTER TABLE workspace_call_capacity_plans ADD COLUMN updated_by TEXT")
            now = _now()
            for plan_id, label, calls, starts in DEFAULT_PLANS:
                db.execute("""INSERT INTO platform_call_capacity_plans
                    (plan_id, label, concurrent_calls, call_starts_per_minute, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(plan_id) DO NOTHING""", (plan_id, label, calls, starts, now, now))
            db.execute("""INSERT INTO platform_call_capacity_meta (singleton, default_plan_id)
                VALUES (1, 'starter') ON CONFLICT(singleton) DO NOTHING""")

    def default_plan_id(self) -> str:
        with closing(self._connection()) as db:
            row = db.execute("SELECT default_plan_id FROM platform_call_capacity_meta WHERE singleton = 1").fetchone()
        return str(row[0])

    def plan_limit(self, workspace_id: str) -> int:
        with closing(self._connection()) as db:
            row = db.execute("""SELECT p.concurrent_calls
                FROM platform_call_capacity_plans p
                JOIN platform_call_capacity_meta m ON m.singleton = 1
                LEFT JOIN workspace_call_capacity_plans w ON w.workspace_id = ?
                WHERE p.plan_id = COALESCE(w.plan_id, m.default_plan_id)""", (workspace_id,)).fetchone()
        if row is None:
            raise LookupError("Workspace call-capacity plan unavailable")
        return int(row[0])

    def plan_rate_limit(self, workspace_id: str) -> int:
        with closing(self._connection()) as db:
            row = db.execute("""SELECT p.call_starts_per_minute
                FROM platform_call_capacity_plans p
                JOIN platform_call_capacity_meta m ON m.singleton = 1
                LEFT JOIN workspace_call_capacity_plans w ON w.workspace_id = ?
                WHERE p.plan_id = COALESCE(w.plan_id, m.default_plan_id)""", (workspace_id,)).fetchone()
        if row is None:
            raise LookupError("Workspace call-capacity plan unavailable")
        return int(row[0])

    def workspace_plan(self, workspace_id: str) -> dict:
        with closing(self._connection()) as db:
            row = db.execute("""SELECT p.plan_id, p.label, p.concurrent_calls, p.call_starts_per_minute,
                    COALESCE(w.assignment_source, 'default') AS assignment_source
                FROM platform_call_capacity_plans p
                JOIN platform_call_capacity_meta m ON m.singleton = 1
                LEFT JOIN workspace_call_capacity_plans w ON w.workspace_id = ?
                WHERE p.plan_id = COALESCE(w.plan_id, m.default_plan_id)""", (workspace_id,)).fetchone()
        if row is None:
            raise LookupError("Workspace call-capacity plan unavailable")
        return dict(row)

    def consume_call_starts(self, workspace_id: str, requested: int = 1) -> tuple[bool, int]:
        """Atomically apply a shared-database rolling 60-second call-start limit."""
        if requested < 1:
            raise ValueError("At least one call start is required")
        now = time.time()
        cutoff = now - 60
        with closing(self._connection()) as db:
            # SQLite serializes writers with BEGIN IMMEDIATE; the database adapter
            # maps this to a transaction-scoped advisory lock for PostgreSQL.
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute("""SELECT p.call_starts_per_minute
                    FROM platform_call_capacity_plans p
                    JOIN platform_call_capacity_meta m ON m.singleton = 1
                    LEFT JOIN workspace_call_capacity_plans w ON w.workspace_id = ?
                    WHERE p.plan_id = COALESCE(w.plan_id, m.default_plan_id)""", (workspace_id,)).fetchone()
                if row is None:
                    raise LookupError("Workspace call-capacity plan unavailable")
                limit = int(row[0])
                db.execute("DELETE FROM workspace_call_start_events WHERE occurred_at <= ?", (cutoff,))
                count = int(db.execute("SELECT COUNT(*) FROM workspace_call_start_events WHERE workspace_id = ?",
                                       (workspace_id,)).fetchone()[0])
                if requested > limit or count + requested > limit:
                    retry_after = 60
                    if requested <= limit:
                        expired_needed = count + requested - limit
                        event = db.execute("""SELECT occurred_at FROM workspace_call_start_events
                            WHERE workspace_id = ? ORDER BY occurred_at LIMIT 1 OFFSET ?""",
                                           (workspace_id, expired_needed - 1)).fetchone()
                        if event is not None:
                            retry_after = max(1, int(event[0] + 60 - now + 0.999))
                    db.commit()
                    return False, retry_after
                db.executemany("INSERT INTO workspace_call_start_events (event_id, workspace_id, occurred_at) VALUES (?, ?, ?)",
                               [(str(uuid4()), workspace_id, now) for _ in range(requested)])
                db.commit()
                return True, 0
            except Exception:
                db.rollback()
                raise

    def call_starts_in_window(self, workspace_id: str) -> int:
        with closing(self._connection()) as db:
            return int(db.execute("SELECT COUNT(*) FROM workspace_call_start_events WHERE workspace_id = ? AND occurred_at > ?",
                                  (workspace_id, time.time() - 60)).fetchone()[0])

    def call_start_budget(self, workspace_id: str) -> int:
        now = time.time()
        with closing(self._connection()) as db:
            row = db.execute("""SELECT p.call_starts_per_minute,
                    (SELECT COUNT(*) FROM workspace_call_start_events e
                     WHERE e.workspace_id = ? AND e.occurred_at > ?) AS used
                FROM platform_call_capacity_plans p
                JOIN platform_call_capacity_meta m ON m.singleton = 1
                LEFT JOIN workspace_call_capacity_plans w ON w.workspace_id = ?
                WHERE p.plan_id = COALESCE(w.plan_id, m.default_plan_id)""",
                               (workspace_id, now - 60, workspace_id)).fetchone()
        if row is None:
            raise LookupError("Workspace call-capacity plan unavailable")
        return max(0, int(row[0]) - int(row[1]))

    def ensure_workspaces(self, workspace_ids: list[str]) -> None:
        if not workspace_ids:
            return
        now = _now()
        with closing(self._connection()) as db, db:
            db.executemany("""INSERT INTO workspace_call_capacity_plans (workspace_id, plan_id, updated_at)
                SELECT ?, default_plan_id, ? FROM platform_call_capacity_meta WHERE singleton = 1
                ON CONFLICT(workspace_id) DO NOTHING""", [(workspace_id, now) for workspace_id in workspace_ids])

    def assign_default(self, workspace_id: str) -> int:
        now = _now()
        with closing(self._connection()) as db, db:
            db.execute("""INSERT INTO workspace_call_capacity_plans (workspace_id, plan_id, updated_at)
                SELECT ?, default_plan_id, ? FROM platform_call_capacity_meta WHERE singleton = 1
                ON CONFLICT(workspace_id) DO NOTHING""", (workspace_id, now))
            row = db.execute("""SELECT p.concurrent_calls FROM workspace_call_capacity_plans w
                JOIN platform_call_capacity_plans p ON p.plan_id = w.plan_id WHERE w.workspace_id = ?""",
                             (workspace_id,)).fetchone()
        if row is None:
            raise LookupError("Default workspace call-capacity plan unavailable")
        return int(row[0])

    def delete_workspace(self, workspace_id: str) -> None:
        with closing(self._connection()) as db, db:
            db.execute("DELETE FROM workspace_call_capacity_plans WHERE workspace_id = ?", (workspace_id,))

    def list(self, workspace_ids: list[str]) -> dict:
        self.ensure_workspaces(workspace_ids)
        with closing(self._connection()) as db:
            default_row = db.execute("SELECT default_plan_id FROM platform_call_capacity_meta WHERE singleton = 1").fetchone()
            default_plan_id = str(default_row[0])
            assigned_counts = {row[0]: int(row[1]) for row in db.execute(
                "SELECT plan_id, COUNT(*) FROM workspace_call_capacity_plans GROUP BY plan_id")}
            plans = [{**dict(row), "is_default": row["plan_id"] == default_plan_id,
                      "workspace_count": assigned_counts.get(row["plan_id"], 0)}
                     for row in db.execute("SELECT * FROM platform_call_capacity_plans ORDER BY concurrent_calls, label")]
            assignments = {row["workspace_id"]: {"plan_id": row["plan_id"],
                                                     "source": row["assignment_source"]}
                           for row in db.execute("SELECT workspace_id, plan_id, assignment_source FROM workspace_call_capacity_plans")}
        return {"default_plan_id": default_plan_id, "plans": plans, "assignments": assignments}

    def create(self, label: str, concurrent_calls: int, call_starts_per_minute: int) -> dict:
        label = label.strip()
        if not label:
            raise ValueError("Enter a plan name")
        if not 0 <= concurrent_calls <= 10_000:
            raise ValueError("Concurrent calls must be between 0 and 10,000")
        if not 1 <= call_starts_per_minute <= 10_000:
            raise ValueError("Call starts per minute must be between 1 and 10,000")
        now = _now()
        plan_id = str(uuid4())
        try:
            with closing(self._connection()) as db, db:
                db.execute("""INSERT INTO platform_call_capacity_plans
                    (plan_id, label, concurrent_calls, call_starts_per_minute, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)""",
                           (plan_id, label, concurrent_calls, call_starts_per_minute, now, now))
        except sqlite3.IntegrityError as exc:
            raise ValueError("A plan with that name already exists") from exc
        return {"plan_id": plan_id, "label": label, "concurrent_calls": concurrent_calls,
                "call_starts_per_minute": call_starts_per_minute,
                "created_at": now, "updated_at": now}

    def update(self, plan_id: str, label: str, concurrent_calls: int, call_starts_per_minute: int) -> dict:
        label = label.strip()
        if not label:
            raise ValueError("Enter a plan name")
        if not 0 <= concurrent_calls <= 10_000:
            raise ValueError("Concurrent calls must be between 0 and 10,000")
        if not 1 <= call_starts_per_minute <= 10_000:
            raise ValueError("Call starts per minute must be between 1 and 10,000")
        now = _now()
        try:
            with closing(self._connection()) as db, db:
                cursor = db.execute("""UPDATE platform_call_capacity_plans
                    SET label = ?, concurrent_calls = ?, call_starts_per_minute = ?, updated_at = ? WHERE plan_id = ?""",
                                    (label, concurrent_calls, call_starts_per_minute, now, plan_id))
                if cursor.rowcount != 1:
                    raise LookupError("Call-capacity plan unavailable")
        except sqlite3.IntegrityError as exc:
            raise ValueError("A plan with that name already exists") from exc
        return {"plan_id": plan_id, "label": label, "concurrent_calls": concurrent_calls,
                "call_starts_per_minute": call_starts_per_minute, "updated_at": now}

    def set_default(self, plan_id: str) -> None:
        with closing(self._connection()) as db, db:
            if db.execute("SELECT 1 FROM platform_call_capacity_plans WHERE plan_id = ?", (plan_id,)).fetchone() is None:
                raise LookupError("Call-capacity plan unavailable")
            db.execute("UPDATE platform_call_capacity_meta SET default_plan_id = ? WHERE singleton = 1", (plan_id,))

    def assign(self, workspace_id: str, plan_id: str, *, source: str,
               external_reference: str | None = None, updated_by: str | None = None) -> None:
        if source not in {"default", "manual", "subscription"}:
            raise ValueError("Invalid call-capacity assignment source")
        if source == "subscription" and not external_reference:
            raise ValueError("Subscription assignments require an external reference")
        now = _now()
        with closing(self._connection()) as db, db:
            if db.execute("SELECT 1 FROM platform_call_capacity_plans WHERE plan_id = ?", (plan_id,)).fetchone() is None:
                raise LookupError("Call-capacity plan unavailable")
            db.execute("""INSERT INTO workspace_call_capacity_plans
                (workspace_id, plan_id, assignment_source, external_reference, updated_by, updated_at)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(workspace_id) DO UPDATE SET
                plan_id = excluded.plan_id, assignment_source = excluded.assignment_source,
                external_reference = excluded.external_reference, updated_by = excluded.updated_by,
                updated_at = excluded.updated_at""",
                       (workspace_id, plan_id, source, external_reference, updated_by, now))

    def assignment(self, workspace_id: str) -> dict | None:
        with closing(self._connection()) as db:
            row = db.execute("""SELECT plan_id, assignment_source, external_reference
                FROM workspace_call_capacity_plans WHERE workspace_id = ?""", (workspace_id,)).fetchone()
        return ({"plan_id": row["plan_id"], "source": row["assignment_source"],
                 "external_reference": row["external_reference"]} if row else None)

    def reset_to_default(self, workspace_id: str, *, updated_by: str | None = None) -> None:
        plan_id = self.default_plan_id()
        self.assign(workspace_id, plan_id, source="default", updated_by=updated_by)

    def delete(self, plan_id: str) -> None:
        with closing(self._connection()) as db, db:
            if db.execute("SELECT default_plan_id FROM platform_call_capacity_meta WHERE singleton = 1").fetchone()[0] == plan_id:
                raise ValueError("Choose another default plan before deleting this one")
            assigned = db.execute("SELECT COUNT(*) FROM workspace_call_capacity_plans WHERE plan_id = ?", (plan_id,)).fetchone()[0]
            if assigned:
                raise ValueError("Move workspaces to another plan before deleting this one")
            cursor = db.execute("DELETE FROM platform_call_capacity_plans WHERE plan_id = ?", (plan_id,))
            if cursor.rowcount != 1:
                raise LookupError("Call-capacity plan unavailable")
