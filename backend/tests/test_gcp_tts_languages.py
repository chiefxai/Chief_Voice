import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from voice_platform.agents import AgentStore
from voice_platform.platform_models import PlatformModelCatalogStore


class GoogleChirp3CatalogTests(unittest.TestCase):
    def test_existing_catalog_migrates_chirp3_languages_and_voice_mappings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "voice.sqlite3")
            AgentStore(path).initialize()
            catalog = PlatformModelCatalogStore(path)
            catalog.initialize()

            # Recreate the pre-multilingual catalog rows, then rerun initialization
            # to exercise the one-time upgrade used by existing deployments.
            with sqlite3.connect(path) as db:
                db.execute("DELETE FROM platform_catalog_migrations WHERE migration_id = ?",
                           ("gcp_chirp3_multilingual_languages_v1",))
                db.execute("DELETE FROM platform_stage_model_languages WHERE stage='tts' AND provider_id='gcp'")
                db.execute("""INSERT INTO platform_stage_model_languages
                    (stage, provider_id, model_id, language_code, enabled, created_at, updated_at)
                    VALUES ('tts', 'gcp', 'en-US-Chirp3-HD-Charon', 'en-US', 1, 'old', 'old')""")
                db.execute("""UPDATE platform_tts_model_voices SET languages_json=?
                    WHERE provider_id='gcp' AND model_id='en-US-Chirp3-HD-Charon'""",
                    (json.dumps(["en-US"]),))

            catalog.initialize()
            languages = catalog.language_catalog("tts", "gcp", "en-US-Chirp3-HD-Charon")
            enabled_codes = {item["code"] for item in languages if item["enabled"]}
            self.assertTrue({"ta-IN", "ml-IN", "te-IN", "en-US"}.issubset(enabled_codes))
            voice = catalog.tts_voices("gcp", "en-US-Chirp3-HD-Charon", enabled_only=True)[0]
            self.assertTrue({"ta-IN", "ml-IN", "te-IN"}.issubset(set(voice["languages"])))


if __name__ == "__main__":
    unittest.main()
