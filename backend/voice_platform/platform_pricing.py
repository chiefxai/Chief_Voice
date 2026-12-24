"""Platform-wide provider cost and customer price catalog."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from typing import Iterator

from .stage_providers import stage_catalog
from .telephony_providers import TELEPHONY_PROVIDERS


METRICS: dict[str, tuple[tuple[str, str], ...]] = {
    "telephony": (("inbound_minute", "Inbound minute"), ("outbound_minute", "Outbound minute")),
    "stt": (("audio_minute", "Audio minute"),),
    "tts": (("characters_1000", "1,000 characters"),),
    "llm": (("input_tokens_1m", "1M input tokens"), ("output_tokens_1m", "1M output tokens")),
}


def provider_catalog() -> list[dict[str, str]]:
    providers = [{"category": "telephony", "provider_id": item.id, "provider_label": item.label}
                 for item in TELEPHONY_PROVIDERS.values()]
    for category, stage_providers in stage_catalog().items():
        providers.extend({"category": category, "provider_id": item["id"], "provider_label": item["label"]}
                         for item in stage_providers)
    return providers


def _amount(value: object) -> str | None:
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Prices must be valid decimal amounts") from exc
    if not amount.is_finite() or amount < 0 or amount > Decimal("1000000000"):
        raise ValueError("Prices must be between 0 and 1,000,000,000")
    return format(amount.normalize(), "f")


class PlatformPricingStore:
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
                CREATE TABLE IF NOT EXISTS platform_pricing_meta (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1), currency TEXT NOT NULL DEFAULT 'USD'
                );
                CREATE TABLE IF NOT EXISTS platform_provider_rates (
                    category TEXT NOT NULL, provider_id TEXT NOT NULL, metric TEXT NOT NULL,
                    provider_cost TEXT, customer_price TEXT, updated_at TEXT NOT NULL,
                    PRIMARY KEY(category, provider_id, metric)
                );
                INSERT INTO platform_pricing_meta (singleton, currency) VALUES (1, 'USD')
                ON CONFLICT (singleton) DO NOTHING;
            """)

    def get(self) -> dict:
        with self._connection() as db:
            meta = db.execute("SELECT currency FROM platform_pricing_meta WHERE singleton = 1").fetchone()
            saved = {(row["category"], row["provider_id"], row["metric"]): dict(row)
                     for row in db.execute("SELECT * FROM platform_provider_rates")}
        entries = []
        for provider in provider_catalog():
            category = provider["category"]
            for metric, metric_label in METRICS[category]:
                row = saved.get((category, provider["provider_id"], metric), {})
                entries.append({**provider, "metric": metric, "metric_label": metric_label,
                                "provider_cost": row.get("provider_cost"),
                                "customer_price": row.get("customer_price"),
                                "updated_at": row.get("updated_at")})
        return {"currency": meta["currency"] if meta else "USD", "rates": entries}

    def save(self, currency: str, rates: list[dict]) -> dict:
        currency = currency.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("Currency must be a three-letter ISO code")
        allowed = {(provider["category"], provider["provider_id"], metric)
                   for provider in provider_catalog() for metric, _ in METRICS[provider["category"]]}
        if len(rates) > len(allowed):
            raise ValueError("Too many provider rate entries")
        normalized: list[tuple[str, str, str, str | None, str | None]] = []
        seen: set[tuple[str, str, str]] = set()
        for entry in rates:
            key = (entry.get("category"), entry.get("provider_id"), entry.get("metric"))
            if key not in allowed or key in seen:
                raise ValueError("Provider rate entries must match unique catalog items")
            cost = _amount(entry.get("provider_cost"))
            price = _amount(entry.get("customer_price"))
            if cost is not None or price is not None:
                normalized.append((*key, cost, price))
            seen.add(key)
        updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with self._connection() as db:
            db.execute("UPDATE platform_pricing_meta SET currency = ? WHERE singleton = 1", (currency,))
            db.execute("DELETE FROM platform_provider_rates")
            db.executemany("""INSERT INTO platform_provider_rates
                (category, provider_id, metric, provider_cost, customer_price, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                [(*entry, updated_at) for entry in normalized])
        return self.get()
