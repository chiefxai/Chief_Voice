"""Persistent workspace names created from the console."""

from __future__ import annotations

from contextlib import closing
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from uuid import uuid4


class WorkspaceStore:
    def __init__(self, path: str):
        self.path = path
        with closing(db_connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS console_workspaces (id TEXT PRIMARY KEY, label TEXT NOT NULL)")

    def list(self) -> list[dict]:
        with closing(db_connect(self.path)) as db:
            return [{"id": row[0], "label": row[1]} for row in db.execute(
                "SELECT id, label FROM console_workspaces ORDER BY label, id")]

    def list_page(self, limit: int, offset: int) -> tuple[list[dict], int]:
        with closing(db_connect(self.path)) as db:
            total = int(db.execute("SELECT COUNT(*) FROM console_workspaces").fetchone()[0])
            rows = db.execute("SELECT id, label FROM console_workspaces ORDER BY label, id LIMIT ? OFFSET ?",
                              (limit, offset)).fetchall()
        return [{"id": row[0], "label": row[1]} for row in rows], total

    def create(self, label: str) -> dict:
        workspace = {"id": str(uuid4()), "label": label}
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("INSERT INTO console_workspaces (id, label) VALUES (?, ?)",
                       (workspace["id"], workspace["label"]))
        return workspace
