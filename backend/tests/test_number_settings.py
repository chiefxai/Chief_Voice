import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from voice_platform.capacity import CallCapacity, CarrierAccount
from voice_platform.directory import Account, Customer, Directory, NumberBinding
from voice_platform.number_settings import NumberSettings
from voice_platform.providers import PROVIDERS, runtime_provider
from voice_platform.telephony_providers import TELEPHONY_PROVIDERS, TelephonyProvider, register_telephony_provider


class NumberSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "calls.sqlite3")
        self.customer = Customer("customer", 10)
        self.account = Account(CarrierAccount("vobiz", "account", 8), "customer", "")
        self.default = NumberBinding("default", self.customer, self.account, None, 1)
        self.directory = Directory([self.customer], [self.account], [self.default])
        self.settings = NumberSettings(self.path)

    def test_add_edit_restore_and_duplicate(self):
        first = self.settings.save(self.directory, "customer", "account", "+14155550100", 3, "unlimited")
        self.assertEqual(first.number_id, "default")
        self.directory.numbers[first.number_id] = first
        second = self.settings.save(self.directory, "customer", "account", "+14155550101", "unlimited", 4)
        self.directory.numbers[second.number_id] = second
        with self.assertRaises(ValueError):
            self.settings.save(self.directory, "customer", "account", "+14155550101", 2, 2)
        restored = Directory([self.customer], [self.account], [self.default])
        self.settings.restore(restored)
        self.assertEqual(restored.numbers[second.number_id].route_limit, 4)
        self.assertEqual(restored.inbound(self.account, "+14155550101").number_id, second.number_id)

    def test_limit_change_keeps_pending_route_identity(self):
        route = replace(self.default, number="+14155550100", limit=3).route("hf")
        capacity = CallCapacity(10, {"hf": 10})
        self.assertIsNone(capacity.reserve("call", route))
        self.assertTrue(capacity.activate("call", replace(route, number_limit=0)))
        self.assertEqual(capacity.reserve("next", replace(route, number_limit=0)), "number")

    def test_direction_and_channels_restore(self):
        binding = self.settings.save(self.directory, "customer", "account", "+14155550100", 4, "unlimited",
                                     direction="outbound")
        restored = Directory([self.customer], [self.account], [self.default])
        self.settings.restore(restored)
        self.assertEqual(restored.numbers[binding.number_id].direction, "outbound")
        self.assertEqual(restored.numbers[binding.number_id].limit, 4)
        self.assertIsNone(restored.inbound(self.account, "+14155550100"))

    def test_runtime_registry_rejects_telephony_provider(self):
        self.assertEqual(runtime_provider("huggingface").kind, "core_engine")
        with self.assertRaises(ValueError):
            runtime_provider("vobiz")

    def test_number_settings_accept_registered_provider(self):
        provider = TelephonyProvider("example", "Example", ("websocket",), False)
        account = Account(CarrierAccount("example", "second", 5), "customer", "")
        directory = Directory([self.customer], [account], [])
        with patch.dict(PROVIDERS), patch.dict(TELEPHONY_PROVIDERS):
            register_telephony_provider(provider)
            self.assertEqual(PROVIDERS["example"].kind, "telephony")
            binding = self.settings.save(directory, "customer", "second", "+14155550102", 2, "unlimited")
        self.assertEqual(binding.account.capacity.provider, "example")


if __name__ == "__main__":
    unittest.main()
