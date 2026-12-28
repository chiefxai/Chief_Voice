import tempfile
import unittest
from pathlib import Path

from voice_platform.agents import AgentStore
from voice_platform.credits import CreditLedgerStore
from voice_platform.platform_models import PlatformModelCatalogStore
from voice_platform.platform_pricing import PlatformPricingStore
from voice_platform.usage_meter import UsageMeterStore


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


if __name__ == "__main__":
    unittest.main()
