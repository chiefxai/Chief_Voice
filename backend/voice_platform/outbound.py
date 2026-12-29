"""Durable provider-neutral requests and single-attempt outbound call jobs."""

from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from typing import Literal, Protocol
from uuid import uuid4
from .telemetry import current_trace_context


RequestMode = Literal["immediate", "scheduled", "queue"]
JobStatus = Literal[
    "pending", "dispatching", "originated", "ringing", "answered", "ended", "failed", "rejected", "uncertain",
]
IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
E164_NUMBER = re.compile(r"\+?[1-9][0-9]{1,14}")
MAX_BATCH_SIZE = 1000


class IdempotencyConflict(Exception):
    """An idempotency key already refers to a different request."""


class OutboundConflict(Exception):
    """An outbound job changed state or cannot accept the requested transition."""


class OriginationRejected(Exception):
    """The carrier did not accept the request."""


class OriginationUncertain(Exception):
    """The carrier might have accepted the request; automatic redial is unsafe."""


def normalize_number(number: str) -> str:
    if not isinstance(number, str) or not E164_NUMBER.fullmatch(number):
        raise ValueError("Phone numbers must use international E.164 format")
    return "+" + number.removeprefix("+")


def _utc(value: datetime | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Timestamp must include a timezone")
    return value.astimezone(timezone.utc)


def _timestamp(value: datetime | None = None) -> str:
    return _utc(value).isoformat(timespec="microseconds")


@dataclass(frozen=True, slots=True)
class OutboundRequest:
    customer_id: str
    number_id: str
    destinations: tuple[str, ...]
    mode: RequestMode
    scheduled_at: datetime | None = None
    recording_mode: str | None = None
    agent_id: str | None = None
    prompt_variables: dict[str, str] | None = None

    def __post_init__(self) -> None:
        if any(not isinstance(value, str) or not IDENTIFIER.fullmatch(value)
               for value in (self.customer_id, self.number_id)):
            raise ValueError("Invalid customer or number ID")
        if self.mode not in {"immediate", "scheduled", "queue"}:
            raise ValueError("Unknown outbound request mode")
        if self.recording_mode not in {None, "off", "provider", "platform"}:
            raise ValueError("Recording mode must be off, provider, or platform")
        if isinstance(self.destinations, str) or not 1 <= len(self.destinations) <= MAX_BATCH_SIZE:
            raise ValueError(f"Specify between 1 and {MAX_BATCH_SIZE} destinations")
        destinations = tuple(normalize_number(number) for number in self.destinations)
        if len(set(destinations)) != len(destinations):
            raise ValueError("Duplicate destination in request")
        if (self.scheduled_at is not None) != (self.mode == "scheduled"):
            raise ValueError("Only scheduled requests require a scheduled timestamp")
        object.__setattr__(self, "destinations", destinations)
        if self.scheduled_at is not None:
            object.__setattr__(self, "scheduled_at", _utc(self.scheduled_at))

    def serialized(self) -> str:
        return json.dumps(
            {
                "customer_id": self.customer_id,
                "number_id": self.number_id,
                "destinations": self.destinations,
                "mode": self.mode,
                "scheduled_at": _timestamp(self.scheduled_at) if self.scheduled_at is not None else None,
                "recording_mode": self.recording_mode,
                "agent_id": self.agent_id,
                "prompt_variables": self.prompt_variables or {},
            },
            sort_keys=True, separators=(",", ":"),
        )


@dataclass(frozen=True, slots=True)
class OutboundJob:
    job_id: str
    batch_id: str
    customer_id: str
    number_id: str
    destination: str
    status: JobStatus
    created_at: str
    claimed_at: str | None
    updated_at: str
    provider_call_id: str | None
    error: str | None


@dataclass(frozen=True, slots=True)
class OutboundBatch:
    batch_id: str
    customer_id: str
    number_id: str
    mode: RequestMode
    scheduled_at: str | None
    idempotency_key: str
    created_at: str
    jobs: tuple[OutboundJob, ...]
    traceparent: str | None = None
    tracestate: str | None = None
    dispatch_lane: str = "api"

    @property
    def status(self) -> str:
        states = {job.status for job in self.jobs}
        if len(states) == 1:
            return self.jobs[0].status
        return "partial"


class OriginationPort(Protocol):
    async def originate(
        self, job: OutboundJob, source_number: str, *, answer_url: str, hangup_url: str,
        ring_url: str | None = None,
    ) -> str: ...


class OutboundStore:
    """Persist each outbound intent before submitting an irreversible provider request.

    The outbound dispatcher owns capacity admission. It calls ``claim_jobs`` only after
    reserving the selected jobs' slots, and only sends jobs returned as claimed.
    Ambiguous provider outcomes stay visible for callback reconciliation. A
    dispatched job never goes back to pending automatically.
    """

    def __init__(self, path: str | Path):
        if str(path) in {"", ":memory:"}:
            raise ValueError("OutboundStore requires a file path")
        self.path = database_location(path)

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(db_connect(self.path, timeout=5, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
            except BaseException:
                db.rollback()
                raise
            else:
                db.commit()

    def initialize(self) -> None:
        ensure_database_parent(self.path)
        with closing(db_connect(self.path, timeout=5)) as db:
            db.execute("PRAGMA journal_mode=WAL").fetchone()
        with self._connection(write=True) as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS outbound_batches (
                    batch_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    number_id TEXT NOT NULL,
                    mode TEXT NOT NULL CHECK (mode IN ('immediate','scheduled','queue')),
                    scheduled_at TEXT,
                    due_at TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    traceparent TEXT,
                    tracestate TEXT,
                    created_by_user_id TEXT,
                    dispatch_lane TEXT NOT NULL DEFAULT 'api',
                    created_at TEXT NOT NULL,
                    UNIQUE (customer_id, idempotency_key)
                )
                """
            )
            columns = {row[1] for row in db.execute("PRAGMA table_info(outbound_batches)")}
            if "traceparent" not in columns:
                db.execute("ALTER TABLE outbound_batches ADD COLUMN traceparent TEXT")
            if "tracestate" not in columns:
                db.execute("ALTER TABLE outbound_batches ADD COLUMN tracestate TEXT")
            if "created_by_user_id" not in columns:
                db.execute("ALTER TABLE outbound_batches ADD COLUMN created_by_user_id TEXT")
            if "dispatch_lane" not in columns:
                db.execute("ALTER TABLE outbound_batches ADD COLUMN dispatch_lane TEXT NOT NULL DEFAULT 'api'")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS outbound_jobs (
                    job_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL REFERENCES outbound_batches(batch_id),
                    position INTEGER NOT NULL,
                    destination TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN (
                        'pending','dispatching','originated','ringing','answered',
                        'ended','failed','rejected','uncertain'
                    )),
                    created_at TEXT NOT NULL,
                    claimed_at TEXT,
                    updated_at TEXT NOT NULL,
                    provider_call_id TEXT,
                    error TEXT,
                    UNIQUE (batch_id, position)
                )
                """
            )
            db.execute("CREATE INDEX IF NOT EXISTS outbound_due_idx ON outbound_batches(due_at)")
            db.execute("CREATE INDEX IF NOT EXISTS outbound_job_status_idx ON outbound_jobs(status, batch_id)")

    @staticmethod
    def _job_select() -> str:
        return """
            SELECT j.job_id, j.batch_id, b.customer_id, b.number_id, j.destination,
              j.status, j.created_at, j.claimed_at, j.updated_at, j.provider_call_id, j.error
            FROM outbound_jobs AS j JOIN outbound_batches AS b ON b.batch_id = j.batch_id
        """

    @classmethod
    def _get_job(cls, db: sqlite3.Connection, job_id: str) -> OutboundJob | None:
        row = db.execute(cls._job_select() + "WHERE j.job_id = ?", (job_id,)).fetchone()
        return OutboundJob(**dict(row)) if row else None

    @classmethod
    def _batch(cls, db: sqlite3.Connection, row: sqlite3.Row) -> OutboundBatch:
        jobs = tuple(
            OutboundJob(**dict(job)) for job in db.execute(
                cls._job_select() + "WHERE j.batch_id = ? ORDER BY j.position", (row["batch_id"],),
            )
        )
        return OutboundBatch(
            batch_id=row["batch_id"], customer_id=row["customer_id"], number_id=row["number_id"],
            mode=row["mode"], scheduled_at=row["scheduled_at"], idempotency_key=row["idempotency_key"],
            created_at=row["created_at"], jobs=jobs,
            traceparent=row["traceparent"], tracestate=row["tracestate"],
            dispatch_lane=row["dispatch_lane"],
        )

    @classmethod
    def _get_batch(cls, db: sqlite3.Connection, batch_id: str) -> OutboundBatch | None:
        row = db.execute("SELECT * FROM outbound_batches WHERE batch_id=?", (batch_id,)).fetchone()
        return cls._batch(db, row) if row else None

    @classmethod
    def _existing(
        cls, db: sqlite3.Connection, customer_id: str, idempotency_key: str, request: OutboundRequest | None,
    ) -> OutboundBatch | None:
        row = db.execute(
            "SELECT * FROM outbound_batches WHERE customer_id=? AND idempotency_key=?",
            (customer_id, idempotency_key),
        ).fetchone()
        if row is None:
            return None
        if request is not None and row["request_json"] != request.serialized():
            raise IdempotencyConflict("Idempotency key already belongs to another request")
        return cls._batch(db, row)

    def existing(
        self, customer_id: str, idempotency_key: str, request: OutboundRequest | None = None,
        dispatch_lane: str = "api",
    ) -> OutboundBatch | None:
        with self._connection() as db:
            batch = self._existing(db, customer_id, idempotency_key, request)
            if batch is not None and batch.dispatch_lane != dispatch_lane:
                raise IdempotencyConflict("Idempotency key already belongs to another outbound API")
            return batch

    def submit(self, request: OutboundRequest, idempotency_key: str,
               created_by_user_id: str | None = None, dispatch_lane: str = "api") -> OutboundBatch:
        if dispatch_lane not in {"api", "programmatic"}:
            raise ValueError("Invalid outbound dispatch lane")
        if not isinstance(idempotency_key, str) or not IDENTIFIER.fullmatch(idempotency_key):
            raise ValueError("Idempotency key must contain 1 to 128 identifier characters")
        with self._connection(write=True) as db:
            existing = self._existing(db, request.customer_id, idempotency_key, request)
            if existing is not None:
                if existing.dispatch_lane != dispatch_lane:
                    raise IdempotencyConflict("Idempotency key already belongs to another outbound API")
                return existing
            created_at = _timestamp()
            scheduled_at = _timestamp(request.scheduled_at) if request.scheduled_at is not None else None
            batch_id = str(uuid4())
            traceparent, tracestate = current_trace_context()
            db.execute(
                """
                INSERT INTO outbound_batches
                  (batch_id, customer_id, number_id, mode, scheduled_at, due_at,
                   idempotency_key, request_json, created_at, traceparent, tracestate, created_by_user_id, dispatch_lane)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (batch_id, request.customer_id, request.number_id, request.mode, scheduled_at,
                 scheduled_at or created_at, idempotency_key, request.serialized(), created_at,
                 traceparent, tracestate, created_by_user_id, dispatch_lane),
            )
            db.executemany(
                """
                INSERT INTO outbound_jobs
                  (job_id, batch_id, position, destination, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                [(str(uuid4()), batch_id, position, destination, created_at, created_at)
                 for position, destination in enumerate(request.destinations)],
            )
            return self._get_batch(db, batch_id)

    def creator_for_job(self, job_id: str) -> str | None:
        with self._connection() as db:
            row = db.execute("""SELECT b.created_by_user_id FROM outbound_jobs j
                JOIN outbound_batches b ON b.batch_id = j.batch_id WHERE j.job_id = ?""", (job_id,)).fetchone()
            return row["created_by_user_id"] if row else None

    def get_batch(self, batch_id: str) -> OutboundBatch | None:
        with self._connection() as db:
            return self._get_batch(db, batch_id)

    def get_job(self, job_id: str) -> OutboundJob | None:
        with self._connection() as db:
            return self._get_job(db, job_id)

    def recording_mode_for_job(self, job_id: str) -> str | None:
        with self._connection() as db:
            row = db.execute(
                """
                SELECT b.request_json FROM outbound_jobs AS j
                JOIN outbound_batches AS b ON b.batch_id = j.batch_id WHERE j.job_id = ?
                """,
                (job_id,),
            ).fetchone()
            return json.loads(row["request_json"]).get("recording_mode") if row else None

    def agent_id_for_job(self, job_id: str) -> str | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT b.request_json FROM outbound_jobs AS j JOIN outbound_batches AS b "
                "ON b.batch_id = j.batch_id WHERE j.job_id = ?", (job_id,),
            ).fetchone()
            return json.loads(row["request_json"]).get("agent_id") if row else None

    def prompt_variables_for_job(self, job_id: str) -> dict[str, str]:
        with self._connection() as db:
            row = db.execute(
                "SELECT b.request_json FROM outbound_jobs AS j JOIN outbound_batches AS b "
                "ON b.batch_id = j.batch_id WHERE j.job_id = ?", (job_id,),
            ).fetchone()
            return json.loads(row["request_json"]).get("prompt_variables", {}) if row else {}

    def next_due(self, now: datetime | None = None, limit: int = 100,
                 dispatch_lane: str = "api") -> tuple[OutboundBatch, ...]:
        if not 1 <= limit <= MAX_BATCH_SIZE:
            raise ValueError("Invalid due batch limit")
        if dispatch_lane not in {"api", "programmatic"}:
            raise ValueError("Invalid outbound dispatch lane")
        with self._connection() as db:
            return tuple(self._batch(db, row) for row in db.execute(
                """
                SELECT b.* FROM outbound_batches AS b
                WHERE due_at <= ? AND dispatch_lane=? AND EXISTS (
                    SELECT 1 FROM outbound_jobs WHERE batch_id=b.batch_id AND status='pending'
                )
                ORDER BY CASE WHEN mode='queue' THEN 1 ELSE 0 END, due_at, created_at, batch_id
                LIMIT ?
                """,
                (_timestamp(now), dispatch_lane, limit),
            ))

    def claim_jobs(
        self, batch_id: str, job_ids: Sequence[str], now: datetime | None = None,
    ) -> tuple[OutboundJob, ...]:
        selected = set(job_ids)
        if not selected or len(selected) != len(job_ids):
            raise ValueError("Specify distinct job IDs")
        claimed_at = _timestamp(now)
        with self._connection(write=True) as db:
            batch = self._get_batch(db, batch_id)
            if batch is None or (batch.scheduled_at and batch.scheduled_at > claimed_at):
                raise OutboundConflict("Outbound batch is missing or not due")
            pending = {job.job_id for job in batch.jobs if job.status == "pending"}
            if not selected.issubset(pending) or (batch.mode != "queue" and selected != pending):
                raise OutboundConflict("Selected jobs are no longer available for admission")
            db.executemany(
                """
                UPDATE outbound_jobs SET status='dispatching', claimed_at=?, updated_at=? WHERE job_id=?
                """,
                [(claimed_at, claimed_at, job_id) for job_id in job_ids],
            )
            return tuple(self._get_job(db, job_id) for job_id in job_ids)

    def reject_batch(self, batch_id: str, reason: str) -> OutboundBatch | None:
        with self._connection(write=True) as db:
            db.execute(
                """
                UPDATE outbound_jobs SET status='rejected', error=?, updated_at=?
                WHERE batch_id=? AND status='pending'
                """,
                (reason, _timestamp(), batch_id),
            )
            return self._get_batch(db, batch_id)

    def finish(
        self, job_id: str, state: Literal["originated", "failed", "uncertain"],
        provider_call_id: str | None = None, error: str | None = None,
    ) -> OutboundJob:
        if state not in {"originated", "failed", "uncertain"}:
            raise ValueError("Invalid origination outcome")
        if state == "originated" and not provider_call_id:
            raise ValueError("Accepted origination requires a provider call ID")
        if provider_call_id is not None and not IDENTIFIER.fullmatch(provider_call_id):
            raise ValueError("Invalid provider call ID")
        with self._connection(write=True) as db:
            job = self._get_job(db, job_id)
            if job is None or job.status in {"pending", "rejected"}:
                raise OutboundConflict("Job was not claimed for origination")
            if job.provider_call_id and provider_call_id and job.provider_call_id != provider_call_id:
                raise OutboundConflict("Provider call ID mismatch")
            if job.status not in {"dispatching", "uncertain"}:
                return job  # A faster callback or completed attempt already established the outcome.
            db.execute(
                """
                UPDATE outbound_jobs SET status=?, provider_call_id=COALESCE(provider_call_id, ?),
                  error=?, updated_at=? WHERE job_id=?
                """,
                (state, provider_call_id, error, _timestamp(), job_id),
            )
            return self._get_job(db, job_id)

    def mark_callback(
        self, job_id: str, state: Literal["ringing", "answered", "ended"], provider_call_id: str,
    ) -> OutboundJob | None:
        ranks = {"ringing": 1, "answered": 2, "ended": 3}
        if state not in ranks or not IDENTIFIER.fullmatch(provider_call_id):
            raise ValueError("Invalid outbound callback state or provider call ID")
        with self._connection(write=True) as db:
            job = self._get_job(db, job_id)
            if job is None or job.status in {"pending", "rejected", "failed"}:
                return None
            if job.provider_call_id is not None and job.provider_call_id != provider_call_id:
                raise OutboundConflict("Provider call ID mismatch")
            if ranks.get(job.status, 0) >= ranks[state]:
                return job
            db.execute(
                """
                UPDATE outbound_jobs SET status=?, provider_call_id=?, error=NULL, updated_at=? WHERE job_id=?
                """,
                (state, provider_call_id, _timestamp(), job_id),
            )
            return self._get_job(db, job_id)

    def mark_uncertain(
        self, older_than_seconds: float = 60, now: datetime | None = None,
        dispatch_lane: str | None = None,
    ) -> tuple[OutboundJob, ...]:
        if older_than_seconds < 0:
            raise ValueError("Claim age cannot be negative")
        if dispatch_lane is not None and dispatch_lane not in {"api", "programmatic"}:
            raise ValueError("Invalid outbound dispatch lane")
        current = _utc(now)
        cutoff = _timestamp(current - timedelta(seconds=older_than_seconds))
        with self._connection(write=True) as db:
            changed = db.execute(
                """
                UPDATE outbound_jobs SET status='uncertain', error='origination_claim_expired', updated_at=?
                WHERE status='dispatching' AND claimed_at <= ?
                  AND (CAST(? AS TEXT) IS NULL OR batch_id IN (
                    SELECT batch_id FROM outbound_batches WHERE dispatch_lane=?
                  )) RETURNING job_id
                """,
                (_timestamp(current), cutoff, dispatch_lane, dispatch_lane),
            ).fetchall()
            return tuple(self._get_job(db, row["job_id"]) for row in changed)

    def active_jobs(self, dispatch_lane: str | None = None) -> tuple[OutboundJob, ...]:
        if dispatch_lane is not None and dispatch_lane not in {"api", "programmatic"}:
            raise ValueError("Invalid outbound dispatch lane")
        with self._connection() as db:
            return tuple(OutboundJob(**dict(row)) for row in db.execute(
                self._job_select() + """
                WHERE j.status IN ('dispatching','originated','ringing','answered','uncertain')
                  AND (CAST(? AS TEXT) IS NULL OR b.dispatch_lane=?)
                ORDER BY j.claimed_at, j.job_id
                """,
                (dispatch_lane, dispatch_lane),
            ))
