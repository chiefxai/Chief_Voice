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
from .platform_models import PlatformModelCatalogStore
from .pricing_units import (
    customer_unit_options, customer_units_per_provider_unit, default_customer_unit, normalize_customer_unit,
)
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
        self.models = PlatformModelCatalogStore(path)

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
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1), currency TEXT NOT NULL DEFAULT 'USD',
                    ai_customer_price_per_minute TEXT
                );
                CREATE TABLE IF NOT EXISTS platform_provider_rates (
                    category TEXT NOT NULL, provider_id TEXT NOT NULL, metric TEXT NOT NULL,
                    provider_cost TEXT, customer_price TEXT,
                    first_pulse_seconds INTEGER, incremental_pulse_seconds INTEGER,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(category, provider_id, metric)
                );
                CREATE TABLE IF NOT EXISTS platform_model_rates (
                    category TEXT NOT NULL, provider_id TEXT NOT NULL, model_id TEXT NOT NULL,
                    metric TEXT NOT NULL, provider_cost TEXT, customer_unit TEXT, customer_price TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(category, provider_id, model_id, metric)
                );
                INSERT INTO platform_pricing_meta (singleton, currency) VALUES (1, 'USD')
                ON CONFLICT (singleton) DO NOTHING;
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(platform_provider_rates)")}
            if "first_pulse_seconds" not in columns:
                db.execute("ALTER TABLE platform_provider_rates ADD COLUMN first_pulse_seconds INTEGER")
            if "incremental_pulse_seconds" not in columns:
                db.execute("ALTER TABLE platform_provider_rates ADD COLUMN incremental_pulse_seconds INTEGER")
            meta_columns = {row["name"] for row in db.execute("PRAGMA table_info(platform_pricing_meta)")}
            if "ai_customer_price_per_minute" not in meta_columns:
                db.execute("ALTER TABLE platform_pricing_meta ADD COLUMN ai_customer_price_per_minute TEXT")
            model_rate_columns = {row["name"] for row in db.execute("PRAGMA table_info(platform_model_rates)")}
            if "customer_unit" not in model_rate_columns:
                db.execute("ALTER TABLE platform_model_rates ADD COLUMN customer_unit TEXT")

    def get(self) -> dict:
        with self._connection() as db:
            meta = db.execute("SELECT currency FROM platform_pricing_meta WHERE singleton = 1").fetchone()
            saved = {(row["category"], row["provider_id"], row["metric"]): dict(row)
                     for row in db.execute("SELECT * FROM platform_provider_rates")}
            model_saved = {(row["category"], row["provider_id"], row["model_id"], row["metric"]): dict(row)
                           for row in db.execute("SELECT * FROM platform_model_rates")}
        entries = []
        models = self.models.catalog()
        for provider in provider_catalog():
            category = provider["category"]
            if category != "telephony":
                detail = next((item for item in models.get(category, []) if item["id"] == provider["provider_id"]), {})
                for model_id in detail.get("models", []):
                    for metric, metric_label in METRICS[category]:
                        row = model_saved.get((category, provider["provider_id"], model_id, metric),
                                              saved.get((category, provider["provider_id"], metric), {}))
                        unit = row.get("customer_unit") or default_customer_unit(metric)
                        entries.append({**provider, "model_id": model_id, "metric": metric,
                            "metric_label": metric_label, "provider_cost": row.get("provider_cost"),
                            "customer_unit": unit,
                            "customer_unit_options": customer_unit_options(metric),
                            "customer_units_per_provider_unit": (
                                float(scale) if (scale := customer_units_per_provider_unit(metric, unit)) is not None
                                else None),
                            "customer_price": row.get("customer_price"), "first_pulse_seconds": None,
                            "incremental_pulse_seconds": None, "updated_at": row.get("updated_at")})
                continue
            for metric, metric_label in METRICS[category]:
                row = saved.get((category, provider["provider_id"], metric), {})
                entries.append({**provider, "model_id": None, "metric": metric, "metric_label": metric_label,
                                "provider_cost": row.get("provider_cost"),
                                "customer_unit": None, "customer_unit_options": [],
                                "customer_units_per_provider_unit": 1,
                                "customer_price": row.get("customer_price"),
                                "first_pulse_seconds": (row.get("first_pulse_seconds") or 60)
                                if category == "telephony" else None,
                                "incremental_pulse_seconds": (row.get("incremental_pulse_seconds") or 60)
                                if category == "telephony" else None,
                                "updated_at": row.get("updated_at")})
        return {"currency": meta["currency"] if meta else "USD", "rates": entries}

    def save(self, currency: str, rates: list[dict]) -> dict:
        currency = currency.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("Currency must be a three-letter ISO code")
        model_catalog = self.models.catalog()
        allowed = {(provider["category"], provider["provider_id"], None, metric)
                   for provider in provider_catalog() if provider["category"] == "telephony"
                   for metric, _ in METRICS[provider["category"]]}
        allowed.update((stage, provider["id"], model_id, metric)
                       for stage in ("stt", "tts", "llm") for provider in model_catalog.get(stage, [])
                       for model_id in provider.get("models", []) for metric, _ in METRICS[stage])
        if len(rates) > len(allowed):
            raise ValueError("Too many provider rate entries")
        normalized_provider: list[tuple[str, str, str, str | None, str | None, int | None, int | None]] = []
        normalized_models: list[tuple[str, str, str, str, str | None, str | None, str]] = []
        seen: set[tuple[str, str, str | None, str]] = set()
        for entry in rates:
            key = (entry.get("category"), entry.get("provider_id"), entry.get("model_id"), entry.get("metric"))
            if key not in allowed or key in seen:
                raise ValueError("Provider rate entries must match unique catalog items")
            cost = _amount(entry.get("provider_cost"))
            price = _amount(entry.get("customer_price"))
            first = entry.get("first_pulse_seconds")
            incremental = entry.get("incremental_pulse_seconds")
            if key[0] == "telephony":
                if first is None and incremental is None:
                    first, incremental = 60, 60
                if (type(first) is not int or type(incremental) is not int
                        or not 1 <= first <= 3600 or not 1 <= incremental <= 3600):
                    raise ValueError("Telephony first and incremental pulses must be integers from 1 to 3600 seconds")
            else:
                first = incremental = None
            if key[0] == "telephony":
                if entry.get("customer_unit") not in (None, ""):
                    raise ValueError("Customer usage units can only be configured for AI model rates")
                normalized_provider.append((key[0], key[1], key[3], cost, price, first, incremental))
            else:
                unit = normalize_customer_unit(key[3], entry.get("customer_unit"))
                normalized_models.append((key[0], key[1], key[2], key[3], cost, price, unit))
            seen.add(key)
        updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with self._connection() as db:
            db.execute("UPDATE platform_pricing_meta SET currency = ? WHERE singleton = 1", (currency,))
            db.execute("DELETE FROM platform_provider_rates")
            db.execute("DELETE FROM platform_model_rates")
            db.executemany("""INSERT INTO platform_provider_rates
                (category, provider_id, metric, provider_cost, customer_price,
                 first_pulse_seconds, incremental_pulse_seconds, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [(*entry, updated_at) for entry in normalized_provider])
            db.executemany("""INSERT INTO platform_model_rates
                (category, provider_id, model_id, metric, provider_cost, customer_price, customer_unit, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [(category, provider, model, metric, cost, price, unit, updated_at)
                 for category, provider, model, metric, cost, price, unit in normalized_models])
        return self.get()
