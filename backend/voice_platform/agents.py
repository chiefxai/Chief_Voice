"""Workspace-scoped agent profiles used by live sessions and post-call analysis."""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from .stage_providers import default_stage_model, default_tts_voice
from typing import Iterator
from uuid import uuid4

from jsonschema import Draft202012Validator
from .postcall_integrations import normalize_mcp_servers, validate_endpoint_url, validate_env_name


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class AgentStore:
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
        with self._connection() as db:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.executescript("""
                CREATE TABLE IF NOT EXISTS agent_profiles (
                    id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    language TEXT NOT NULL,
                    languages_json TEXT NOT NULL DEFAULT '[]',
                    live_prompt TEXT NOT NULL,
                    post_call_enabled INTEGER NOT NULL CHECK(post_call_enabled IN (0, 1)),
                    post_call_prompt TEXT NOT NULL,
                    criteria_json TEXT NOT NULL,
                    output_schema_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    stt_provider TEXT NOT NULL DEFAULT 'sarvam',
                    tts_provider TEXT NOT NULL DEFAULT 'sarvam',
                    llm_provider TEXT NOT NULL DEFAULT 'sarvam',
                    post_call_webhook_url TEXT,
                    post_call_webhook_token_env TEXT,
                    post_call_mcp_servers_json TEXT NOT NULL DEFAULT '[]',
                    post_call_mcp_server_ids_json TEXT NOT NULL DEFAULT '[]',
                    knowledge_base_ids_json TEXT NOT NULL DEFAULT '[]',
                    post_call_knowledge_base_ids_json TEXT NOT NULL DEFAULT '[]',
                    connection_type TEXT NOT NULL DEFAULT 'websocket',
                    call_direction TEXT NOT NULL DEFAULT 'both',
                    inbound_number_id TEXT,
                    outbound_number_id TEXT,
                    websocket_connection_id TEXT,
                    stt_model TEXT NOT NULL DEFAULT 'saaras:v4',
                    tts_model TEXT NOT NULL DEFAULT 'bulbul:v4-flash',
                    tts_voice TEXT NOT NULL DEFAULT '',
                    llm_model TEXT NOT NULL DEFAULT 'sarvam-105b-conversations',
                    post_call_model TEXT,
                    post_call_provider TEXT NOT NULL DEFAULT 'sarvam',
                    active_version_number INTEGER
                );
                CREATE INDEX IF NOT EXISTS agent_profiles_customer
                    ON agent_profiles(customer_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS agent_versions (
                    id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    version_number INTEGER NOT NULL CHECK(version_number > 0),
                    snapshot_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT,
                    UNIQUE(customer_id, agent_id, version_number)
                );
                CREATE INDEX IF NOT EXISTS agent_versions_history
                    ON agent_versions(customer_id, agent_id, version_number DESC);
            """)
            version_columns = {row["name"] for row in db.execute("PRAGMA table_info(agent_versions)")}
            if "updated_at" not in version_columns:
                db.execute("ALTER TABLE agent_versions ADD COLUMN updated_at TEXT")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(agent_profiles)")}
            for name in ("stt_provider", "tts_provider", "llm_provider"):
                if name not in columns:
                    db.execute(f"ALTER TABLE agent_profiles ADD COLUMN {name} TEXT NOT NULL DEFAULT 'sarvam'")
            if "languages_json" not in columns:
                db.execute("ALTER TABLE agent_profiles ADD COLUMN languages_json TEXT NOT NULL DEFAULT '[]'")
            for name, declaration in (
                ("post_call_webhook_url", "TEXT"),
                ("post_call_webhook_token_env", "TEXT"),
                ("post_call_mcp_servers_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("post_call_mcp_server_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("knowledge_base_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("post_call_knowledge_base_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("connection_type", "TEXT NOT NULL DEFAULT 'websocket'"),
                ("call_direction", "TEXT NOT NULL DEFAULT 'both'"),
                ("inbound_number_id", "TEXT"),
                ("outbound_number_id", "TEXT"),
                ("websocket_connection_id", "TEXT"),
                ("stt_model", "TEXT NOT NULL DEFAULT 'saaras:v4'"),
                ("tts_model", "TEXT NOT NULL DEFAULT 'bulbul:v4-flash'"),
                ("tts_voice", "TEXT NOT NULL DEFAULT ''"),
                ("llm_model", "TEXT NOT NULL DEFAULT 'sarvam-105b-conversations'"),
                ("post_call_model", "TEXT"),
                ("post_call_provider", "TEXT NOT NULL DEFAULT 'sarvam'"),
                ("active_version_number", "INTEGER"),
            ):
                if name not in columns:
                    db.execute(f"ALTER TABLE agent_profiles ADD COLUMN {name} {declaration}")
            db.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS agent_profiles_inbound_number_unique
                ON agent_profiles(customer_id, inbound_number_id)
                WHERE connection_type = 'telephony' AND inbound_number_id IS NOT NULL
            """)
            # Existing agents receive a baseline version the first time this
            # migration runs, so their current prompt/config is restorable.
            rows = db.execute("SELECT * FROM agent_profiles").fetchall()
            for row in rows:
                has_versions = db.execute(
                    "SELECT 1 FROM agent_versions WHERE customer_id=? AND agent_id=? LIMIT 1",
                    (row["customer_id"], row["id"]),
                ).fetchone()
                if not has_versions:
                    profile = self._profile(row)
                    snapshot = self._version_snapshot(profile)
                    db.execute(
                        "INSERT INTO agent_versions (id, customer_id, agent_id, version_number, snapshot_json, created_at, updated_at) "
                        "VALUES (?, ?, ?, 1, ?, ?, ?)",
                        (str(uuid4()), row["customer_id"], row["id"], _json(snapshot), row["updated_at"], row["updated_at"]),
                    )
                if row["active_version_number"] is None:
                    latest = db.execute(
                        "SELECT MAX(version_number) FROM agent_versions WHERE customer_id=? AND agent_id=?",
                        (row["customer_id"], row["id"]),
                    ).fetchone()[0]
                    db.execute("UPDATE agent_profiles SET active_version_number=? WHERE customer_id=? AND id=?",
                               (latest or 1, row["customer_id"], row["id"]))

    @staticmethod
    def _profile(row: sqlite3.Row) -> dict:
        languages = json.loads(row["languages_json"] or "[]")
        if not languages:
            languages = [row["language"]]
        return {
            "id": row["id"], "name": row["name"], "core_engine": "huggingface",
            "stt_provider": row["stt_provider"], "tts_provider": row["tts_provider"],
            "llm_provider": row["llm_provider"],
            "stt_model": row["stt_model"], "tts_model": row["tts_model"],
            "tts_voice": row["tts_voice"] or default_tts_voice(row["tts_provider"], row["tts_model"]),
            "llm_model": row["llm_model"], "post_call_model": row["post_call_model"],
            "post_call_provider": row["post_call_provider"],
            "language": languages[0], "languages": languages, "live_prompt": row["live_prompt"],
            "post_call_enabled": bool(row["post_call_enabled"]),
            "post_call_prompt": row["post_call_prompt"],
            "post_call_webhook_url": row["post_call_webhook_url"],
            "post_call_webhook_token_env": row["post_call_webhook_token_env"],
            "post_call_mcp_servers": json.loads(row["post_call_mcp_servers_json"] or "[]"),
            "post_call_mcp_server_ids": json.loads(row["post_call_mcp_server_ids_json"] or "[]"),
            "knowledge_base_ids": json.loads(row["knowledge_base_ids_json"] or "[]"),
            "post_call_knowledge_base_ids": json.loads(row["post_call_knowledge_base_ids_json"] or "[]"),
            "connection_type": row["connection_type"], "call_direction": row["call_direction"],
            "inbound_number_id": row["inbound_number_id"], "outbound_number_id": row["outbound_number_id"],
            "websocket_connection_id": row["websocket_connection_id"],
            "criteria": json.loads(row["criteria_json"]),
            "output_schema": json.loads(row["output_schema_json"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "active_version_number": row["active_version_number"],
        }

    def list(self, customer_id: str) -> list[dict]:
        with self._connection() as db:
            rows = db.execute("SELECT * FROM agent_profiles WHERE customer_id = ? ORDER BY updated_at DESC, name", (customer_id,))
            return [self._profile(row) for row in rows]

    def list_page(self, customer_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
        with self._connection() as db:
            total = int(db.execute("SELECT COUNT(*) FROM agent_profiles WHERE customer_id = ?", (customer_id,)).fetchone()[0])
            rows = db.execute(
                "SELECT * FROM agent_profiles WHERE customer_id = ? ORDER BY updated_at DESC, name, id LIMIT ? OFFSET ?",
                (customer_id, limit, offset),
            ).fetchall()
            return [self._profile(row) for row in rows], total

    def get(self, customer_id: str, agent_id: str) -> dict | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM agent_profiles WHERE customer_id = ? AND id = ?", (customer_id, agent_id)).fetchone()
            return self._profile(row) if row else None

    @staticmethod
    def _version_snapshot(profile: dict) -> dict:
        return {key: value for key, value in profile.items()
                if key not in {"id", "created_at", "updated_at", "core_engine", "active_version_number"}}

    @staticmethod
    def _record_version(db, customer_id: str, agent_id: str, profile: dict, created_at: str,
                        *, force_new: bool = False, version_number: int | None = None) -> int:
        snapshot = AgentStore._version_snapshot(profile)
        latest = db.execute(
            "SELECT version_number, snapshot_json FROM agent_versions WHERE customer_id=? AND agent_id=? "
            "ORDER BY version_number DESC LIMIT 1", (customer_id, agent_id),
        ).fetchone()
        selected = db.execute(
            "SELECT version_number FROM agent_versions WHERE customer_id=? AND agent_id=? AND version_number=?",
            (customer_id, agent_id, version_number),
        ).fetchone() if version_number is not None else latest
        if selected and not force_new:
            db.execute(
                "UPDATE agent_versions SET snapshot_json=?, updated_at=? WHERE customer_id=? AND agent_id=? AND version_number=?",
                (_json(snapshot), created_at, customer_id, agent_id, selected["version_number"]),
            )
            return int(selected["version_number"])
        version_number = int(latest["version_number"]) + 1 if latest else 1
        db.execute(
            "INSERT INTO agent_versions (id, customer_id, agent_id, version_number, snapshot_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid4()), customer_id, agent_id, version_number, _json(snapshot), created_at, created_at),
        )
        return version_number

    def list_versions(self, customer_id: str, agent_id: str) -> list[dict]:
        with self._connection() as db:
            if not db.execute("SELECT 1 FROM agent_profiles WHERE customer_id=? AND id=?", (customer_id, agent_id)).fetchone():
                return []
            rows = db.execute(
                "SELECT version_number, snapshot_json, created_at, updated_at FROM agent_versions "
                "WHERE customer_id=? AND agent_id=? ORDER BY version_number DESC",
                (customer_id, agent_id),
            ).fetchall()
            profile = db.execute("SELECT active_version_number FROM agent_profiles WHERE customer_id=? AND id=?",
                                 (customer_id, agent_id)).fetchone()
            current_version = (int(profile["active_version_number"]) if profile and profile["active_version_number"]
                               else int(rows[0]["version_number"]) if rows else None)
            return [{"version": int(row["version_number"]), "created_at": row["created_at"],
                     "updated_at": row["updated_at"] or row["created_at"],
                     "is_current": int(row["version_number"]) == current_version,
                     "snapshot": json.loads(row["snapshot_json"])} for row in rows]

    def get_version(self, customer_id: str, agent_id: str, version_number: int) -> dict | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT snapshot_json, created_at, updated_at FROM agent_versions "
                "WHERE customer_id=? AND agent_id=? AND version_number=?",
                (customer_id, agent_id, version_number),
            ).fetchone()
            return {"version": version_number, "created_at": row["created_at"],
                    "updated_at": row["updated_at"] or row["created_at"],
                    "snapshot": json.loads(row["snapshot_json"])} if row else None

    def update_version_snapshot(self, customer_id: str, agent_id: str, version_number: int,
                                snapshot: dict, updated_at: str | None = None) -> bool:
        now = updated_at or _now()
        clean_snapshot = {key: value for key, value in snapshot.items()
                          if key not in {"id", "created_at", "updated_at", "core_engine", "allow_inbound_routing_override"}}
        with self._connection() as db:
            result = db.execute(
                "UPDATE agent_versions SET snapshot_json=?, updated_at=? "
                "WHERE customer_id=? AND agent_id=? AND version_number=?",
                (_json(clean_snapshot), now, customer_id, agent_id, version_number),
            )
            return result.rowcount == 1

    def set_active_version(self, customer_id: str, agent_id: str, version_number: int) -> bool:
        with self._connection() as db:
            result = db.execute(
                "UPDATE agent_profiles SET active_version_number=? WHERE customer_id=? AND id=? "
                "AND EXISTS (SELECT 1 FROM agent_versions WHERE customer_id=? AND agent_id=? AND version_number=?)",
                (version_number, customer_id, agent_id, customer_id, agent_id, version_number),
            )
            return result.rowcount == 1

    def save(self, customer_id: str, body: dict, agent_id: str | None = None, *,
             version_action: str = "update_current") -> dict:
        if version_action not in {"update_current", "new", "none"}:
            raise ValueError("Unknown agent version action")
        name = body["name"].strip()
        requested_languages = body.get("languages") or ([body.get("language", "")] if body.get("language") else [])
        languages = list(dict.fromkeys(
            language.strip() for language in requested_languages if isinstance(language, str) and language.strip()
        ))
        if not languages or len(languages) > 30 or any(len(language) > 80 for language in languages):
            raise ValueError("Choose between 1 and 30 supported languages")
        language = languages[0]
        live_prompt = body["live_prompt"].strip()
        post_call_prompt = body["post_call_prompt"].strip()
        stage_models: dict[str, str] = {}
        for stage in ("stt", "tts", "llm"):
            provider = body[f"{stage}_provider"]
            model = body.get(f"{stage}_model") or default_stage_model(stage, provider)
            if not isinstance(model, str) or not model.strip() or len(model.strip()) > 120 or any(ord(char) < 32 for char in model):
                raise ValueError(f"Enter a valid {stage.upper()} model ID")
            stage_models[stage] = model.strip()
        tts_voice = body.get("tts_voice") or default_tts_voice(body["tts_provider"], stage_models["tts"])
        if not isinstance(tts_voice, str) or not tts_voice.strip() or len(tts_voice.strip()) > 160:
            raise ValueError("Choose a voice supported by the selected TTS model")
        tts_voice = tts_voice.strip()
        post_call_model = (body.get("post_call_model") or "").strip()
        if len(post_call_model) > 120 or any(ord(char) < 32 for char in post_call_model):
            raise ValueError("Enter a valid post-call model ID")
        post_call_provider = body.get("post_call_provider") or "sarvam"
        if post_call_provider not in {"sarvam", "gcp"}:
            raise ValueError("Choose a supported post-call provider")
        post_call_webhook_url = validate_endpoint_url(body.get("post_call_webhook_url"), "Post-call webhook URL")
        post_call_webhook_token_env = validate_env_name(
            body.get("post_call_webhook_token_env"), "Webhook token environment variable",
        )
        post_call_mcp_servers = normalize_mcp_servers(body.get("post_call_mcp_servers"))
        post_call_mcp_server_ids = list(dict.fromkeys(body.get("post_call_mcp_server_ids") or []))
        if any(not isinstance(identifier, str) or len(identifier) > 80 for identifier in post_call_mcp_server_ids):
            raise ValueError("Invalid reusable MCP server selection")
        knowledge_base_ids = list(dict.fromkeys(body.get("knowledge_base_ids") or []))
        if any(not isinstance(identifier, str) or len(identifier) > 80 for identifier in knowledge_base_ids):
            raise ValueError("Invalid knowledge base selection")
        post_call_knowledge_base_ids = list(dict.fromkeys(body.get("post_call_knowledge_base_ids") or []))
        if any(not isinstance(identifier, str) or len(identifier) > 80 for identifier in post_call_knowledge_base_ids):
            raise ValueError("Invalid post-call knowledge base selection")
        connection_type = body.get("connection_type", "websocket")
        call_direction = body.get("call_direction", "both")
        inbound_number_id = body.get("inbound_number_id")
        outbound_number_id = body.get("outbound_number_id")
        websocket_connection_id = body.get("websocket_connection_id") or None
        if connection_type not in {"telephony", "websocket"}:
            raise ValueError("Choose telephony or WebSocket as the agent connection")
        if connection_type == "websocket":
            inbound_number_id = outbound_number_id = None
            call_direction = "both"
        elif call_direction not in {"inbound", "outbound", "both"}:
            raise ValueError("Choose inbound, outbound, or both call directions")
        elif call_direction == "inbound":
            outbound_number_id = None
        elif call_direction == "outbound":
            inbound_number_id = None
        if connection_type == "telephony" and (
            (call_direction in {"inbound", "both"} and not inbound_number_id)
            or (call_direction in {"outbound", "both"} and not outbound_number_id)
        ):
            raise ValueError("Select a phone number for each enabled call direction")
        criteria = [item.strip() for item in body["criteria"]]
        schema = body["output_schema"]
        Draft202012Validator.check_schema(schema)
        now = _now()
        with self._connection() as db:
            existing = db.execute("SELECT created_at FROM agent_profiles WHERE customer_id = ? AND id = ?", (customer_id, agent_id)).fetchone() if agent_id else None
            if agent_id and not existing:
                raise LookupError("Agent not found")
            if connection_type == "telephony" and inbound_number_id:
                owner = db.execute(
                    "SELECT id, name FROM agent_profiles WHERE customer_id = ? AND connection_type = 'telephony' "
                    "AND inbound_number_id = ? AND id != ?",
                    (customer_id, inbound_number_id, agent_id or ""),
                ).fetchone()
                if owner:
                    raise ValueError(f"That number already routes inbound calls to {owner['name']}")
            profile_id = agent_id or str(uuid4())
            created_at = existing["created_at"] if existing else now
            db.execute("""
                INSERT INTO agent_profiles (
                    id, customer_id, name, provider, language, languages_json, live_prompt,
                    post_call_enabled, post_call_prompt, criteria_json, output_schema_json,
                    created_at, updated_at, stt_provider, tts_provider, llm_provider,
                    post_call_webhook_url, post_call_webhook_token_env, post_call_mcp_servers_json,
                    post_call_mcp_server_ids_json, knowledge_base_ids_json, post_call_knowledge_base_ids_json,
                    connection_type, call_direction,
                    inbound_number_id, outbound_number_id, websocket_connection_id,
                    stt_model, tts_model, tts_voice, llm_model, post_call_model, post_call_provider
                ) VALUES (?, ?, ?, 'huggingface', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, provider=excluded.provider,
                    language=excluded.language, languages_json=excluded.languages_json, live_prompt=excluded.live_prompt,
                    post_call_enabled=excluded.post_call_enabled, post_call_prompt=excluded.post_call_prompt,
                    criteria_json=excluded.criteria_json, output_schema_json=excluded.output_schema_json,
                    updated_at=excluded.updated_at, stt_provider=excluded.stt_provider,
                    tts_provider=excluded.tts_provider, llm_provider=excluded.llm_provider,
                    post_call_webhook_url=excluded.post_call_webhook_url,
                    post_call_webhook_token_env=excluded.post_call_webhook_token_env,
                    post_call_mcp_servers_json=excluded.post_call_mcp_servers_json,
                    post_call_mcp_server_ids_json=excluded.post_call_mcp_server_ids_json,
                    knowledge_base_ids_json=excluded.knowledge_base_ids_json,
                    post_call_knowledge_base_ids_json=excluded.post_call_knowledge_base_ids_json,
                    connection_type=excluded.connection_type, call_direction=excluded.call_direction,
                    inbound_number_id=excluded.inbound_number_id, outbound_number_id=excluded.outbound_number_id,
                    websocket_connection_id=excluded.websocket_connection_id,
                    stt_model=excluded.stt_model, tts_model=excluded.tts_model, tts_voice=excluded.tts_voice,
                    llm_model=excluded.llm_model,
                    post_call_model=excluded.post_call_model, post_call_provider=excluded.post_call_provider
            """, (profile_id, customer_id, name, language, _json(languages), live_prompt,
                  int(body["post_call_enabled"]), post_call_prompt, _json(criteria), _json(schema), created_at, now,
                  body["stt_provider"], body["tts_provider"], body["llm_provider"], post_call_webhook_url,
                  post_call_webhook_token_env, _json(post_call_mcp_servers), _json(post_call_mcp_server_ids),
                  _json(knowledge_base_ids), _json(post_call_knowledge_base_ids), connection_type, call_direction,
                  inbound_number_id, outbound_number_id, websocket_connection_id,
                  stage_models["stt"], stage_models["tts"], tts_voice, stage_models["llm"], post_call_model or None,
                  post_call_provider))
            row = db.execute("SELECT * FROM agent_profiles WHERE customer_id = ? AND id = ?", (customer_id, profile_id)).fetchone()
            profile = self._profile(row)
            if version_action == "new":
                version_number = self._record_version(db, customer_id, profile_id, profile, now, force_new=True)
                db.execute("UPDATE agent_profiles SET active_version_number=? WHERE customer_id=? AND id=?",
                           (version_number, customer_id, profile_id))
                profile["active_version_number"] = version_number
            elif version_action == "update_current":
                selected_version = profile.get("active_version_number")
                version_number = self._record_version(db, customer_id, profile_id, profile, now,
                                                      version_number=selected_version)
                if selected_version is None:
                    db.execute("UPDATE agent_profiles SET active_version_number=? WHERE customer_id=? AND id=?",
                               (version_number, customer_id, profile_id))
                    profile["active_version_number"] = version_number
            return profile

    def delete(self, customer_id: str, agent_id: str) -> bool:
        with self._connection() as db:
            db.execute("DELETE FROM agent_versions WHERE customer_id = ? AND agent_id = ?", (customer_id, agent_id))
            result = db.execute("DELETE FROM agent_profiles WHERE customer_id = ? AND id = ?", (customer_id, agent_id))
            return result.rowcount == 1

    def revoke_number_ids(self, customer_id: str, number_ids: list[str]) -> list[str]:
        """Clear phone assignments whose provider inventory entries disappeared."""
        if not number_ids:
            return []
        affected: list[str] = []
        placeholders = ",".join("?" for _ in number_ids)
        with self._connection() as db:
            rows = db.execute(
                f"SELECT id, connection_type, call_direction, inbound_number_id, outbound_number_id "
                f"FROM agent_profiles WHERE customer_id=? AND "
                f"(inbound_number_id IN ({placeholders}) OR outbound_number_id IN ({placeholders}))",
                (customer_id, *number_ids, *number_ids),
            ).fetchall()
            for row in rows:
                inbound_missing = row["inbound_number_id"] in number_ids
                outbound_missing = row["outbound_number_id"] in number_ids
                inbound_id = None if inbound_missing else row["inbound_number_id"]
                outbound_id = None if outbound_missing else row["outbound_number_id"]
                if inbound_id and outbound_id:
                    direction = "both"
                    connection_type = row["connection_type"]
                elif inbound_id:
                    direction, connection_type = "inbound", "telephony"
                elif outbound_id:
                    direction, connection_type = "outbound", "telephony"
                else:
                    direction, connection_type = "both", "websocket"
                db.execute(
                    "UPDATE agent_profiles SET connection_type=?, call_direction=?, "
                    "inbound_number_id=?, outbound_number_id=?, updated_at=? WHERE customer_id=? AND id=?",
                    (connection_type, direction, inbound_id, outbound_id, _now(), customer_id, row["id"]),
                )
                affected.append(row["id"])
        return affected

    def get_inbound_for_number(self, customer_id: str, number_id: str) -> dict | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM agent_profiles WHERE customer_id = ? AND connection_type = 'telephony' "
                "AND call_direction IN ('inbound', 'both') AND inbound_number_id = ?",
                (customer_id, number_id),
            ).fetchone()
            return self._profile(row) if row else None

    def inbound_owner(self, customer_id: str, number_id: str, excluding_agent_id: str | None = None) -> dict | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT id, name FROM agent_profiles WHERE customer_id=? AND connection_type='telephony' "
                "AND call_direction IN ('inbound', 'both') AND inbound_number_id=? AND id != ?",
                (customer_id, number_id, excluding_agent_id or ""),
            ).fetchone()
        return dict(row) if row else None
