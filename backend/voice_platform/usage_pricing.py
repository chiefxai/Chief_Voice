"""Workspace-configured phone usage rates used for clearly labelled estimates."""

from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from typing import Iterator


def _rate(value: object) -> str | None:
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Rates must be valid decimal amounts") from exc
    if not amount.is_finite() or amount < 0 or amount > Decimal("1000000"):
        raise ValueError("Rates must be between 0 and 1,000,000 per minute")
    return format(amount.normalize(), "f")


class UsagePricingStore:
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
                CREATE TABLE IF NOT EXISTS usage_pricing (
                    customer_id TEXT PRIMARY KEY,
                    currency TEXT NOT NULL DEFAULT 'USD'
                );
                CREATE TABLE IF NOT EXISTS telephony_usage_rates (
                    customer_id TEXT NOT NULL,
                    number_id TEXT NOT NULL,
                    inbound_per_minute TEXT,
                    outbound_per_minute TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(customer_id, number_id)
                );
            """)

    def get(self, customer_id: str) -> dict:
        with self._connection() as db:
            row = db.execute("SELECT currency FROM usage_pricing WHERE customer_id = ?", (customer_id,)).fetchone()
            rates = db.execute("""
                SELECT number_id, inbound_per_minute, outbound_per_minute, updated_at
                FROM telephony_usage_rates WHERE customer_id = ? ORDER BY number_id
            """, (customer_id,)).fetchall()
            return {"currency": row["currency"] if row else "USD", "rates": [dict(rate) for rate in rates]}

    def get_page(self, customer_id: str, limit: int, offset: int) -> tuple[dict, int]:
        with self._connection() as db:
            row = db.execute("SELECT currency FROM usage_pricing WHERE customer_id = ?", (customer_id,)).fetchone()
            total = int(db.execute("SELECT COUNT(*) FROM telephony_usage_rates WHERE customer_id = ?",
                                   (customer_id,)).fetchone()[0])
            rates = db.execute("""SELECT number_id, inbound_per_minute, outbound_per_minute, updated_at
                FROM telephony_usage_rates WHERE customer_id = ? ORDER BY number_id LIMIT ? OFFSET ?""",
                               (customer_id, limit, offset)).fetchall()
        return {"currency": row["currency"] if row else "USD", "rates": [dict(rate) for rate in rates]}, total

    def save(self, customer_id: str, currency: str, rates: list[dict]) -> dict:
        currency = currency.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("Currency must be a three-letter ISO code")
        if len(rates) > 500:
            raise ValueError("Configure rates for up to 500 phone numbers")
        normalized: list[tuple[str, str | None, str | None]] = []
        seen: set[str] = set()
        for entry in rates:
            number_id = entry.get("number_id")
            if not isinstance(number_id, str) or not number_id.strip() or number_id in seen:
                raise ValueError("Phone number rate entries must have unique number IDs")
            inbound = _rate(entry.get("inbound_per_minute"))
            outbound = _rate(entry.get("outbound_per_minute"))
            if inbound is not None or outbound is not None:
                normalized.append((number_id, inbound, outbound))
            seen.add(number_id)
        from datetime import datetime, timezone
        updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with self._connection() as db:
            db.execute("INSERT INTO usage_pricing (customer_id, currency) VALUES (?, ?) "
                       "ON CONFLICT(customer_id) DO UPDATE SET currency=excluded.currency", (customer_id, currency))
            db.execute("DELETE FROM telephony_usage_rates WHERE customer_id = ?", (customer_id,))
            db.executemany("""
                INSERT INTO telephony_usage_rates (customer_id, number_id, inbound_per_minute,
                    outbound_per_minute, updated_at) VALUES (?, ?, ?, ?, ?)
            """, [(customer_id, number_id, inbound, outbound, updated_at)
                  for number_id, inbound, outbound in normalized])
        return self.get(customer_id)

    def delete_numbers(self, customer_id: str, number_ids: list[str]) -> None:
        if not number_ids:
            return
        with self._connection() as db:
            db.executemany("DELETE FROM telephony_usage_rates WHERE customer_id=? AND number_id=?",
                           [(customer_id, number_id) for number_id in number_ids])
