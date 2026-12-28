"""Persistent, customer-scoped phone number settings for configured carriers."""

from contextlib import closing
import json
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from uuid import uuid4

from .directory import Directory, NumberBinding, phone_number, plan_limit
from .telephony_providers import get_telephony_provider


def number_limit(value: object):
    result = plan_limit(value)
    if result == "unknown":
        raise ValueError("Choose a nonnegative limit or unlimited")
    return result


class NumberSettings:
    def __init__(self, path: str):
        self.path = path
        with closing(db_connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS number_settings (
                id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, account_id TEXT NOT NULL,
                number TEXT NOT NULL, concurrency TEXT NOT NULL, route_concurrency TEXT NOT NULL,
                UNIQUE(account_id, number)
            )""")
            if "direction" not in {row[1] for row in db.execute("PRAGMA table_info(number_settings)")}:
                db.execute("ALTER TABLE number_settings ADD COLUMN direction TEXT NOT NULL DEFAULT 'both'")

    def restore(self, directory: Directory) -> None:
        with closing(db_connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            for row in db.execute("SELECT * FROM number_settings"):
                customer = directory.customers[row["customer_id"]]
                account = directory.accounts[row["account_id"]]
                existing = directory.numbers.get(row["id"])
                if existing and (existing.customer != customer or existing.account != account
                                 or existing.number not in (None, row["number"])):
                    raise ValueError("Stored phone number conflicts with deployment configuration")
                directory.numbers[row["id"]] = NumberBinding(
                    row["id"], customer, account, row["number"],
                    number_limit(json.loads(row["concurrency"])),
                    number_limit(json.loads(row["route_concurrency"])), row["direction"],
                )
        self.validate(directory)

    @staticmethod
    def validate(directory: Directory) -> None:
        Directory(list(directory.customers.values()), list(directory.accounts.values()),
                  list(directory.numbers.values()))

    def delete_account(self, customer_id: str, account_id: str) -> list[str]:
        """Remove persisted number settings owned by a deleted customer account."""
        with closing(db_connect(self.path, timeout=5)) as db, db:
            rows = db.execute("SELECT id FROM number_settings WHERE customer_id=? AND account_id=?",
                              (customer_id, account_id)).fetchall()
            db.execute("DELETE FROM number_settings WHERE customer_id=? AND account_id=?",
                       (customer_id, account_id))
        return [row[0] for row in rows]

    def delete_numbers(self, customer_id: str, number_ids: list[str]) -> list[str]:
        """Remove inventory entries that the carrier no longer owns."""
        if not number_ids:
            return []
        with closing(db_connect(self.path, timeout=5)) as db, db:
            rows = db.execute(
                f"SELECT id FROM number_settings WHERE customer_id=? AND id IN ({','.join('?' for _ in number_ids)})",
                (customer_id, *number_ids),
            ).fetchall()
            db.execute(
                f"DELETE FROM number_settings WHERE customer_id=? AND id IN ({','.join('?' for _ in number_ids)})",
                (customer_id, *number_ids),
            )
        return [row[0] for row in rows]

    def save(self, directory: Directory, customer_id: str, account_id: str, number: str,
             concurrency: object, route_concurrency: object, number_id: str | None = None,
             direction: str | None = None) -> NumberBinding:
        customer = directory.customers[customer_id]
        account = directory.accounts.get(account_id)
        if account is None or account.owner_customer_id not in (None, customer_id):
            raise LookupError("Carrier account unavailable")
        if get_telephony_provider(account.capacity.provider) is None:
            raise ValueError("This carrier is not available yet")
        normalized = phone_number(number)
        limit, route_limit = number_limit(concurrency), number_limit(route_concurrency)
        existing = directory.numbers.get(number_id) if number_id else None
        direction = direction or (existing.direction if existing else "both")
        if direction not in ("inbound", "outbound", "both"):
            raise ValueError("Choose inbound, outbound, or both")
        if number_id and (existing is None or existing.customer.customer_id != customer_id):
            raise LookupError("Phone number unavailable")
        if existing and (existing.account != account or existing.number not in (None, normalized)):
            raise ValueError("Existing number and carrier cannot be changed")
        # Adopt the legacy unassigned number slot when adding the first number.
        if not existing:
            existing = next((b for b in directory.numbers.values()
                             if b.customer == customer and b.account == account and b.number is None), None)
        number_id = existing.number_id if existing else str(uuid4())
        if any(b.account == account and b.number == normalized and b.number_id != number_id
               for b in directory.numbers.values()):
            raise ValueError("This number is already assigned to the carrier account")
        binding = NumberBinding(number_id, customer, account, normalized, limit, route_limit, direction)
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("""INSERT INTO number_settings
                (id, customer_id, account_id, number, concurrency, route_concurrency, direction) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET number=excluded.number,
                concurrency=excluded.concurrency, route_concurrency=excluded.route_concurrency, direction=excluded.direction""",
                       (number_id, customer_id, account_id, normalized, json.dumps(limit), json.dumps(route_limit), direction))
        return binding
