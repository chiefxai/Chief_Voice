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

from .database import connect as db_connect, database_location, ensure_database_parent
from .stage_providers import DEFAULT_MODELS, STAGES, stage_catalog

_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}\Z")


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
            columns = {row["name"] for row in db.execute("PRAGMA table_info(platform_stage_models)")}
            if "replacement_model_id" not in columns:
                db.execute("ALTER TABLE platform_stage_models ADD COLUMN replacement_model_id TEXT")
            if "migrated_count" not in columns:
                db.execute("ALTER TABLE platform_stage_models ADD COLUMN migrated_count INTEGER NOT NULL DEFAULT 0")
            now = _now()
            for stage, stage_providers in providers.items():
                for provider in stage_providers:
                    for model_id in provider["models"]:
                        is_default = model_id == DEFAULT_MODELS.get(stage, {}).get(provider["id"])
                        db.execute("""INSERT INTO platform_stage_models
                            (stage, provider_id, model_id, active, is_default, created_at, updated_at)
                            VALUES (?, ?, ?, 1, ?, ?, ?) ON CONFLICT (stage, provider_id, model_id) DO NOTHING""",
                            (stage, provider["id"], model_id, int(is_default), now, now))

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
        return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None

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
                                          "model_details": details})
        return result

    def default_model(self, stage: str, provider_id: str) -> str:
        if stage not in STAGES:
            return ""
        with self._connection() as db:
            row = db.execute("""SELECT model_id FROM platform_stage_models
                WHERE stage = ? AND provider_id = ? AND active = 1 AND is_default = 1""",
                (stage, provider_id)).fetchone()
        return row["model_id"] if row else ""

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
