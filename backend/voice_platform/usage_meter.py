"""Per-call AI stage usage and pricing snapshots."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import math
from pathlib import Path
import sqlite3
from uuid import uuid4

from .database import connect as db_connect, database_location, ensure_database_parent
from .pricing_units import customer_units_per_call_second, customer_units_per_provider_unit, is_call_time_unit


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _cost(quantity: float, metric: str, rate: str | None, customer_unit: str | None = None,
          customer_quantity: float | None = None) -> float | None:
    if rate is None:
        return None
    try:
        amount = float(rate)
    except (TypeError, ValueError):
        return None
    try:
        if is_call_time_unit(customer_unit):
            if customer_quantity is None:
                return None
            scale = float(customer_units_per_call_second(customer_unit))
            quantity = customer_quantity
        else:
            scale = float(customer_units_per_provider_unit(metric, customer_unit))
    except ValueError:
        return None
    return quantity * amount * scale


class UsageMeterStore:
    """Persist stage quantities and the provider/customer rates used at call time."""

    def __init__(self, path: str | Path, credit_ledger=None) -> None:
        self.path = database_location(path)
        self.credit_ledger = credit_ledger
        self.credit_account_resolver = None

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
                CREATE TABLE IF NOT EXISTS ai_usage_events (
                    event_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    category TEXT NOT NULL CHECK(category IN ('stt', 'tts', 'llm')),
                    provider_id TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    metric TEXT NOT NULL,
                    quantity REAL NOT NULL CHECK(quantity >= 0),
                    customer_quantity REAL CHECK(customer_quantity IS NULL OR customer_quantity >= 0),
                    provider_rate TEXT,
                    customer_unit TEXT,
                    customer_rate TEXT,
                    currency TEXT NOT NULL,
                    occurred_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ai_usage_events_session
                    ON ai_usage_events(customer_id, session_id, occurred_at);
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(ai_usage_events)")}
            if "customer_quantity" not in columns:
                db.execute("ALTER TABLE ai_usage_events ADD COLUMN customer_quantity REAL")
            if "customer_unit" not in columns:
                db.execute("ALTER TABLE ai_usage_events ADD COLUMN customer_unit TEXT")

    def record_many(self, customer_id: str, session_id: str, entries: list[dict]) -> None:
        if not entries:
            return
        rows = []
        credit_rows = []
        for entry in entries:
            category = entry.get("category")
            provider_id = entry.get("provider_id")
            model_id = entry.get("model_id")
            metric = entry.get("metric")
            quantity = entry.get("quantity")
            customer_quantity = entry.get("customer_quantity")
            currency = entry.get("currency") or "USD"
            if (category not in {"stt", "tts", "llm"} or not isinstance(provider_id, str)
                    or not isinstance(model_id, str) or not isinstance(metric, str)
                    or isinstance(quantity, bool) or not isinstance(quantity, (int, float))
                    or not math.isfinite(quantity) or quantity < 0 or not isinstance(currency, str)
                    or (customer_quantity is not None and (isinstance(customer_quantity, bool)
                        or not isinstance(customer_quantity, (int, float)) or not math.isfinite(customer_quantity)
                        or customer_quantity < 0))):
                continue
            event_id = str(entry.get("event_id") or uuid4())
            rows.append((event_id, customer_id, session_id, category, provider_id, model_id,
                         metric, float(quantity), (float(customer_quantity) if customer_quantity is not None else None),
                         entry.get("provider_rate"), entry.get("customer_unit"),
                         entry.get("customer_rate"),
                         currency, _timestamp()))
            credit_rows.append({**entry, "event_id": event_id})
        if not rows:
            return
        with self._connection() as db:
            db.executemany("""
                INSERT INTO ai_usage_events
                    (event_id, customer_id, session_id, category, provider_id, model_id, metric,
                     quantity, customer_quantity, provider_rate, customer_unit, customer_rate, currency, occurred_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (event_id) DO NOTHING
            """, rows)
        if self.credit_ledger is not None:
            account_id = self.credit_account_resolver(customer_id) if self.credit_account_resolver else None
            self.credit_ledger.charge_usage(account_id or customer_id, credit_rows)

    def active_call_seconds(self, customer_id: str, session_id: str) -> float:
        with self._connection() as db:
            try:
                row = db.execute("""SELECT media_connected_at, media_closed_at FROM calls
                    WHERE customer_id = ? AND session_id = ?""", (customer_id, session_id)).fetchone()
            except sqlite3.OperationalError:
                return 0.0
        if not row or not row["media_connected_at"] or not row["media_closed_at"]:
            return 0.0
        try:
            started = datetime.fromisoformat(row["media_connected_at"])
            ended = datetime.fromisoformat(row["media_closed_at"])
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, (ended - started).total_seconds())

    def get_session(self, customer_id: str, session_id: str) -> dict:
        with self._connection() as db:
            rows = db.execute("""
                SELECT category, provider_id, model_id, metric, quantity, provider_rate,
                       customer_quantity, customer_unit, customer_rate, currency
                FROM ai_usage_events
                WHERE customer_id = ? AND session_id = ?
                ORDER BY occurred_at, event_id
            """, (customer_id, session_id)).fetchall()
        if not rows:
            return {
                "stt": {"audio_seconds": 0, "provider_cost": None, "customer_price": None},
                "tts": {"characters": 0, "provider_cost": None, "customer_price": None},
                "llm": {"input_tokens": 0, "output_tokens": 0, "provider_cost": None, "customer_price": None},
                "provider_cost": None, "customer_price": None, "currency": "USD",
                "provider_cost_complete": False, "customer_price_complete": False, "breakdown": [],
            }

        grouped: dict[tuple, dict] = {}
        currencies = {str(row["currency"] or "USD") for row in rows}
        currency = str(rows[0]["currency"] or "USD")
        for row in rows:
            key = (row["category"], row["provider_id"], row["model_id"], row["metric"],
                   row["provider_rate"], row["customer_quantity"], row["customer_unit"],
                   row["customer_rate"], row["currency"])
            group = grouped.setdefault(key, {
                "category": row["category"], "provider_id": row["provider_id"],
                "model_id": row["model_id"], "metric": row["metric"], "quantity": 0.0,
                "provider_rate": row["provider_rate"], "customer_rate": row["customer_rate"],
                "customer_quantity": 0.0 if row["customer_quantity"] is not None else None,
                "customer_unit": row["customer_unit"],
                "currency": row["currency"],
            })
            group["quantity"] += float(row["quantity"])
            if group["customer_quantity"] is not None:
                group["customer_quantity"] += float(row["customer_quantity"] or 0)

        breakdown = []
        for group in grouped.values():
            metric = group["metric"]
            quantity = group["quantity"]
            breakdown.append({
                "category": group["category"], "provider_id": group["provider_id"],
                "model_id": group["model_id"], "metric": metric, "quantity": quantity,
                "customer_quantity": group["customer_quantity"],
                "currency": group["currency"],
                "provider_cost": _cost(quantity, metric, group["provider_rate"]),
                "customer_unit": group["customer_unit"],
                "customer_price": _cost(quantity, metric, group["customer_rate"], group["customer_unit"],
                                         group["customer_quantity"]),
            })

        def stage_summary(category: str) -> dict:
            entries = [entry for entry in breakdown if entry["category"] == category]
            provider_cost = sum(entry["provider_cost"] or 0 for entry in entries)
            customer_price = sum(entry["customer_price"] or 0 for entry in entries)
            same_currency = len({entry["currency"] for entry in entries}) == 1
            provider_complete = bool(entries) and same_currency and all(entry["provider_cost"] is not None for entry in entries)
            customer_complete = bool(entries) and same_currency and all(entry["customer_price"] is not None for entry in entries)
            quantity = sum(entry["quantity"] for entry in entries)
            if category == "stt":
                return {"audio_seconds": round(quantity * 60, 3),
                        "provider_cost": provider_cost if provider_complete else None,
                        "customer_price": customer_price if customer_complete else None,
                        "provider_priced": provider_complete, "customer_priced": customer_complete}
            if category == "tts":
                return {"characters": round(quantity * 1000),
                        "provider_cost": provider_cost if provider_complete else None,
                        "customer_price": customer_price if customer_complete else None,
                        "provider_priced": provider_complete, "customer_priced": customer_complete}
            input_tokens = sum(entry["quantity"] for entry in entries if entry["metric"] == "input_tokens_1m")
            output_tokens = sum(entry["quantity"] for entry in entries if entry["metric"] == "output_tokens_1m")
            input_available = any(entry["metric"] == "input_tokens_1m" for entry in entries)
            output_available = any(entry["metric"] == "output_tokens_1m" for entry in entries)
            return {"input_tokens": round(input_tokens) if input_available else None,
                    "output_tokens": round(output_tokens) if output_available else None,
                    "provider_cost": provider_cost if provider_complete else None,
                    "customer_price": customer_price if customer_complete else None,
                    "provider_priced": provider_complete, "customer_priced": customer_complete}

        provider_complete = len(currencies) == 1 and all(entry["provider_cost"] is not None for entry in breakdown)
        customer_complete = len(currencies) == 1 and all(entry["customer_price"] is not None for entry in breakdown)
        return {
            "stt": stage_summary("stt"), "tts": stage_summary("tts"), "llm": stage_summary("llm"),
            "provider_cost": sum(entry["provider_cost"] or 0 for entry in breakdown) if provider_complete else None,
            "customer_price": sum(entry["customer_price"] or 0 for entry in breakdown) if customer_complete else None,
            "currency": currency, "provider_cost_complete": provider_complete,
            "customer_price_complete": customer_complete,
            "usage_missing": any(entry["metric"].endswith("_unavailable") for entry in breakdown),
            "breakdown": breakdown,
        }
