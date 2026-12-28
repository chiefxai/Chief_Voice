import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from voice_platform.agents import AgentStore
from voice_platform.credits import CreditLedgerStore
from voice_platform.platform_models import PlatformModelCatalogStore
from voice_platform.platform_pricing import PlatformPricingStore
from voice_platform.usage_meter import UsageMeterStore
from voice_platform.store import CallStore


class PlatformPricingTests(unittest.TestCase):
    def test_model_rates_are_applied_to_actual_usage_units(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calls.sqlite3")
            AgentStore(path).initialize()
            models = PlatformModelCatalogStore(path)
            models.initialize()
            store = PlatformPricingStore(path)
            store.initialize()

            catalog = models.catalog()
            selected = {
                category: next(provider for provider in catalog[category] if provider["models"])
                for category in ("stt", "tts", "llm")
            }
            model_ids = {category: provider["models"][0] for category, provider in selected.items()}
            configured = [
                {"category": "stt", "provider_id": selected["stt"]["id"], "model_id": model_ids["stt"],
                 "metric": "audio_minute", "provider_cost": "0.08", "customer_unit": "second",
                 "customer_price": "0.002"},
                {"category": "tts", "provider_id": selected["tts"]["id"], "model_id": model_ids["tts"],
                 "metric": "characters_1000", "provider_cost": "0.01", "customer_unit": "character",
                 "customer_price": "0.00001"},
                {"category": "llm", "provider_id": selected["llm"]["id"], "model_id": model_ids["llm"],
                 "metric": "input_tokens_1m", "provider_cost": "0.20", "customer_unit": "token",
                 "customer_price": "0.0000004"},
            ]
            saved = store.save("USD", configured)
            rates = {(item["category"], item["provider_id"], item["model_id"], item["metric"]): item
                     for item in saved["rates"]}
            for category, metric, customer_unit, price in (
                ("stt", "audio_minute", "second", "0.002"),
                ("tts", "characters_1000", "character", "0.00001"),
                ("llm", "input_tokens_1m", "token", "0.0000004"),
            ):
                key = (category, selected[category]["id"], model_ids[category], metric)
                self.assertEqual(rates[key]["customer_price"], price)
                self.assertEqual(rates[key]["customer_unit"], customer_unit)

            ledger = CreditLedgerStore(path)
            ledger.initialize()
            meter = UsageMeterStore(path, credit_ledger=ledger)
            meter.initialize()
            meter.record_many("workspace", "session", [
                {"event_id": "stt", "category": "stt", "provider_id": selected["stt"]["id"],
                 "model_id": model_ids["stt"], "metric": "audio_minute", "quantity": 0.5,
                 "provider_rate": "0.08",
                 "customer_unit": "second", "customer_rate": "0.002", "currency": "USD"},
                {"event_id": "tts", "category": "tts", "provider_id": selected["tts"]["id"],
                 "model_id": model_ids["tts"], "metric": "characters_1000", "quantity": 2,
                 "provider_rate": "0.01",
                 "customer_unit": "character", "customer_rate": "0.00001", "currency": "USD"},
                {"event_id": "llm", "category": "llm", "provider_id": selected["llm"]["id"],
                 "model_id": model_ids["llm"], "metric": "input_tokens_1m", "quantity": 250_000,
                 "provider_rate": "0.20",
                 "customer_unit": "token", "customer_rate": "0.0000004", "currency": "USD"},
            ])
            summary = ledger.summary("workspace")
            self.assertAlmostEqual(summary["balances"][0]["used"], 0.18)

            session = meter.get_session("workspace", "session")
            self.assertAlmostEqual(session["customer_price"], 0.18)
            self.assertAlmostEqual(session["provider_cost"], 0.11)
            self.assertEqual({item["customer_unit"] for item in session["breakdown"]},
                             {"second", "character", "token"})

    def test_customer_units_are_validated_for_each_ai_metric(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calls.sqlite3")
            AgentStore(path).initialize()
            models = PlatformModelCatalogStore(path)
            models.initialize()
            store = PlatformPricingStore(path)
            store.initialize()
            provider = next(item for item in models.catalog()["stt"] if item["models"])
            with self.assertRaisesRegex(ValueError, "valid customer usage unit"):
                store.save("USD", [{"category": "stt", "provider_id": provider["id"],
                    "model_id": provider["models"][0], "metric": "audio_minute",
                    "customer_unit": "character", "customer_price": "1"}])

    def test_active_call_time_customer_rates_are_independent_of_provider_usage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calls.sqlite3")
            AgentStore(path).initialize()
            CallStore(path).initialize()
            models = PlatformModelCatalogStore(path)
            models.initialize()
            pricing = PlatformPricingStore(path)
            pricing.initialize()
            selected = {
                category: next(provider for provider in models.catalog()[category] if provider["models"])
                for category in ("stt", "tts", "llm")
            }
            metric_rows = [
                ("stt", "audio_minute", selected["stt"]["id"], selected["stt"]["models"][0], "0.08", "0.5", 2),
                ("tts", "characters_1000", selected["tts"]["id"], selected["tts"]["models"][0], "0.01", "0.3", 2),
                ("llm", "input_tokens_1m", selected["llm"]["id"], selected["llm"]["models"][0], "0.20", "0.2", 250_000),
                ("llm", "output_tokens_1m", selected["llm"]["id"], selected["llm"]["models"][0], "0.40", "0.3", 100_000),
            ]
            configured = [{"category": category, "metric": metric, "provider_id": provider_id,
                "model_id": model_id, "provider_cost": provider_rate, "customer_unit": "call_minute",
                "customer_price": customer_rate}
                for category, metric, provider_id, model_id, provider_rate, customer_rate, _ in metric_rows]
            saved = pricing.save("INR", configured)
            saved_rows = {(item["category"], item["metric"]): item for item in saved["rates"]
                          if item["category"] in {"stt", "tts", "llm"} and item["customer_price"]}
            self.assertTrue(all(any(option["value"] == "call_minute" for option in item["customer_unit_options"])
                                for item in saved_rows.values()))
            self.assertIsNone(next(item for item in saved_rows.values()
                                   if item["metric"] == "audio_minute")["customer_units_per_provider_unit"])

            start = datetime.now(timezone.utc).replace(microsecond=0)
            end = start + timedelta(seconds=120)
            from voice_platform.database import connect
            with connect(path) as db:
                db.execute("""INSERT INTO calls (session_id, provider, provider_call_id, customer_id,
                    channel, media_connected_at, media_closed_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    ("time-session", "vobiz", "provider-call", "workspace", "telephony",
                     start.isoformat(), end.isoformat()))
            ledger = CreditLedgerStore(path)
            ledger.initialize()
            meter = UsageMeterStore(path, credit_ledger=ledger)
            meter.initialize()
            duration = meter.active_call_seconds("workspace", "time-session")
            self.assertEqual(duration, 120)
            usage = []
            for index, (category, metric, provider_id, model_id, provider_rate, customer_rate, provider_quantity) in enumerate(metric_rows):
                usage.extend([
                    {"event_id": f"provider-{index}", "category": category, "provider_id": provider_id,
                     "model_id": model_id, "metric": metric, "quantity": provider_quantity,
                     "provider_rate": provider_rate, "customer_unit": "call_minute",
                     "customer_rate": customer_rate, "customer_quantity": 0, "currency": "INR"},
                    {"event_id": f"customer-{index}", "category": category, "provider_id": provider_id,
                     "model_id": model_id, "metric": metric, "quantity": 0,
                     "provider_rate": provider_rate, "customer_unit": "call_minute",
                     "customer_rate": customer_rate, "customer_quantity": duration, "currency": "INR"},
                ])
            meter.record_many("workspace", "time-session", usage)
            session = meter.get_session("workspace", "time-session")
            self.assertAlmostEqual(session["customer_price"], 2.6)
            self.assertAlmostEqual(session["provider_cost"], 0.27)
            self.assertAlmostEqual(ledger.summary("workspace")["balances"][0]["used"], 2.6)


if __name__ == "__main__":
    unittest.main()
