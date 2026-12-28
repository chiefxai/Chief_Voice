import tempfile
import unittest
from pathlib import Path

from voice_platform.agents import AgentStore
from voice_platform.platform_models import PlatformModelCatalogStore
from voice_platform.platform_pricing import PlatformPricingStore


class PlatformPricingTests(unittest.TestCase):
    def test_get_includes_ai_minute_price_from_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calls.sqlite3")
            AgentStore(path).initialize()
            PlatformModelCatalogStore(path).initialize()
            store = PlatformPricingStore(path)
            store.initialize()

            self.assertIsNone(store.get()["ai_customer_price_per_minute"])
            saved = store.save("USD", [], "2.50")

            self.assertEqual(saved["ai_customer_price_per_minute"], "2.5")


if __name__ == "__main__":
    unittest.main()
