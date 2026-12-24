"""Persistent platform-wide feature switches managed by super administrators."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .database import connect as db_connect, database_location, ensure_database_parent


FEATURES: tuple[tuple[str, str, str], ...] = (
    ("overview", "Overview", "Workspace dashboard and activity widgets."),
    ("call_history", "Call history", "Call sessions, transcripts, recordings, and analysis."),
    ("inbound", "Inbound calls", "Inbound call activity and routing."),
    ("outbound", "Outbound calls", "Single and bulk outbound call dispatch."),
    ("usage", "Usage and costs", "Call usage, billable time, and rates."),
    ("agents", "Voice agents", "Agent configuration and post-call analysis."),
    ("workflows", "Workflows", "Workflow navigation and workflow workspace."),
    ("knowledge_base", "Knowledge base", "Workspace knowledge collections, files, and URLs."),
    ("mcp_servers", "MCP servers", "Reusable MCP connections for agent tools."),
    ("phone_numbers", "Phone numbers", "Telephony accounts, number inventory, and routing."),
    ("websocket", "WebSocket connections", "Direct browser and mobile connections."),
    ("copilot", "Copilot", "Workspace Copilot entry point and assistant panel."),
    ("platform_pricing", "Platform pricing", "Provider cost and customer price administration."),
)
_FEATURE_BY_ID = {feature_id: (label, description) for feature_id, label, description in FEATURES}


class FeatureFlagStore:
    def __init__(self, path: str | Path) -> None:
        self.path = database_location(path)

    def initialize(self) -> None:
        ensure_database_parent(self.path)
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS platform_feature_flags (
                flag_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                updated_at TEXT NOT NULL
            )""")
            now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            db.executemany(
                "INSERT INTO platform_feature_flags (flag_id, enabled, updated_at) VALUES (?, 1, ?) "
                "ON CONFLICT (flag_id) DO NOTHING",
                [(feature_id, now) for feature_id, _, _ in FEATURES],
            )

    def get(self) -> dict:
        with closing(db_connect(self.path, timeout=5)) as db:
            rows = {row[0]: {"enabled": row[1], "updated_at": row[2]} for row in db.execute(
                "SELECT flag_id, enabled, updated_at FROM platform_feature_flags"
            )}
        return {"flags": [
            {"id": feature_id, "label": label, "description": description,
             "enabled": bool(rows.get(feature_id, {"enabled": 1})["enabled"]),
             "updated_at": rows[feature_id]["updated_at"] if feature_id in rows else None}
            for feature_id, label, description in FEATURES
        ]}

    def save(self, updates: list[dict]) -> dict:
        seen: set[str] = set()
        normalized: list[tuple[str, int]] = []
        for item in updates:
            feature_id = item.get("id")
            enabled = item.get("enabled")
            if feature_id not in _FEATURE_BY_ID or feature_id in seen or not isinstance(enabled, bool):
                raise ValueError("Feature flag updates must use unique known IDs and boolean values")
            normalized.append((feature_id, int(enabled)))
            seen.add(feature_id)
        updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.executemany("""INSERT INTO platform_feature_flags (flag_id, enabled, updated_at)
                VALUES (?, ?, ?) ON CONFLICT (flag_id) DO UPDATE SET
                enabled = excluded.enabled, updated_at = excluded.updated_at""",
                [(feature_id, enabled, updated_at) for feature_id, enabled in normalized])
        return self.get()

    def is_enabled(self, feature_id: str) -> bool:
        if feature_id not in _FEATURE_BY_ID:
            raise ValueError("Unknown feature flag")
        with closing(db_connect(self.path, timeout=5)) as db:
            row = db.execute("SELECT enabled FROM platform_feature_flags WHERE flag_id = ?", (feature_id,)).fetchone()
        return bool(row[0]) if row else True
