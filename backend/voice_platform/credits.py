"""Provider-neutral workspace credit ledger.

Credits are denominated in the platform pricing currency. Funding sources write
positive ledger entries; metered customer prices write negative entries. A
payment gateway can later use the same ``grant`` operation with its own source
and external reference, without changing balances or usage accounting.
"""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import sqlite3
from typing import Iterator
from uuid import uuid4

from .database import connect as db_connect, database_location, ensure_database_parent

_CENT = Decimal("0.00000001")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _amount(value: object) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Enter a valid credit amount") from exc
    if not amount.is_finite() or amount <= 0 or amount > Decimal("1000000000"):
        raise ValueError("Credit amount must be greater than zero and at most 1,000,000,000")
    normalized = amount.quantize(_CENT, rounding=ROUND_HALF_UP)
    if normalized <= 0:
        raise ValueError("Credit amount is too small to allocate")
    return normalized


def _usage_amount(row: dict) -> Decimal:
    try:
        quantity = Decimal(str(row.get("quantity", 0)))
        rate = Decimal(str(row.get("customer_rate")))
    except (InvalidOperation, ValueError):
        return Decimal(0)
    if not quantity.is_finite() or not rate.is_finite() or quantity <= 0 or rate < 0:
        return Decimal(0)
    divisor = Decimal(1_000_000) if str(row.get("metric", "")).endswith("_tokens_1m") else Decimal(1)
    return (quantity * rate / divisor).quantize(_CENT, rounding=ROUND_HALF_UP)


def _summarize_amounts(rows) -> dict[str, dict]:
    totals: dict[str, dict[str, Decimal]] = {}
    for row in rows:
        amount = Decimal(str(row["amount"]))
        currency = str(row["currency"])
        total = totals.setdefault(currency, {"allocated": Decimal(0), "used": Decimal(0), "balance": Decimal(0)})
        total["balance"] += amount
        if amount > 0:
            total["allocated"] += amount
        elif amount < 0:
            total["used"] -= amount
    return {currency: {key: float(value) for key, value in total.items()}
            for currency, total in sorted(totals.items())}


class CreditLedgerStore:
    """Append-only workspace credit ledger with idempotent usage debits."""

    def __init__(self, path: str | Path) -> None:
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
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workspace_credit_ledger (
                    entry_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    entry_type TEXT NOT NULL CHECK(entry_type IN ('grant', 'usage', 'adjustment')),
                    amount TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    source TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    external_reference TEXT,
                    description TEXT NOT NULL,
                    actor_id TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(customer_id, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS workspace_credit_ledger_history
                    ON workspace_credit_ledger(customer_id, created_at DESC, entry_id);
            """)

    def grant(self, customer_id: str, amount: object, currency: str, description: str,
              actor_id: str | None, *, source: str = "manual_admin",
              external_reference: str | None = None, idempotency_key: str | None = None) -> dict:
        value = _amount(amount)
        currency = currency.strip().upper()
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            raise ValueError("Currency must be a three-letter ISO code")
        source = source.strip().lower()
        if not source or len(source) > 64:
            raise ValueError("Funding source is required")
        description = description.strip()[:240] or "Credit allocation"
        key = (idempotency_key or f"grant:{uuid4()}").strip()[:200]
        if not key:
            raise ValueError("An idempotency key is required")
        with self._connection() as db:
            db.execute("""INSERT INTO workspace_credit_ledger
                (entry_id, customer_id, entry_type, amount, currency, source, idempotency_key,
                 external_reference, description, actor_id, created_at)
                VALUES (?, ?, 'grant', ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (customer_id, idempotency_key) DO NOTHING""",
                (str(uuid4()), customer_id, format(value, "f"), currency, source, key,
                 external_reference, description, actor_id, _now()))
            row = db.execute("SELECT * FROM workspace_credit_ledger WHERE customer_id = ? AND idempotency_key = ?",
                             (customer_id, key)).fetchone()
        return dict(row)

    def charge_usage(self, customer_id: str, entries: list[dict]) -> int:
        rows = []
        for entry in entries:
            event_id = str(entry.get("event_id") or "").strip()
            amount = _usage_amount(entry)
            currency = str(entry.get("currency") or "USD").upper()
            if not event_id or amount <= 0 or len(currency) != 3:
                continue
            category = str(entry.get("category") or "usage")
            metric = str(entry.get("metric") or "usage")
            rows.append((str(uuid4()), customer_id, "usage", format(-amount, "f"), currency,
                         "metered_usage", f"usage:{event_id}", event_id,
                         f"{category.upper()} {metric.replace('_', ' ')}", None, _now()))
        if not rows:
            return 0
        with self._connection() as db:
            db.executemany("""INSERT INTO workspace_credit_ledger
                (entry_id, customer_id, entry_type, amount, currency, source, idempotency_key,
                 external_reference, description, actor_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (customer_id, idempotency_key) DO NOTHING""", rows)
        return len(rows)

    def summary(self, customer_id: str) -> dict:
        self.reconcile_usage(customer_id)
        with self._connection() as db:
            rows = db.execute("SELECT currency, amount FROM workspace_credit_ledger WHERE customer_id = ?",
                (customer_id,)).fetchall()
            latest = db.execute("""SELECT entry_id, entry_type, amount, currency, source, description,
                external_reference, created_at FROM workspace_credit_ledger WHERE customer_id = ?
                ORDER BY created_at DESC, entry_id DESC LIMIT 20""", (customer_id,)).fetchall()
        balances = [{"currency": currency, **amounts}
                    for currency, amounts in _summarize_amounts(rows).items()]
        return {"balances": balances, "entries": [dict(row) for row in latest]}

    def summaries(self, customer_ids: list[str]) -> dict[str, dict]:
        if not customer_ids:
            return {}
        for customer_id in customer_ids:
            self.reconcile_usage(customer_id)
        placeholders = ",".join("?" for _ in customer_ids)
        with self._connection() as db:
            rows = db.execute(f"SELECT customer_id, currency, amount FROM workspace_credit_ledger "
                              f"WHERE customer_id IN ({placeholders})", customer_ids).fetchall()
        grouped: dict[str, list] = {customer_id: [] for customer_id in customer_ids}
        for row in rows:
            grouped[row["customer_id"]].append(row)
        return {customer_id: {"balances": [{"currency": currency, **amounts}
                                             for currency, amounts in _summarize_amounts(entries).items()]}
                for customer_id, entries in grouped.items()}

    def reconcile_usage(self, customer_id: str) -> None:
        """Retry missed ledger writes from the durable AI usage event log."""
        with self._connection() as db:
            rows = db.execute("""SELECT event_id, category, provider_id, model_id, metric, quantity,
                customer_rate, currency FROM ai_usage_events WHERE customer_id = ?
                AND customer_rate IS NOT NULL AND quantity > 0 AND NOT EXISTS (
                    SELECT 1 FROM workspace_credit_ledger ledger
                    WHERE ledger.customer_id = ai_usage_events.customer_id
                      AND ledger.idempotency_key = 'usage:' || ai_usage_events.event_id
                )""", (customer_id,)).fetchall()
        if rows:
            self.charge_usage(customer_id, [dict(row) for row in rows])


class CreditFundingService:
    """Provider-neutral funding contract for manual and future payment grants."""

    def __init__(self, ledger: CreditLedgerStore) -> None:
        self.ledger = ledger

    def issue(self, customer_id: str, amount: object, currency: str, description: str,
              *, source: str, actor_id: str | None = None,
              external_reference: str | None = None, idempotency_key: str | None = None) -> dict:
        """Record settled funding once, regardless of how the funds arrived."""
        return self.ledger.grant(customer_id, amount, currency, description, actor_id,
                                 source=source, external_reference=external_reference,
                                 idempotency_key=idempotency_key)
