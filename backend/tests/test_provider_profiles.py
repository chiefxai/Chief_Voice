import tempfile
import sqlite3
import unittest
from pathlib import Path

from voice_platform.provider_profiles import ProviderProfiles, provider_catalog


class ProviderProfilesTests(unittest.TestCase):
    def test_catalog_and_profile_lifecycle(self):
        catalog = {(p["kind"], p["id"]): p for p in provider_catalog()}
        self.assertTrue(catalog["telephony", "vobiz"]["available"])
        self.assertIn(("telephony", "piopiy"), catalog)
        self.assertTrue(catalog["web", "websocket"]["available"])
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calls.sqlite3")
            store = ProviderProfiles(path)
            profile = store.add("one", "Phone", "telephony", "vobiz", None)
            web = store.add("one", "Browser", "web", "websocket", None)
            store.add("two", "Other", "web", "websocket", None)
            self.assertEqual(len(ProviderProfiles(path).list("one")), 2)
            self.assertTrue(store.update("one", profile["id"], "Main phone", "account"))
            self.assertEqual(store.list("one")[0]["account_id"], "account")
            self.assertTrue(store.delete("one", web["id"]))
            self.assertEqual(len(store.list("one")), 1)

    def test_account_source_survives_upgrade_and_edit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calls.sqlite3")
            with sqlite3.connect(path) as db:
                db.execute("""CREATE TABLE provider_profiles (
                    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, label TEXT NOT NULL,
                    kind TEXT NOT NULL, provider TEXT NOT NULL, account_id TEXT)""")
                db.execute("INSERT INTO provider_profiles VALUES ('old', 'one', 'Phone', 'telephony', 'vobiz', NULL)")
            store = ProviderProfiles(path)
            self.assertIsNone(store.list("one")[0]["account_source"])
            self.assertTrue(store.update("one", "old", "Phone", None, "customer"))
            self.assertEqual(ProviderProfiles(path).list("one")[0]["account_source"], "customer")
            profile = store.add("one", "Default", "telephony", "vobiz", "platform-id", "platform")
            self.assertEqual(store.list("one")[1]["id"], profile["id"])
            self.assertEqual(store.list("one")[1]["account_source"], "platform")
