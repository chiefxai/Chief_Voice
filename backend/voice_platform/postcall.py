"""Customer-scoped transcripts and durable post-call evaluation jobs.

The transcript is independent of audio recording. Caller text is recognized
speech, and assistant text is generated output, which may not have been heard.
All store operations are synchronous and can be called via asyncio.to_thread.
"""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
import time
from uuid import uuid4

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry
from referencing.exceptions import Unresolvable
from .bridge import log_event
from .telemetry import count, current_trace_context, extract_link, observe, span
from .postcall_integrations import normalize_mcp_servers, validate_endpoint_url, validate_env_name


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class PostCallConfig:
    customer_id: str
    version: int
    enabled: bool
    prompt: str
    output_schema: dict
    criteria: list[str]
    updated_at: str | None
    post_call_webhook_url: str | None = None
    post_call_webhook_token_env: str | None = None
    post_call_mcp_servers: list[dict] = field(default_factory=list)
    post_call_knowledge_base_ids: list[str] = field(default_factory=list)
    knowledge_context: str = ""
    model: str | None = None
    provider: str | None = None


@dataclass(frozen=True, slots=True)
class TranscriptSession:
    customer_id: str
    session_id: str
    config: PostCallConfig
    started_at: str
    finished_at: str | None
    capture_error: str | None = None
    agent_id: str | None = None
    agent_snapshot: dict | None = None


@dataclass(frozen=True, slots=True)
class TranscriptEntry:
    event_id: str
    speaker: str
    text: str
    item_id: str | None
    response_id: str | None
    observed_at: str
    sequence: int
    text_basis: str


@dataclass(frozen=True, slots=True)
class PostCallJob:
    job_id: str
    customer_id: str
    session_id: str
    config: PostCallConfig
    status: str
    attempts: int
    max_attempts: int
    lease_token: str | None
    lease_until: float | None
    result: dict | None
    error_code: str | None
    created_at: str
    finished_at: str | None
    available_at: float
    webhook_status: str
    webhook_attempts: int
    webhook_max_attempts: int
    webhook_lease_token: str | None
    webhook_lease_until: float | None
    webhook_error_code: str | None
    webhook_delivered_at: str | None
    traceparent: str | None = None
    tracestate: str | None = None


def _config_from_row(row: sqlite3.Row) -> PostCallConfig:
    return PostCallConfig(
        row["customer_id"], row["version"], bool(row["enabled"]), row["prompt"],
        json.loads(row["output_schema"]), json.loads(row["criteria"]), row["updated_at"],
        row["post_call_webhook_url"], row["post_call_webhook_token_env"],
        json.loads(row["post_call_mcp_servers_json"] or "[]"),
    )


def _session_from_row(row: sqlite3.Row) -> TranscriptSession:
    return TranscriptSession(
        row["customer_id"], row["session_id"], PostCallConfig(**json.loads(row["config_json"])),
        row["started_at"], row["finished_at"],
        row["capture_error"],
        row["agent_id"],
        json.loads(row["agent_snapshot_json"]) if row["agent_snapshot_json"] else None,
    )


def _job_from_row(row: sqlite3.Row) -> PostCallJob:
    return PostCallJob(
        row["job_id"], row["customer_id"], row["session_id"],
        PostCallConfig(**json.loads(row["config_json"])), row["status"], row["attempts"],
        row["max_attempts"], row["lease_token"], row["lease_until"],
        json.loads(row["result_json"]) if row["result_json"] is not None else None,
        row["error_code"], row["created_at"], row["finished_at"], row["available_at"],
        row["webhook_status"], row["webhook_attempts"], row["webhook_max_attempts"],
        row["webhook_lease_token"], row["webhook_lease_until"], row["webhook_error_code"], row["webhook_delivered_at"],
        row["traceparent"], row["tracestate"],
    )


_JOB_SELECT = """
    SELECT jobs.*, sessions.customer_id, sessions.config_json
    FROM postcall_jobs AS jobs JOIN transcript_sessions AS sessions USING (session_id)
"""


class PostCallStore:
    def __init__(self, path: str | Path) -> None:
        if str(path) in {"", ":memory:"}:
            raise ValueError("PostCallStore requires a file path")
        self.path = database_location(path)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(db_connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db

    def initialize(self) -> None:
        ensure_database_parent(self.path)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.executescript("""
                CREATE TABLE IF NOT EXISTS postcall_configs (
                    customer_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                    prompt TEXT NOT NULL,
                    output_schema TEXT NOT NULL,
                    criteria TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    post_call_webhook_url TEXT,
                    post_call_webhook_token_env TEXT,
                    post_call_mcp_servers_json TEXT NOT NULL DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS transcript_sessions (
                    session_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    capture_error TEXT,
                    agent_id TEXT,
                    agent_snapshot_json TEXT
                );
                CREATE TABLE IF NOT EXISTS transcript_entries (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES transcript_sessions(session_id),
                    event_id TEXT NOT NULL,
                    speaker TEXT NOT NULL CHECK (speaker IN ('caller', 'assistant')),
                    text TEXT NOT NULL,
                    item_id TEXT,
                    response_id TEXT,
                    observed_at TEXT NOT NULL,
                    UNIQUE (session_id, event_id)
                );
                CREATE INDEX IF NOT EXISTS transcript_session_order
                    ON transcript_entries(session_id, sequence);
                CREATE TABLE IF NOT EXISTS postcall_jobs (
                    job_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL UNIQUE REFERENCES transcript_sessions(session_id),
                    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
                    lease_token TEXT,
                    lease_until REAL,
                    result_json TEXT,
                    error_code TEXT,
                    created_at TEXT NOT NULL,
                    finished_at TEXT,
                    available_at REAL NOT NULL,
                    task_enqueued_at REAL,
                    webhook_status TEXT NOT NULL DEFAULT 'not_configured'
                        CHECK (webhook_status IN ('not_configured', 'waiting_for_evaluation', 'queued', 'running', 'delivered', 'failed')),
                    webhook_attempts INTEGER NOT NULL DEFAULT 0,
                    webhook_max_attempts INTEGER NOT NULL DEFAULT 8 CHECK (webhook_max_attempts >= 1),
                    webhook_lease_token TEXT,
                    webhook_lease_until REAL,
                    webhook_available_at REAL,
                    webhook_error_code TEXT,
                    webhook_delivered_at TEXT
                );
                CREATE INDEX IF NOT EXISTS postcall_job_queue
                    ON postcall_jobs(status, available_at, lease_until);
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(transcript_sessions)")}
            if "capture_error" not in columns:
                db.execute("ALTER TABLE transcript_sessions ADD COLUMN capture_error TEXT")
            if "agent_id" not in columns:
                db.execute("ALTER TABLE transcript_sessions ADD COLUMN agent_id TEXT")
            if "agent_snapshot_json" not in columns:
                db.execute("ALTER TABLE transcript_sessions ADD COLUMN agent_snapshot_json TEXT")
            config_columns = {row["name"] for row in db.execute("PRAGMA table_info(postcall_configs)")}
            for name, declaration in (
                ("post_call_webhook_url", "TEXT"),
                ("post_call_webhook_token_env", "TEXT"),
                ("post_call_mcp_servers_json", "TEXT NOT NULL DEFAULT '[]'"),
            ):
                if name not in config_columns:
                    db.execute(f"ALTER TABLE postcall_configs ADD COLUMN {name} {declaration}")
            job_columns = {row["name"] for row in db.execute("PRAGMA table_info(postcall_jobs)")}
            for name, declaration in (
                ("webhook_status", "TEXT NOT NULL DEFAULT 'not_configured'"),
                ("webhook_attempts", "INTEGER NOT NULL DEFAULT 0"),
                ("webhook_max_attempts", "INTEGER NOT NULL DEFAULT 8"),
                ("webhook_lease_token", "TEXT"),
                ("webhook_lease_until", "REAL"),
                ("webhook_available_at", "REAL"),
                ("webhook_error_code", "TEXT"),
                ("webhook_delivered_at", "TEXT"),
                ("task_enqueued_at", "REAL"),
                ("traceparent", "TEXT"),
                ("tracestate", "TEXT"),
            ):
                if name not in job_columns:
                    db.execute(f"ALTER TABLE postcall_jobs ADD COLUMN {name} {declaration}")

    def configure_customer(
        self, customer_id: str, prompt: str, output_schema: dict,
        criteria: list[str], enabled: bool = True,
        post_call_webhook_url: str | None = None,
        post_call_webhook_token_env: str | None = None,
        post_call_mcp_servers: list[dict] | None = None,
    ) -> PostCallConfig:
        if not customer_id or not isinstance(prompt, str) or (enabled and not prompt.strip()):
            raise ValueError("A customer and evaluation prompt are required")
        if not isinstance(enabled, bool) or not isinstance(output_schema, dict):
            raise ValueError("Use a boolean enabled flag and a JSON Schema object")
        if not isinstance(criteria, list) or any(not isinstance(c, str) or not c.strip() for c in criteria):
            raise ValueError("Evaluation criteria must be nonempty strings")
        schema_json = _encode(output_schema)
        criteria_json = _encode(criteria)
        Draft202012Validator.check_schema(json.loads(schema_json))
        webhook_url = validate_endpoint_url(post_call_webhook_url, "Post-call webhook URL")
        webhook_token_env = validate_env_name(post_call_webhook_token_env, "Webhook token environment variable")
        mcp_servers = normalize_mcp_servers(post_call_mcp_servers)
        with self._connection() as db:
            row = db.execute(
                """
                INSERT INTO postcall_configs (
                    customer_id, version, enabled, prompt, output_schema, criteria, updated_at,
                    post_call_webhook_url, post_call_webhook_token_env, post_call_mcp_servers_json
                ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (customer_id) DO UPDATE SET version = version + 1,
                    enabled = excluded.enabled, prompt = excluded.prompt,
                    output_schema = excluded.output_schema, criteria = excluded.criteria,
                    updated_at = excluded.updated_at,
                    post_call_webhook_url = excluded.post_call_webhook_url,
                    post_call_webhook_token_env = excluded.post_call_webhook_token_env,
                    post_call_mcp_servers_json = excluded.post_call_mcp_servers_json
                RETURNING *
                """,
                (customer_id, int(enabled), prompt, schema_json, criteria_json, _utc_now(),
                 webhook_url, webhook_token_env, _encode(mcp_servers)),
            ).fetchone()
            return _config_from_row(row)

    def get_config(self, customer_id: str) -> PostCallConfig | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM postcall_configs WHERE customer_id = ?", (customer_id,)).fetchone()
            return _config_from_row(row) if row else None

    def start_session(
        self, customer_id: str, session_id: str, agent_id: str | None = None,
        config_override: PostCallConfig | None = None,
        agent_snapshot: dict | None = None,
    ) -> TranscriptSession:
        if not customer_id or not session_id:
            raise ValueError("A customer and session ID are required")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM postcall_configs WHERE customer_id = ?", (customer_id,)).fetchone()
            config = config_override or (_config_from_row(row) if row else PostCallConfig(customer_id, 0, False, "", {}, [], None))
            db.execute(
                """
                INSERT INTO transcript_sessions (session_id, customer_id, config_json, started_at, agent_id, agent_snapshot_json)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (session_id) DO NOTHING
                """,
                (session_id, customer_id, _encode(asdict(config)), _utc_now(), agent_id,
                 _encode(agent_snapshot) if agent_snapshot else None),
            )
            row = db.execute(
                "SELECT * FROM transcript_sessions WHERE customer_id = ? AND session_id = ?",
                (customer_id, session_id),
            ).fetchone()
            if row is None:
                raise LookupError("Transcript session unavailable")
            return _session_from_row(row)

    def get_session(self, customer_id: str, session_id: str) -> TranscriptSession | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM transcript_sessions WHERE customer_id = ? AND session_id = ?",
                (customer_id, session_id),
            ).fetchone()
            return _session_from_row(row) if row else None

    def append_transcript(
        self, customer_id: str, session_id: str, event_id: str, speaker: str, text: str,
        item_id: str | None = None, response_id: str | None = None,
    ) -> bool:
        if not event_id or speaker not in {"caller", "assistant"} or not isinstance(text, str):
            raise ValueError("Final transcript requires a stable event ID, speaker and text")
        if not text.strip():
            return False
        with self._connection() as db:
            result = db.execute(
                """
                INSERT INTO transcript_entries (session_id, event_id, speaker, text, item_id, response_id, observed_at)
                SELECT session_id, ?, ?, ?, ?, ?, ? FROM transcript_sessions
                WHERE customer_id = ? AND session_id = ? AND finished_at IS NULL
                ON CONFLICT (session_id, event_id) DO NOTHING
                """,
                (event_id, speaker, text, item_id, response_id, _utc_now(), customer_id, session_id),
            )
            return result.rowcount == 1

    def get_transcript(self, customer_id: str, session_id: str, limit: int | None = None,
                       offset: int = 0) -> list[TranscriptEntry]:
        with self._connection() as db:
            paging = " LIMIT ? OFFSET ?" if limit is not None else ""
            params: tuple = (customer_id, session_id, limit, offset) if limit is not None else (customer_id, session_id)
            rows = db.execute(
                """
                SELECT entries.event_id, entries.speaker, entries.text, entries.item_id,
                    entries.response_id, entries.observed_at, entries.sequence
                FROM transcript_entries AS entries JOIN transcript_sessions AS sessions USING (session_id)
                WHERE sessions.customer_id = ? AND session_id = ? ORDER BY entries.sequence
                """ + paging,
                params,
            )
            return [
                TranscriptEntry(
                    **dict(row), text_basis="recognized" if row["speaker"] == "caller" else "generated"
                )
                for row in rows
            ]

    def count_transcript(self, customer_id: str, session_id: str) -> int:
        with self._connection() as db:
            row = db.execute("""SELECT COUNT(*) FROM transcript_entries AS entries
                JOIN transcript_sessions AS sessions USING (session_id)
                WHERE sessions.customer_id = ? AND session_id = ?""", (customer_id, session_id)).fetchone()
            return int(row[0])

    def finish_session(self, customer_id: str, session_id: str, capture_error: str | None = None) -> str | None:
        """Seal final events and enqueue at most one evaluation in the same transaction."""
        traceparent, tracestate = current_trace_context()
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM transcript_sessions WHERE customer_id = ? AND session_id = ?",
                (customer_id, session_id),
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE transcript_sessions SET finished_at = ?, capture_error = ? WHERE session_id = ? AND finished_at IS NULL",
                (_utc_now(), capture_error, session_id),
            )
            if capture_error or row["capture_error"] or not _session_from_row(row).config.enabled:
                return None
            db.execute(
                """
                INSERT INTO postcall_jobs (job_id, session_id, status, created_at, available_at, traceparent, tracestate)
                VALUES (?, ?, 'queued', ?, ?, ?, ?) ON CONFLICT (session_id) DO NOTHING
                """,
                (str(uuid4()), session_id, _utc_now(), time.time(), traceparent, tracestate),
            )
            job = db.execute("SELECT job_id FROM postcall_jobs WHERE session_id = ?", (session_id,)).fetchone()
            return job["job_id"]

    def get_job(self, customer_id: str, session_id: str) -> PostCallJob | None:
        with self._connection() as db:
            row = db.execute(
                _JOB_SELECT + " WHERE sessions.customer_id = ? AND jobs.session_id = ?", (customer_id, session_id),
            ).fetchone()
            return _job_from_row(row) if row else None

    def get_job_by_id(self, job_id: str) -> PostCallJob | None:
        with self._connection() as db:
            row = db.execute(_JOB_SELECT + " WHERE jobs.job_id = ?", (job_id,)).fetchone()
            return _job_from_row(row) if row else None

    def pending_task_ids(self, limit: int = 50) -> list[str]:
        with self._connection() as db:
            rows = db.execute(
                """SELECT job_id FROM postcall_jobs
                   WHERE status = 'queued' AND available_at <= ? AND task_enqueued_at IS NULL
                   ORDER BY available_at, created_at, job_id LIMIT ?""",
                (time.time(), max(1, min(limit, 500))),
            ).fetchall()
            return [row["job_id"] for row in rows]

    def mark_task_enqueued(self, job_id: str) -> None:
        with self._connection() as db:
            db.execute(
                "UPDATE postcall_jobs SET task_enqueued_at = ? WHERE job_id = ? AND status = 'queued'",
                (time.time(), job_id),
            )

    def clear_task_enqueued(self, job_id: str) -> None:
        with self._connection() as db:
            db.execute(
                "UPDATE postcall_jobs SET task_enqueued_at = NULL WHERE job_id = ? AND status = 'queued'",
                (job_id,),
            )

    def claim_job(self, lease_seconds: int = 120, job_id: str | None = None) -> PostCallJob | None:
        if lease_seconds <= 0:
            raise ValueError("A positive lease duration is required")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            db.execute(
                """
                UPDATE postcall_jobs SET status = 'failed', error_code = 'lease_expired',
                    finished_at = ?, lease_token = NULL, lease_until = NULL
                WHERE status = 'running' AND lease_until <= ? AND attempts >= max_attempts
                """,
                (_utc_now(), now),
            )
            query = """
                SELECT job_id FROM postcall_jobs
                WHERE attempts < max_attempts AND (
                    (status = 'queued' AND available_at <= ?) OR
                    (status = 'running' AND lease_until <= ?)
                )
            """
            parameters: tuple = (now, now)
            if job_id is not None:
                query += " AND job_id = ?"
                parameters += (job_id,)
            query += " ORDER BY available_at, created_at, job_id LIMIT 1"
            row = db.execute(query, parameters).fetchone()
            if row is None:
                return None
            job_id = row["job_id"]
            db.execute(
                """
                UPDATE postcall_jobs SET status = 'running', attempts = attempts + 1,
                    lease_token = ?, lease_until = ?, error_code = NULL WHERE job_id = ?
                """,
                (str(uuid4()), now + lease_seconds, job_id),
            )
            job = db.execute(_JOB_SELECT + " WHERE jobs.job_id = ?", (job_id,)).fetchone()
            return _job_from_row(job)

    def complete_job(self, job_id: str, lease_token: str, result: dict) -> bool:
        # Validate the result against the immutable session configuration. The
        # empty registry disables automatic retrieval of remote schema references.
        with self._connection() as db:
            row = db.execute(
                _JOB_SELECT + " WHERE jobs.job_id = ? AND status = 'running' AND lease_token = ? AND lease_until > ?",
                (job_id, lease_token, time.time()),
            ).fetchone()
        if row is None:
            return False
        if not isinstance(result, dict):
            raise ValueError("Evaluation result must be a JSON object")
        result_json = _encode(result)
        Draft202012Validator(_job_from_row(row).config.output_schema, registry=Registry()).validate(
            json.loads(result_json)
        )
        with self._connection() as db:
            update = db.execute(
                """
                UPDATE postcall_jobs SET status = 'completed', result_json = ?, finished_at = ?,
                    error_code = NULL, lease_token = NULL, lease_until = NULL
                WHERE job_id = ? AND status = 'running' AND lease_token = ? AND lease_until > ?
                """,
                (result_json, _utc_now(), job_id, lease_token, time.time()),
            )
            if update.rowcount == 1:
                config = _job_from_row(row).config
                db.execute(
                    "UPDATE postcall_jobs SET webhook_status = ?, webhook_available_at = ? WHERE job_id = ?",
                    ("queued" if config.post_call_webhook_url else "not_configured",
                     time.time() if config.post_call_webhook_url else None, job_id),
                )
            return update.rowcount == 1

    def claim_webhook(self, lease_seconds: int = 30) -> PostCallJob | None:
        if lease_seconds <= 0:
            raise ValueError("A positive webhook lease duration is required")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            db.execute(
                """
                UPDATE postcall_jobs SET webhook_status = 'failed', webhook_error_code = 'webhook_lease_expired',
                    webhook_lease_token = NULL, webhook_lease_until = NULL
                WHERE status = 'completed' AND webhook_status = 'running'
                    AND webhook_lease_until <= ? AND webhook_attempts >= webhook_max_attempts
                """,
                (now,),
            )
            row = db.execute(
                _JOB_SELECT + """ WHERE jobs.status = 'completed' AND (
                    (jobs.webhook_status = 'queued' AND jobs.webhook_available_at <= ?) OR
                    (jobs.webhook_status = 'running' AND jobs.webhook_lease_until <= ? AND
                     jobs.webhook_attempts < jobs.webhook_max_attempts)
                ) ORDER BY jobs.webhook_available_at, jobs.created_at, jobs.job_id LIMIT 1""",
                (now, now),
            ).fetchone()
            if row is None:
                return None
            job_id = row["job_id"]
            db.execute(
                """UPDATE postcall_jobs SET webhook_status = 'running', webhook_attempts = webhook_attempts + 1,
                    webhook_lease_token = ?, webhook_lease_until = ?, webhook_error_code = NULL WHERE job_id = ?""",
                (str(uuid4()), now + lease_seconds, job_id),
            )
            claimed = db.execute(_JOB_SELECT + " WHERE jobs.job_id = ?", (job_id,)).fetchone()
            return _job_from_row(claimed)

    def complete_webhook(self, job_id: str, lease_token: str) -> bool:
        with self._connection() as db:
            update = db.execute(
                """UPDATE postcall_jobs SET webhook_status = 'delivered', webhook_delivered_at = ?,
                    webhook_error_code = NULL, webhook_lease_token = NULL, webhook_lease_until = NULL
                WHERE job_id = ? AND status = 'completed' AND webhook_status = 'running'
                    AND webhook_lease_token = ? AND webhook_lease_until > ?""",
                (_utc_now(), job_id, lease_token, time.time()),
            )
            return update.rowcount == 1

    def fail_webhook(self, job_id: str, lease_token: str, error_code: str, retry_delay_seconds: int = 15) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", error_code) or retry_delay_seconds < 0:
            raise ValueError("Use a short webhook error code and nonnegative retry delay")
        with self._connection() as db:
            now = time.time()
            update = db.execute(
                """UPDATE postcall_jobs SET
                    webhook_status = CASE WHEN webhook_attempts >= webhook_max_attempts THEN 'failed' ELSE 'queued' END,
                    webhook_available_at = ?, webhook_error_code = ?, webhook_lease_token = NULL,
                    webhook_lease_until = NULL
                WHERE job_id = ? AND status = 'completed' AND webhook_status = 'running'
                    AND webhook_lease_token = ? AND webhook_lease_until > ?""",
                (now + retry_delay_seconds, error_code, job_id, lease_token, now),
            )
            return update.rowcount == 1

    def get_webhook_status(self, customer_id: str, session_id: str) -> dict | None:
        job = self.get_job(customer_id, session_id)
        if job is None:
            return None
        if not job.config.post_call_webhook_url:
            status = "not_configured"
        elif job.status != "completed":
            status = "waiting_for_evaluation" if job.status != "failed" else "not_sent_evaluation_failed"
        else:
            status = job.webhook_status
        return {
            "status": status, "attempts": job.webhook_attempts,
            "error_code": job.webhook_error_code, "delivered_at": job.webhook_delivered_at,
        }

    def fail_job(self, job_id: str, lease_token: str, error_code: str, retry_delay_seconds: int = 30) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", error_code) or retry_delay_seconds < 0:
            raise ValueError("Use a short error code and nonnegative retry delay")
        with self._connection() as db:
            now = time.time()
            update = db.execute(
                """
                UPDATE postcall_jobs SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END,
                    finished_at = CASE WHEN attempts >= max_attempts THEN ? ELSE NULL END,
                    error_code = ?, available_at = ?, lease_token = NULL, lease_until = NULL,
                    task_enqueued_at = CASE WHEN attempts >= max_attempts THEN task_enqueued_at ELSE NULL END
                WHERE job_id = ? AND status = 'running' AND lease_token = ? AND lease_until > ?
                """,
                (_utc_now(), error_code, now + retry_delay_seconds, job_id, lease_token, now),
            )
            return update.rowcount == 1


Evaluator = Callable[[PostCallConfig, list[TranscriptEntry]], dict]


def run_one_job(store: PostCallStore, evaluator: Evaluator, lease_seconds: int = 120,
                job_id: str | None = None, usage_meter=None, platform_pricing=None) -> bool:
    """Claim one job and call the injected evaluator outside the database transaction.

    The caller runs this in a background worker and provides evaluation transport.
    The worker must set the evaluator's network timeout below the configured lease.
    Jobs whose leases expire may be evaluated again, but stale workers cannot write
    over a newer result.
    """
    job = store.claim_job(lease_seconds, job_id)
    if job is None:
        return False
    assert job.lease_token is not None
    transcript = store.get_transcript(job.customer_id, job.session_id)
    started = time.perf_counter()
    link = extract_link(job.traceparent or "", job.tracestate or "")
    with span("voice.postcall.evaluation", {
        "voice.job.id": job.job_id, "voice.session.id": job.session_id,
        "voice.mcp.server_count": len(job.config.post_call_mcp_servers),
    }, links=[link] if link else None):
        log_event("postcall_evaluation_started", job_id=job.job_id, session_id=job.session_id,
                  attempt=job.attempts, mcp_server_count=len(job.config.post_call_mcp_servers))
        try:
            result = evaluator(job.config, transcript)
        except Exception:
            # Provider errors can contain customer text. Store a generic code only.
            store.fail_job(job.job_id, job.lease_token, "evaluation_failed")
            log_event("postcall_evaluation_failed", job_id=job.job_id, session_id=job.session_id,
                      attempt=job.attempts, error_code="evaluation_failed")
            count("voice.postcall.evaluations", attributes={"voice.outcome": "failed"})
            observe("voice.postcall.evaluation.duration", (time.perf_counter() - started) * 1000,
                    attributes={"voice.outcome": "failed"})
            return True
        usage_events = getattr(evaluator, "usage_events", [])
        if usage_meter is not None and platform_pricing is not None and usage_events:
            try:
                snapshot = platform_pricing.get()
                rates = {(entry["category"], entry["provider_id"], entry.get("model_id"), entry["metric"]): entry
                         for entry in snapshot["rates"]}
                rows = []
                active_call_seconds = usage_meter.active_call_seconds(job.customer_id, job.session_id)
                for index, usage in enumerate(usage_events, start=1):
                    metric = str(usage["metric"])
                    base_metric = metric.removesuffix("_unavailable")
                    rate = rates.get((usage["category"], usage["provider_id"], usage.get("model_id"), base_metric), {})
                    customer_unit = rate.get("customer_unit")
                    rows.append({**usage, "event_id": f"postcall:{job.job_id}:{index}:{metric}",
                                 "provider_rate": rate.get("provider_cost"),
                                 "customer_unit": customer_unit,
                                 "customer_rate": rate.get("customer_price"),
                                 "customer_quantity": active_call_seconds if customer_unit in {"call_second", "call_minute"} else None,
                                 "currency": snapshot["currency"]})
                usage_meter.record_many(job.customer_id, job.session_id, rows)
            except Exception as exc:
                log_event("postcall_usage_persist_failed", job_id=job.job_id, error_type=type(exc).__name__)
        try:
            completed = store.complete_job(job.job_id, job.lease_token, result)
        except (ValidationError, ValueError, TypeError, Unresolvable):
            evaluation_outcome = "invalid_result"
            store.fail_job(job.job_id, job.lease_token, "invalid_evaluation_result")
            log_event("postcall_evaluation_failed", job_id=job.job_id, session_id=job.session_id,
                      attempt=job.attempts, error_code="invalid_evaluation_result")
            count("voice.postcall.evaluations", attributes={"voice.outcome": "invalid_result"})
        else:
            evaluation_outcome = "completed" if completed else "lease_lost"
            log_event("postcall_evaluation_completed" if completed else "postcall_evaluation_lease_lost",
                      job_id=job.job_id, session_id=job.session_id, attempt=job.attempts)
            count("voice.postcall.evaluations", attributes={"voice.outcome": evaluation_outcome})
        observe("voice.postcall.evaluation.duration", (time.perf_counter() - started) * 1000,
                attributes={"voice.outcome": evaluation_outcome})
    return True
