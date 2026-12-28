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
from .pricing_units import customer_units_per_call_second, customer_units_per_provider_unit, is_call_time_unit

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
    if not quantity.is_finite() or not rate.is_finite() or quantity < 0 or rate < 0:
        return Decimal(0)
    metric = str(row.get("metric", ""))
    unit = row.get("customer_unit")
    try:
        if is_call_time_unit(unit):
            raw_customer_quantity = row.get("customer_quantity")
            if raw_customer_quantity is None:
                return Decimal(0)
            customer_quantity = Decimal(str(raw_customer_quantity))
            if not customer_quantity.is_finite() or customer_quantity < 0:
                return Decimal(0)
            quantity = customer_quantity
            scale = customer_units_per_call_second(unit)
        else:
            if quantity <= 0:
                return Decimal(0)
            scale = customer_units_per_provider_unit(metric, unit)
    except (InvalidOperation, ValueError):
        return Decimal(0)
    return (quantity * rate * scale).quantize(_CENT, rounding=ROUND_HALF_UP)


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
    """Append-only owner-account credit ledger with idempotent usage debits."""

    def __init__(self, path: str | Path) -> None:
        self.path = database_location(path)
        self.account_resolver = None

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
                CREATE TABLE IF NOT EXISTS workspace_credit_account_migrations (
                    workspace_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, migrated_at TEXT NOT NULL
                );
            """)

    def migrate_workspace_accounts(self, owners: dict[str, str]) -> None:
        """Copy historical workspace entries into their owner's shared account once."""
        if not owners:
            return
        for workspace_id, owner_id in owners.items():
            with self._connection() as db:
                migrated_owner = db.execute("SELECT owner_id FROM workspace_credit_account_migrations WHERE workspace_id = ?",
                                            (workspace_id,)).fetchone()
            if migrated_owner and migrated_owner["owner_id"] == owner_id:
                continue
            self.reconcile_usage(workspace_id, owner_id)
            with self._connection() as db:
                rows = db.execute("SELECT * FROM workspace_credit_ledger WHERE customer_id = ? ORDER BY created_at, entry_id",
                                  (workspace_id,)).fetchall()
                migrated = [(str(uuid4()), owner_id, row["entry_type"], row["amount"], row["currency"],
                    row["source"], f"owner-migration:{workspace_id}:{row['idempotency_key']}",
                    row["external_reference"], row["description"], row["actor_id"], row["created_at"]) for row in rows]
                if migrated:
                    db.executemany("""INSERT INTO workspace_credit_ledger
                        (entry_id, customer_id, entry_type, amount, currency, source, idempotency_key,
                         external_reference, description, actor_id, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (customer_id, idempotency_key) DO NOTHING""", migrated)
                db.execute("""INSERT INTO workspace_credit_account_migrations (workspace_id, owner_id, migrated_at)
                    VALUES (?, ?, ?) ON CONFLICT (workspace_id) DO UPDATE SET owner_id = excluded.owner_id,
                    migrated_at = excluded.migrated_at""", (workspace_id, owner_id, _now()))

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
        account_id = self.account_resolver(customer_id) if self.account_resolver else None
        account_id = account_id or customer_id
        self.reconcile_usage(customer_id, account_id)
        with self._connection() as db:
            rows = db.execute("SELECT currency, amount FROM workspace_credit_ledger WHERE customer_id = ?",
                (account_id,)).fetchall()
            latest = db.execute("""SELECT entry_id, entry_type, amount, currency, source, description,
                external_reference, created_at FROM workspace_credit_ledger WHERE customer_id = ?
                ORDER BY created_at DESC, entry_id DESC LIMIT 20""", (account_id,)).fetchall()
        balances = [{"currency": currency, **amounts}
                    for currency, amounts in _summarize_amounts(rows).items()]
        return {"balances": balances, "entries": [dict(row) for row in latest]}

    def summaries(self, customer_ids: list[str]) -> dict[str, dict]:
        if not customer_ids:
            return {}
        account_ids = {customer_id: (self.account_resolver(customer_id) if self.account_resolver else None) or customer_id
                       for customer_id in customer_ids}
        for customer_id in customer_ids:
            self.reconcile_usage(customer_id, account_ids[customer_id])
        unique_accounts = sorted(set(account_ids.values()))
        placeholders = ",".join("?" for _ in unique_accounts)
        with self._connection() as db:
            rows = db.execute(f"SELECT customer_id, currency, amount FROM workspace_credit_ledger "
                              f"WHERE customer_id IN ({placeholders})", unique_accounts).fetchall()
        grouped: dict[str, list] = {customer_id: [] for customer_id in customer_ids}
        for row in rows:
            for customer_id, account_id in account_ids.items():
                if account_id == row["customer_id"]:
                    grouped[customer_id].append(row)
        return {customer_id: {"balances": [{"currency": currency, **amounts}
                                             for currency, amounts in _summarize_amounts(entries).items()]}
                for customer_id, entries in grouped.items()}

    def reconcile_usage(self, customer_id: str, account_id: str | None = None) -> None:
        """Retry missed ledger writes from the durable AI usage event log."""
        account_id = account_id or (self.account_resolver(customer_id) if self.account_resolver else None) or customer_id
        with self._connection() as db:
            rows = db.execute("""SELECT event_id, category, provider_id, model_id, metric, quantity, customer_quantity,
                customer_unit, customer_rate, currency FROM ai_usage_events WHERE customer_id = ?
                AND customer_rate IS NOT NULL AND quantity > 0 AND NOT EXISTS (
                    SELECT 1 FROM workspace_credit_ledger ledger
                    WHERE ledger.customer_id = ?
                      AND ledger.idempotency_key = 'usage:' || ai_usage_events.event_id
                )""", (customer_id, account_id)).fetchall()
        if rows:
            self.charge_usage(account_id, [dict(row) for row in rows])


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
