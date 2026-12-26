"""Workspace-scoped reusable MCP server registry."""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from typing import Iterator
from uuid import uuid4

from .postcall_integrations import normalize_mcp_servers


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class MCPServerStore:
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
                CREATE TABLE IF NOT EXISTS mcp_servers (
                    id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    transport TEXT NOT NULL CHECK(transport IN ('http', 'sse')),
                    url TEXT NOT NULL,
                    token_env TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(customer_id, name)
                );
                CREATE INDEX IF NOT EXISTS mcp_servers_customer
                    ON mcp_servers(customer_id, updated_at DESC);
            """)

    @staticmethod
    def _profile(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "name": row["name"], "transport": row["transport"],
                "url": row["url"], "token_env": row["token_env"],
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def list(self, customer_id: str) -> list[dict]:
        with self._connection() as db:
            return [self._profile(row) for row in db.execute(
                "SELECT * FROM mcp_servers WHERE customer_id = ? ORDER BY name COLLATE NOCASE", (customer_id,))]

    def list_page(self, customer_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
        with self._connection() as db:
            total = int(db.execute("SELECT COUNT(*) FROM mcp_servers WHERE customer_id = ?", (customer_id,)).fetchone()[0])
            rows = db.execute(
                "SELECT * FROM mcp_servers WHERE customer_id = ? ORDER BY name COLLATE NOCASE, id LIMIT ? OFFSET ?",
                (customer_id, limit, offset),
            ).fetchall()
            return [self._profile(row) for row in rows], total

    def get(self, customer_id: str, server_id: str) -> dict | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM mcp_servers WHERE customer_id = ? AND id = ?",
                             (customer_id, server_id)).fetchone()
            return self._profile(row) if row else None

    def resolve(self, customer_id: str, server_ids: list[str]) -> list[dict]:
        unique_ids = list(dict.fromkeys(server_ids))
        if len(unique_ids) != len(server_ids):
            raise ValueError("MCP servers must be selected once each")
        if not unique_ids:
            return []
        placeholders = ",".join("?" for _ in unique_ids)
        with self._connection() as db:
            rows = db.execute(f"SELECT * FROM mcp_servers WHERE customer_id = ? AND id IN ({placeholders})",
                              (customer_id, *unique_ids)).fetchall()
            by_id = {row["id"]: self._profile(row) for row in rows}
            if len(by_id) != len(unique_ids):
                raise LookupError("Choose MCP servers from this workspace")
            return [by_id[identifier] for identifier in unique_ids]

    def save(self, customer_id: str, name: str, transport: str, url: str,
             token_env: str | None, server_id: str | None = None) -> dict:
        normalized = normalize_mcp_servers([{"name": name.strip(), "transport": transport,
                                             "url": url.strip(), "token_env": token_env or None}])[0]
        now = _now()
        with self._connection() as db:
            existing = db.execute("SELECT created_at FROM mcp_servers WHERE customer_id = ? AND id = ?",
                                  (customer_id, server_id)).fetchone() if server_id else None
            if server_id and existing is None:
                raise LookupError("MCP server not found")
            identifier = server_id or str(uuid4())
            created_at = existing["created_at"] if existing else now
            try:
                db.execute("""
                    INSERT INTO mcp_servers (id, customer_id, name, transport, url, token_env, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name, transport=excluded.transport,
                        url=excluded.url, token_env=excluded.token_env, updated_at=excluded.updated_at
                """, (identifier, customer_id, normalized["name"], normalized["transport"],
                      normalized["url"], normalized["token_env"], created_at, now))
            except sqlite3.IntegrityError as exc:
                raise ValueError("MCP server names must be unique in this workspace") from exc
            return {"id": identifier, **normalized, "created_at": created_at, "updated_at": now}

    def delete(self, customer_id: str, server_id: str) -> bool:
        with self._connection() as db:
            result = db.execute("DELETE FROM mcp_servers WHERE customer_id = ? AND id = ?",
                                (customer_id, server_id))
            return result.rowcount == 1
