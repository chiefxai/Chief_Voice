"""Platform-wide capabilities for the registered agent orchestration engines."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .database import connect as db_connect, database_location, ensure_database_parent


DEFAULT_CAPABILITIES = {"mcp_tools": True, "knowledge_base_context": True}


class PlatformAgentCapabilitiesStore:
    def __init__(self, path: str | Path) -> None:
        self.path = database_location(path)

    def initialize(self) -> None:
        ensure_database_parent(self.path)
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS platform_agent_capabilities (
                capability_id TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                updated_at TEXT NOT NULL
            )""")
            now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            db.executemany(
                "INSERT INTO platform_agent_capabilities (capability_id, enabled, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT (capability_id) DO NOTHING",
                [(capability_id, int(enabled), now) for capability_id, enabled in DEFAULT_CAPABILITIES.items()],
            )

    def get(self) -> dict:
        with closing(db_connect(self.path, timeout=5)) as db:
            rows = {row[0]: bool(row[1]) for row in db.execute(
                "SELECT capability_id, enabled FROM platform_agent_capabilities"
            )}
        return {key: rows.get(key, enabled) for key, enabled in DEFAULT_CAPABILITIES.items()}

    def save(self, updates: dict) -> dict:
        if set(updates) != set(DEFAULT_CAPABILITIES) or any(
            not isinstance(updates[key], bool) for key in DEFAULT_CAPABILITIES
        ):
            raise ValueError("LangChain capability updates must include boolean values for MCP and knowledge base")
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.executemany("""INSERT INTO platform_agent_capabilities (capability_id, enabled, updated_at)
                VALUES (?, ?, ?) ON CONFLICT (capability_id) DO UPDATE SET
                enabled = excluded.enabled, updated_at = excluded.updated_at""",
                [(key, int(enabled), now) for key, enabled in updates.items()])
        return self.get()
