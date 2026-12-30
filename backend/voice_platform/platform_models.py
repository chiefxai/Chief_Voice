"""Admin-managed model catalog with safe agent migration when retiring a model."""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Iterator

from .database import connect as db_connect, database_location, ensure_database_parent, table_exists
from .stage_providers import (
    DEFAULT_MODELS, GCP_CHIRP3_LANGUAGE_CODES, STAGES, language_label, stage_catalog,
    stage_model_languages, tts_voice_options,
)
from .telephony_providers import TELEPHONY_PROVIDERS

_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}\Z")
DEFAULT_PROVIDERS = {"stt": "sherpa", "tts": "sarvam", "llm": "sarvam"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class PlatformModelCatalogStore:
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
        providers = stage_catalog()
        with self._connection() as db:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.execute("""CREATE TABLE IF NOT EXISTS platform_provider_defaults (
                stage TEXT PRIMARY KEY,
                provider_id TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS platform_stage_models (
                stage TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                active INTEGER NOT NULL CHECK(active IN (0, 1)),
                is_default INTEGER NOT NULL CHECK(is_default IN (0, 1)),
                replacement_model_id TEXT,
                migrated_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(stage, provider_id, model_id)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS platform_stage_model_languages (
                stage TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                language_code TEXT NOT NULL,
                enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(stage, provider_id, model_id, language_code)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS platform_tts_model_voices (
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                voice_id TEXT NOT NULL,
                label TEXT NOT NULL,
                gender TEXT NOT NULL,
                languages_json TEXT NOT NULL,
                enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(provider_id, model_id, voice_id)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS platform_catalog_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(platform_stage_models)")}
            if "replacement_model_id" not in columns:
                db.execute("ALTER TABLE platform_stage_models ADD COLUMN replacement_model_id TEXT")
            if "migrated_count" not in columns:
                db.execute("ALTER TABLE platform_stage_models ADD COLUMN migrated_count INTEGER NOT NULL DEFAULT 0")
            now = _now()
            default_provider_rows = {row["stage"]: row["provider_id"] for row in db.execute(
                "SELECT stage, provider_id FROM platform_provider_defaults")}
            for stage in (*STAGES, "telephony"):
                available = ([provider["id"] for provider in providers[stage]] if stage in STAGES
                             else list(TELEPHONY_PROVIDERS))
                if not available:
                    continue
                configured = default_provider_rows.get(stage)
                preferred = DEFAULT_PROVIDERS.get(stage, "vobiz")
                selected = configured if configured in available else preferred if preferred in available else available[0]
                db.execute("""INSERT INTO platform_provider_defaults (stage, provider_id, updated_at)
                    VALUES (?, ?, ?) ON CONFLICT(stage) DO UPDATE SET
                    provider_id=excluded.provider_id, updated_at=excluded.updated_at
                    WHERE platform_provider_defaults.provider_id <> excluded.provider_id""",
                    (stage, selected, now))
            for stage, stage_providers in providers.items():
                for provider in stage_providers:
                    for model_id in provider["models"]:
                        is_default = model_id == DEFAULT_MODELS.get(stage, {}).get(provider["id"])
                        db.execute("""INSERT INTO platform_stage_models
                            (stage, provider_id, model_id, active, is_default, created_at, updated_at)
                            VALUES (?, ?, ?, 1, ?, ?, ?) ON CONFLICT (stage, provider_id, model_id) DO NOTHING""",
                            (stage, provider["id"], model_id, int(is_default), now, now))
                        languages = stage_model_languages(stage, provider["id"], model_id) or ()
                        for language in languages:
                            db.execute("""INSERT INTO platform_stage_model_languages
                                (stage, provider_id, model_id, language_code, enabled, created_at, updated_at)
                                VALUES (?, ?, ?, ?, 1, ?, ?) ON CONFLICT DO NOTHING""",
                                (stage, provider["id"], model_id, language, now, now))
                        if stage == "tts":
                            for voice in tts_voice_options(provider["id"], model_id):
                                db.execute("""INSERT INTO platform_tts_model_voices
                                    (provider_id, model_id, voice_id, label, gender, languages_json, enabled, created_at, updated_at)
                                    VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?) ON CONFLICT DO NOTHING""",
                                    (provider["id"], model_id, voice["id"], voice.get("label") or voice["id"],
                                     voice.get("gender") or "unspecified",
                                     json.dumps(voice.get("languages") or [], ensure_ascii=False), now, now))

            migration_id = "gcp_chirp3_multilingual_languages_v1"
            migration_applied = db.execute(
                "SELECT 1 FROM platform_catalog_migrations WHERE migration_id = ?", (migration_id,),
            ).fetchone()
            if not migration_applied:
                for provider in providers["tts"]:
                    if provider["id"] != "gcp":
                        continue
                    for model_id in provider["models"]:
                        if "-Chirp3-HD-" not in model_id:
                            continue
                        for language in GCP_CHIRP3_LANGUAGE_CODES:
                            db.execute("""INSERT INTO platform_stage_model_languages
                                (stage, provider_id, model_id, language_code, enabled, created_at, updated_at)
                                VALUES ('tts', 'gcp', ?, ?, 1, ?, ?) ON CONFLICT DO NOTHING""",
                                (model_id, language, now, now))
                        for voice in tts_voice_options("gcp", model_id):
                            row = db.execute("""SELECT languages_json FROM platform_tts_model_voices
                                WHERE provider_id='gcp' AND model_id=? AND voice_id=?""",
                                (model_id, voice["id"])).fetchone()
                            if row is None:
                                continue
                            current_languages = json.loads(row["languages_json"] or "[]")
                            merged_languages = list(dict.fromkeys([
                                *(item for item in current_languages if isinstance(item, str)),
                                *voice.get("languages", []),
                            ]))
                            db.execute("""UPDATE platform_tts_model_voices SET languages_json=?, updated_at=?
                                WHERE provider_id='gcp' AND model_id=? AND voice_id=?""",
                                (json.dumps(merged_languages, ensure_ascii=False), now, model_id, voice["id"]))
                db.execute("INSERT INTO platform_catalog_migrations (migration_id, applied_at) VALUES (?, ?)",
                           (migration_id, now))

            # Models already configured through post-call environment variables remain
            # available as registered choices when the platform catalog is introduced.
            for provider in providers["llm"]:
                prefix = f"VOICE_POSTCALL_{provider['id'].upper()}_"
                configured = [item.strip() for item in os.getenv(prefix + "MODELS", "").split(",") if item.strip()]
                configured_model = os.getenv(prefix + "MODEL", "").strip()
                generic = [item.strip() for item in os.getenv("VOICE_POSTCALL_MODELS", "").split(",") if item.strip()]
                generic_model = os.getenv("VOICE_POSTCALL_MODEL", "").strip()
                for model_id in dict.fromkeys([*configured, *([configured_model] if configured_model else []),
                                               *generic, *([generic_model] if generic_model else [])]):
                    if _MODEL_ID.fullmatch(model_id):
                        db.execute("""INSERT INTO platform_stage_models
                            (stage, provider_id, model_id, active, is_default, created_at, updated_at)
                            VALUES ('llm', ?, ?, 1, 0, ?, ?) ON CONFLICT (stage, provider_id, model_id) DO NOTHING""",
                            (provider["id"], model_id, now, now))

            # Keep previously configured custom IDs selectable so bootstrapping this catalog
            # cannot break existing workspaces. Admins can then migrate and retire them explicitly.
            if self._table_exists(db, "agent_profiles"):
                for stage in STAGES:
                    provider_column, model_column = f"{stage}_provider", f"{stage}_model"
                    rows = db.execute(f"SELECT DISTINCT {provider_column}, {model_column} FROM agent_profiles")
                    self._seed_existing(db, stage, rows, now)
                rows = db.execute("""SELECT DISTINCT post_call_provider, post_call_model FROM agent_profiles
                    WHERE post_call_model IS NOT NULL AND trim(post_call_model) <> ''""")
                self._seed_existing(db, "llm", rows, now)

    @staticmethod
    def _table_exists(db: sqlite3.Connection, name: str) -> bool:
        return table_exists(db, name)

    @staticmethod
    def _seed_existing(db: sqlite3.Connection, stage: str, rows, now: str) -> None:
        known = {provider["id"] for provider in stage_catalog()[stage]}
        for row in rows:
            provider_id, model_id = row[0], row[1]
            if provider_id not in known or not model_id:
                continue
            db.execute("""INSERT INTO platform_stage_models
                (stage, provider_id, model_id, active, is_default, created_at, updated_at)
                VALUES (?, ?, ?, 1, 0, ?, ?) ON CONFLICT (stage, provider_id, model_id) DO NOTHING""",
                (stage, provider_id, model_id, now, now))

    def catalog(self) -> dict[str, list[dict]]:
        static = stage_catalog()
        with self._connection() as db:
            provider_defaults = {row["stage"]: row["provider_id"] for row in db.execute(
                "SELECT stage, provider_id FROM platform_provider_defaults")}
            saved = {(row["stage"], row["provider_id"]): list(db.execute(
                "SELECT model_id, active, is_default, replacement_model_id, migrated_count FROM platform_stage_models "
                "WHERE stage = ? AND provider_id = ? ORDER BY created_at, model_id",
                (row["stage"], row["provider_id"]),
            )) for row in db.execute("SELECT DISTINCT stage, provider_id FROM platform_stage_models")}
            result: dict[str, list[dict]] = {}
            for stage, providers in static.items():
                result[stage] = []
                for provider in providers:
                    models = saved.get((stage, provider["id"]), [])
                    details = [{"id": model["model_id"], "active": bool(model["active"]),
                                "default": bool(model["is_default"]),
                                "replacement_model_id": model["replacement_model_id"],
                                "migrated_count": int(model["migrated_count"] or 0),
                                "usage_count": self._usage_count(db, stage, provider["id"], model["model_id"])}
                               for model in models]
                    active = [model["id"] for model in details if model["active"]]
                    default_model = next((model["id"] for model in details if model["active"] and model["default"]), "")
                    if not default_model and active:
                        default_model = active[0]
                    result[stage].append({**provider, "models": active, "default_model": default_model,
                                          "default_provider": provider["id"] == provider_defaults.get(stage),
                                          "model_details": details})
        return result

    def default_provider(self, stage: str) -> str:
        if stage not in (*STAGES, "telephony"):
            return ""
        with self._connection() as db:
            row = db.execute("SELECT provider_id FROM platform_provider_defaults WHERE stage = ?", (stage,)).fetchone()
        return str(row["provider_id"]) if row else ""

    def set_default_provider(self, stage: str, provider_id: str) -> str:
        if stage in STAGES:
            available = {provider["id"] for provider in stage_catalog()[stage]}
        elif stage == "telephony":
            available = set(TELEPHONY_PROVIDERS)
        else:
            raise ValueError("Choose STT, TTS, LLM, or telephony")
        if provider_id not in available:
            raise ValueError("Choose an available provider for this category")
        with self._connection() as db:
            db.execute("""INSERT INTO platform_provider_defaults (stage, provider_id, updated_at)
                VALUES (?, ?, ?) ON CONFLICT(stage) DO UPDATE SET
                provider_id=excluded.provider_id, updated_at=excluded.updated_at""",
                (stage, provider_id, _now()))
        return provider_id

    def default_model(self, stage: str, provider_id: str) -> str:
        if stage not in STAGES:
            return ""
        with self._connection() as db:
            row = db.execute("""SELECT model_id FROM platform_stage_models
                WHERE stage = ? AND provider_id = ? AND active = 1 AND is_default = 1""",
                (stage, provider_id)).fetchone()
        return row["model_id"] if row else ""

    def model_languages(self, stage: str, provider_id: str, model_id: str) -> tuple[str, ...]:
        with self._connection() as db:
            rows = db.execute("""SELECT language_code FROM platform_stage_model_languages
                WHERE stage = ? AND provider_id = ? AND model_id = ? AND enabled = 1
                ORDER BY created_at, language_code""", (stage, provider_id, model_id)).fetchall()
        return tuple(row["language_code"] for row in rows)

    def language_catalog(self, stage: str, provider_id: str, model_id: str) -> list[dict]:
        with self._connection() as db:
            rows = db.execute("""SELECT language_code, enabled FROM platform_stage_model_languages
                WHERE stage = ? AND provider_id = ? AND model_id = ?
                ORDER BY created_at, language_code""", (stage, provider_id, model_id)).fetchall()
        return [{"code": row["language_code"], "label": language_label(row["language_code"]),
                 "enabled": bool(row["enabled"])} for row in rows]

    def save_model_languages(self, stage: str, provider_id: str, model_id: str,
                             languages: list[dict]) -> list[dict]:
        if stage not in {"stt", "tts"}:
            raise ValueError("Language capabilities apply to speech models")
        with self._connection() as db:
            model = db.execute("SELECT active FROM platform_stage_models WHERE stage=? AND provider_id=? AND model_id=?",
                               (stage, provider_id, model_id)).fetchone()
            if model is None or not model["active"]:
                raise ValueError("Choose an active registered speech model")
            clean = []
            for item in languages:
                code = str(item.get("code") or "").strip()
                if not re.fullmatch(r"[a-z]{2,3}(?:-[A-Z]{2})?", code):
                    raise ValueError("Use a language code such as ta-IN or en-US")
                clean.append((code, int(bool(item.get("enabled")))))
            if len({code for code, _ in clean}) != len(clean):
                raise ValueError("Language codes must be unique per model")
            now = _now()
            db.execute("DELETE FROM platform_stage_model_languages WHERE stage=? AND provider_id=? AND model_id=?",
                       (stage, provider_id, model_id))
            db.executemany("""INSERT INTO platform_stage_model_languages
                (stage, provider_id, model_id, language_code, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [(stage, provider_id, model_id, code, enabled, now, now) for code, enabled in clean])
        return self.language_catalog(stage, provider_id, model_id)

    def tts_voices(self, provider_id: str, model_id: str, *, enabled_only: bool = False) -> list[dict]:
        enabled_languages = ({item["code"] for item in self.language_catalog("tts", provider_id, model_id)
                             if item["enabled"]} if enabled_only else
                             {item["code"] for item in self.language_catalog("tts", provider_id, model_id)})
        with self._connection() as db:
            rows = db.execute("""SELECT voice_id, label, gender, languages_json, enabled
                FROM platform_tts_model_voices WHERE provider_id=? AND model_id=?
                ORDER BY created_at, voice_id""", (provider_id, model_id)).fetchall()
        result = []
        for row in rows:
            if enabled_only and not row["enabled"]:
                continue
            languages = [code for code in json.loads(row["languages_json"] or "[]") if code in enabled_languages]
            if enabled_only and not languages:
                continue
            result.append({"id": row["voice_id"], "label": row["label"], "name": row["label"],
                           "gender": row["gender"], "languages": languages, "enabled": bool(row["enabled"])})
        return result

    def save_tts_voices(self, provider_id: str, model_id: str, voices: list[dict]) -> list[dict]:
        with self._connection() as db:
            model = db.execute("SELECT active FROM platform_stage_models WHERE stage='tts' AND provider_id=? AND model_id=?",
                               (provider_id, model_id)).fetchone()
        if model is None or not model["active"]:
            raise ValueError("Choose an active registered TTS model")
        if not self.model_languages("tts", provider_id, model_id):
            raise ValueError("Add and enable at least one supported language before configuring voices")
        allowed = {item["code"] for item in self.language_catalog("tts", provider_id, model_id)}
        clean = []
        for voice in voices:
            voice_id, label = str(voice.get("id") or "").strip(), str(voice.get("label") or "").strip()
            gender = str(voice.get("gender") or "unspecified").strip().lower()
            languages = list(dict.fromkeys(str(code).strip() for code in voice.get("languages", []) if str(code).strip()))
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}", voice_id) or not label:
                raise ValueError("Each voice needs a valid ID and display name")
            if gender not in {"male", "female", "neutral", "unspecified"}:
                raise ValueError("Choose male, female, neutral, or unspecified for voice type")
            if not languages or any(code not in allowed for code in languages):
                raise ValueError("Each voice must be linked to supported languages for its model")
            clean.append((voice_id, label, gender, languages, int(bool(voice.get("enabled")))))
        if len({row[0] for row in clean}) != len(clean):
            raise ValueError("Voice IDs must be unique per model")
        now = _now()
        with self._connection() as db:
            db.execute("DELETE FROM platform_tts_model_voices WHERE provider_id=? AND model_id=?", (provider_id, model_id))
            db.executemany("""INSERT INTO platform_tts_model_voices
                (provider_id, model_id, voice_id, label, gender, languages_json, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(provider_id, model_id, voice_id, label, gender, json.dumps(languages), enabled, now, now)
                 for voice_id, label, gender, languages, enabled in clean])
        return self.tts_voices(provider_id, model_id)

    @staticmethod
    def _usage_count(db: sqlite3.Connection, stage: str, provider_id: str, model_id: str) -> int:
        provider_column, model_column = f"{stage}_provider", f"{stage}_model"
        count = db.execute(f"SELECT count(*) FROM agent_profiles WHERE {provider_column} = ? AND {model_column} = ?",
                           (provider_id, model_id)).fetchone()[0]
        if stage == "llm":
            count += db.execute("SELECT count(*) FROM agent_profiles WHERE post_call_provider = ? AND post_call_model = ?",
                                (provider_id, model_id)).fetchone()[0]
        return int(count)

    def add(self, stage: str, provider_id: str, model_id: str) -> dict:
        model_id = model_id.strip()
        if stage not in STAGES or provider_id not in {provider["id"] for provider in stage_catalog()[stage]}:
            raise ValueError("Choose a registered STT, TTS, or LLM provider")
        if not _MODEL_ID.fullmatch(model_id):
            raise ValueError("Model IDs must be 1–120 characters and use letters, numbers, dots, colons, slashes, @, +, or -")
        now = _now()
        with self._connection() as db:
            existing = db.execute("SELECT active FROM platform_stage_models WHERE stage = ? AND provider_id = ? AND model_id = ?",
                                  (stage, provider_id, model_id)).fetchone()
            if existing and existing["active"]:
                raise ValueError("That model is already configured")
            db.execute("""INSERT INTO platform_stage_models
                (stage, provider_id, model_id, active, is_default, created_at, updated_at)
                VALUES (?, ?, ?, 1, 0, ?, ?) ON CONFLICT (stage, provider_id, model_id) DO UPDATE SET
                active = 1, replacement_model_id = NULL, migrated_count = 0,
                updated_at = excluded.updated_at""", (stage, provider_id, model_id, now, now))
            has_default = db.execute("SELECT 1 FROM platform_stage_models WHERE stage = ? AND provider_id = ? AND active = 1 AND is_default = 1",
                                     (stage, provider_id)).fetchone()
            if not has_default:
                db.execute("UPDATE platform_stage_models SET is_default = 1 WHERE stage = ? AND provider_id = ? AND model_id = ?",
                           (stage, provider_id, model_id))
        return self.catalog()

    def import_discovered(self, stage: str, provider_id: str, model_ids: list[str]) -> dict:
        """Register a bounded set of provider-discovered models in one transaction."""
        stage = stage.strip().lower()
        provider_id = provider_id.strip().lower()
        if stage not in STAGES or provider_id not in {provider["id"] for provider in stage_catalog()[stage]}:
            raise ValueError("Choose a registered STT, TTS, or LLM provider")
        if not model_ids or len(model_ids) > 100:
            raise ValueError("Choose between 1 and 100 discovered models")
        normalized = list(dict.fromkeys(item.strip() for item in model_ids if isinstance(item, str)))
        if not normalized or any(not _MODEL_ID.fullmatch(item) for item in normalized):
            raise ValueError("One or more discovered model IDs are invalid")

        now = _now()
        added: list[str] = []
        existing: list[str] = []
        with self._connection() as db:
            for model_id in normalized:
                row = db.execute("""SELECT active FROM platform_stage_models
                    WHERE stage = ? AND provider_id = ? AND model_id = ?""", (stage, provider_id, model_id)).fetchone()
                if row and row["active"]:
                    existing.append(model_id)
                    continue
                db.execute("""INSERT INTO platform_stage_models
                    (stage, provider_id, model_id, active, is_default, created_at, updated_at)
                    VALUES (?, ?, ?, 1, 0, ?, ?) ON CONFLICT(stage, provider_id, model_id) DO UPDATE SET
                    active = 1, replacement_model_id = NULL, migrated_count = 0, updated_at = excluded.updated_at""",
                    (stage, provider_id, model_id, now, now))
                has_default = db.execute("""SELECT 1 FROM platform_stage_models
                    WHERE stage = ? AND provider_id = ? AND active = 1 AND is_default = 1""",
                    (stage, provider_id)).fetchone()
                if not has_default:
                    db.execute("""UPDATE platform_stage_models SET is_default = 1
                        WHERE stage = ? AND provider_id = ? AND model_id = ?""",
                        (stage, provider_id, model_id))
                added.append(model_id)
        return {"stage_providers": self.catalog()[stage], "added_model_ids": added,
                "existing_model_ids": existing}

    def set_default(self, stage: str, provider_id: str, model_id: str) -> dict:
        with self._connection() as db:
            row = db.execute("SELECT active FROM platform_stage_models WHERE stage = ? AND provider_id = ? AND model_id = ?",
                             (stage, provider_id, model_id)).fetchone()
            if stage not in STAGES or row is None or not row["active"]:
                raise ValueError("The default must be an active registered model for this provider")
            db.execute("UPDATE platform_stage_models SET is_default = 0, updated_at = ? WHERE stage = ? AND provider_id = ?",
                       (_now(), stage, provider_id))
            db.execute("UPDATE platform_stage_models SET is_default = 1, updated_at = ? WHERE stage = ? AND provider_id = ? AND model_id = ?",
                       (_now(), stage, provider_id, model_id))
        return self.catalog()

    def retire(self, stage: str, provider_id: str, model_id: str, replacement_model_id: str) -> dict:
        if stage not in STAGES or model_id == replacement_model_id:
            raise ValueError("Choose a different active replacement model")
        now = _now()
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT active, is_default FROM platform_stage_models WHERE stage = ? AND provider_id = ? AND model_id = ?",
                             (stage, provider_id, model_id)).fetchone()
            replacement = db.execute("SELECT active FROM platform_stage_models WHERE stage = ? AND provider_id = ? AND model_id = ?",
                                     (stage, provider_id, replacement_model_id)).fetchone()
            if old is None or not old["active"]:
                raise ValueError("That model is already retired or is not registered")
            if replacement is None or not replacement["active"]:
                raise ValueError("Choose an active replacement model from the same provider")
            references_to_migrate = self._usage_count(db, stage, provider_id, model_id)

            affected: set[str] = set()
            provider_column, model_column = f"{stage}_provider", f"{stage}_model"
            affected.update(row[0] for row in db.execute(
                f"SELECT id FROM agent_profiles WHERE {provider_column} = ? AND {model_column} = ?",
                (provider_id, model_id)))
            if stage == "llm":
                affected.update(row[0] for row in db.execute(
                    "SELECT id FROM agent_profiles WHERE post_call_provider = ? AND post_call_model = ?",
                    (provider_id, model_id)))

            if stage == "llm" and self._table_exists(db, "postcall_jobs"):
                running = db.execute("""SELECT sessions.config_json FROM postcall_jobs AS jobs
                    JOIN transcript_sessions AS sessions USING (session_id) WHERE jobs.status = 'running'""").fetchall()
                for row in running:
                    config = json.loads(row["config_json"] or "{}")
                    if config.get("provider") == provider_id and (
                        config.get("model") == model_id or (old["is_default"] and config.get("model") is None)
                    ):
                        raise ValueError("An evaluation is currently using this model. Wait for it to finish, then retry retirement.")

            db.execute(f"UPDATE agent_profiles SET {model_column} = ?, updated_at = ? WHERE {provider_column} = ? AND {model_column} = ?",
                       (replacement_model_id, now, provider_id, model_id))
            queued_jobs = 0
            if stage == "llm":
                db.execute("UPDATE agent_profiles SET post_call_model = ?, updated_at = ? WHERE post_call_provider = ? AND post_call_model = ?",
                           (replacement_model_id, now, provider_id, model_id))
                if self._table_exists(db, "postcall_jobs"):
                    rows = db.execute("""SELECT sessions.session_id, sessions.config_json FROM postcall_jobs AS jobs
                        JOIN transcript_sessions AS sessions USING (session_id) WHERE jobs.status = 'queued'""").fetchall()
                    for row in rows:
                        config = json.loads(row["config_json"] or "{}")
                        if config.get("provider") == provider_id and (
                            config.get("model") == model_id or (old["is_default"] and config.get("model") is None)
                        ):
                            config["model"] = replacement_model_id
                            db.execute("UPDATE transcript_sessions SET config_json = ? WHERE session_id = ?",
                                       (json.dumps(config, ensure_ascii=False, separators=(",", ":")), row["session_id"]))
                            queued_jobs += 1

            db.execute("""UPDATE platform_stage_models SET active = 0, is_default = 0,
                replacement_model_id = ?, migrated_count = ?, updated_at = ?
                WHERE stage = ? AND provider_id = ? AND model_id = ?""",
                (replacement_model_id, references_to_migrate + queued_jobs, now, stage, provider_id, model_id))
            if old["is_default"]:
                db.execute("UPDATE platform_stage_models SET is_default = 0, updated_at = ? WHERE stage = ? AND provider_id = ?",
                           (now, stage, provider_id))
                db.execute("UPDATE platform_stage_models SET is_default = 1, updated_at = ? WHERE stage = ? AND provider_id = ? AND model_id = ?",
                           (now, stage, provider_id, replacement_model_id))
        return {"catalog": self.catalog(), "migrated_agents": len(affected), "migrated_queued_evaluations": queued_jobs}
