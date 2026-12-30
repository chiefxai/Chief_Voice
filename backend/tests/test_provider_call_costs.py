import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from voice_platform.store import CallStore
from voice_platform.telephony_providers import ProviderUsageRecord
from voice_platform.vobiz_details import VobizDetails


class ProviderCallCostTests(unittest.IsolatedAsyncioTestCase):
    def test_external_telephony_cost_visibility_defaults_off_and_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CallStore(Path(directory) / "settings.db")
            store.initialize()
            self.assertFalse(store.get_show_external_telephony_cost("workspace-a"))
            store.set_show_external_telephony_cost("workspace-a", True, "platform")
            self.assertTrue(store.get_show_external_telephony_cost("workspace-a"))

    async def test_vobiz_call_cost_lookup_matches_provider_call_id(self):
        details = VobizDetails("id", "token")
        expected = ProviderUsageRecord("call-1", "outbound", None, None, None, 30, 30, 0.25, "INR")
        details.fetch_usage = AsyncMock(return_value=[expected])

        result = await details.fetch_call_cost("call-1", "2026-12-01", "2026-12-02")

        self.assertEqual(result, expected)
        details.fetch_usage.assert_awaited_once_with("2026-12-01", "2026-12-02")

    async def test_call_store_persists_provider_cost_reconciliation(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CallStore(Path(directory) / "calls.db")
            store.initialize()
            record = store.observe_hangup("vobiz@account", "call-2", 30, 30)

            self.assertTrue(store.update_provider_cost("vobiz@account", "call-2",
                                                       cost=0.25, currency="INR", status="available"))
            saved = store.get(record.session_id)

        self.assertEqual(saved.provider_cost, 0.25)
        self.assertEqual(saved.provider_cost_currency, "INR")
        self.assertEqual(saved.provider_cost_status, "available")


if __name__ == "__main__":
    unittest.main()
