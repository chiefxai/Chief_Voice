"""Pluggable account identity and independent workspace membership authorization."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Literal, Protocol
from uuid import uuid4

Role = Literal["owner", "admin", "member", "viewer"]
ROLES: tuple[Role, ...] = ("owner", "admin", "member", "viewer")
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
SESSION_DAYS = 7


class AuthProvider(Protocol):
    """Account identity and session interface for local, Keycloak, or Cognito."""

    provider_id: str

    def register(self, name: str, email: str, password: str) -> dict: ...
    def authenticate(self, email: str, password: str) -> dict | None: ...
    def user_by_email(self, email: str) -> dict | None: ...
    def user_by_id(self, user_id: str) -> dict | None: ...
    def create_session(self, user_id: str) -> tuple[str, str]: ...
    def resolve_session(self, token: str) -> dict | None: ...
    def revoke_session(self, token: str) -> None: ...


class WorkspaceAccessStore(Protocol):
    """ChiefVoice-owned workspace membership, roles, and workspace records."""

    def create_workspace(self, user_id: str, label: str) -> dict: ...
    def memberships(self, user_id: str) -> list[dict]: ...
    def memberships_page(self, user_id: str, limit: int, offset: int) -> tuple[list[dict], int]: ...
    def delete_workspace(self, workspace_id: str) -> bool: ...
    def role_for(self, user_id: str, workspace_id: str) -> Role | None: ...
    def members(self, workspace_id: str) -> list[dict]: ...
    def credit_account_for_workspace(self, workspace_id: str) -> str | None: ...
    def credit_owners(self) -> list[dict]: ...
    def members_page(self, workspace_id: str, limit: int, offset: int) -> tuple[list[dict], int]: ...
    def add_member(self, workspace_id: str, user_id: str, role: Role) -> None: ...
    def update_role(self, workspace_id: str, user_id: str, role: Role) -> dict | None: ...
    def remove_member(self, workspace_id: str, user_id: str) -> bool: ...
    def create_api_key(self, workspace_id: str, name: str) -> dict: ...
    def list_api_keys(self, workspace_id: str) -> list[dict]: ...
    def revoke_api_key(self, workspace_id: str, key_id: str) -> bool: ...
    def api_key_valid(self, workspace_id: str, token: str) -> bool: ...
    def add_workspace(self, workspace_id: str, user_id: str, role: Role = "owner") -> None: ...
    def is_empty(self) -> bool: ...


class LocalAuthProvider:
    """Email/password identity provider with opaque, revocable, hashed sessions."""

    provider_id = "local"

    def __init__(self, path: str):
        self.path = path
        with closing(db_connect(path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS auth_users (
                id TEXT PRIMARY KEY, email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                display_name TEXT NOT NULL, password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL, created_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS auth_sessions (
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT,
                FOREIGN KEY(user_id) REFERENCES auth_users(id)
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS auth_sessions_user_idx ON auth_sessions(user_id)")

    def _connection(self) -> sqlite3.Connection:
        db = db_connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _user(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "email": row["email"], "display_name": row["display_name"],
                "created_at": row["created_at"]}

    @staticmethod
    def _password_hash(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)

    def register(self, name: str, email: str, password: str) -> dict:
        name = name.strip()
        email = email.strip().lower()
        if not name or len(name) > 100:
            raise ValueError("Enter a name up to 100 characters")
        if not EMAIL.fullmatch(email) or len(email) > 254:
            raise ValueError("Enter a valid email address")
        if len(password) < 12 or len(password) > 128:
            raise ValueError("Password must be between 12 and 128 characters")
        user_id, created_at, salt = str(uuid4()), self._now(), secrets.token_bytes(16)
        password_hash = self._password_hash(password, salt)
        with closing(self._connection()) as db, db:
            db.execute("INSERT INTO auth_users (id, email, display_name, password_salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                       (user_id, email, name, salt, password_hash, created_at))
        return {"id": user_id, "email": email, "display_name": name, "created_at": created_at}

    def authenticate(self, email: str, password: str) -> dict | None:
        email = email.strip().lower()
        with closing(self._connection()) as db:
            row = db.execute("SELECT * FROM auth_users WHERE email = ?", (email,)).fetchone()
        if row is None:
            self._password_hash(password, b"chiefvoice-dummy-salt")
            return None
        if not hmac.compare_digest(self._password_hash(password, row["password_salt"]), row["password_hash"]):
            return None
        return self._user(row)

    def user_by_email(self, email: str) -> dict | None:
        with closing(self._connection()) as db:
            row = db.execute("SELECT * FROM auth_users WHERE email = ?", (email.strip().lower(),)).fetchone()
        return self._user(row) if row is not None else None

    def user_by_id(self, user_id: str) -> dict | None:
        with closing(self._connection()) as db:
            row = db.execute("SELECT * FROM auth_users WHERE id = ?", (user_id,)).fetchone()
        return self._user(row) if row is not None else None

    def create_session(self, user_id: str) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with closing(self._connection()) as db, db:
            db.execute("INSERT INTO auth_sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                       (token_hash, user_id, now.isoformat(timespec="seconds"), expires_at))
            db.execute("DELETE FROM auth_sessions WHERE revoked_at IS NOT NULL OR expires_at < ?", (now.isoformat(),))
        return token, expires_at

    def resolve_session(self, token: str) -> dict | None:
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._connection()) as db:
            row = db.execute("""SELECT u.* FROM auth_sessions s JOIN auth_users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND s.revoked_at IS NULL AND s.expires_at > ?""", (token_hash, now)).fetchone()
        return {"user": self._user(row)} if row is not None else None

    def revoke_session(self, token: str) -> None:
        if not token:
            return
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with closing(self._connection()) as db, db:
            db.execute("UPDATE auth_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                       (self._now(), token_hash))


class SQLiteWorkspaceAccessStore:
    """Workspace records and memberships stay local when identity moves providers."""

    def __init__(self, path: str):
        self.path = path
        with closing(db_connect(path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_memberships (
                workspace_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT NULL,
                created_at TEXT NOT NULL, PRIMARY KEY(workspace_id, user_id)
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS workspace_members_user_idx ON workspace_memberships(user_id)")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_api_keys (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE, prefix TEXT NOT NULL, created_at TEXT NOT NULL,
                last_used_at TEXT, revoked_at TEXT
            )""")
            # API keys are permanently removed when revoked. Clean up legacy soft-deleted rows.
            db.execute("DELETE FROM workspace_api_keys WHERE revoked_at IS NOT NULL")
            db.execute("CREATE INDEX IF NOT EXISTS workspace_api_keys_workspace_idx ON workspace_api_keys(workspace_id, created_at)")

    def _connection(self) -> sqlite3.Connection:
        db = db_connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def is_empty(self) -> bool:
        with closing(self._connection()) as db:
            return db.execute("SELECT 1 FROM workspace_memberships LIMIT 1").fetchone() is None

    def add_workspace(self, workspace_id: str, user_id: str, role: Role = "owner") -> None:
        with closing(self._connection()) as db, db:
            db.execute("INSERT INTO workspace_memberships (workspace_id, user_id, role, created_at) VALUES (?, ?, ?, ?)",
                       (workspace_id, user_id, role, self._now()))

    def create_workspace(self, user_id: str, label: str) -> dict:
        label = label.strip()
        if not label or len(label) > 80:
            raise ValueError("Enter a workspace name up to 80 characters")
        workspace = {"id": str(uuid4()), "label": label, "role": "owner"}
        with closing(self._connection()) as db, db:
            db.execute("INSERT INTO console_workspaces (id, label) VALUES (?, ?)", (workspace["id"], workspace["label"]))
            db.execute("INSERT INTO workspace_memberships (workspace_id, user_id, role, created_at) VALUES (?, ?, 'owner', ?)",
                       (workspace["id"], user_id, self._now()))
        return workspace

    def memberships(self, user_id: str) -> list[dict]:
        with closing(self._connection()) as db:
            rows = db.execute("""SELECT m.workspace_id AS id, COALESCE(w.label, m.workspace_id) AS label, m.role
                FROM workspace_memberships m LEFT JOIN console_workspaces w ON w.id = m.workspace_id
                WHERE m.user_id = ? ORDER BY COALESCE(w.label, m.workspace_id), m.workspace_id""", (user_id,)).fetchall()
        return [dict(row) for row in rows]

    def memberships_page(self, user_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
        with closing(self._connection()) as db:
            total = int(db.execute("SELECT COUNT(*) FROM workspace_memberships WHERE user_id = ?", (user_id,)).fetchone()[0])
            rows = db.execute("""SELECT m.workspace_id AS id, COALESCE(w.label, m.workspace_id) AS label, m.role,
                    CASE WHEN w.id IS NULL THEN 0 ELSE 1 END AS deletable
                FROM workspace_memberships m LEFT JOIN console_workspaces w ON w.id = m.workspace_id
                WHERE m.user_id = ? ORDER BY COALESCE(w.label, m.workspace_id), m.workspace_id LIMIT ? OFFSET ?""",
                              (user_id, limit, offset)).fetchall()
        return [dict(row) for row in rows], total

    def delete_workspace(self, workspace_id: str) -> bool:
        """Remove a console workspace, memberships, keys, and its saved configuration."""
        with closing(self._connection()) as db, db:
            if db.execute("SELECT 1 FROM console_workspaces WHERE id = ?", (workspace_id,)).fetchone() is None:
                return False
            profile_ids = [row[0] for row in db.execute(
                "SELECT id FROM provider_profiles WHERE customer_id = ?", (workspace_id,))]
            if profile_ids:
                placeholders = ",".join("?" for _ in profile_ids)
                db.execute(f"DELETE FROM provider_profile_credentials WHERE profile_id IN ({placeholders})", profile_ids)
            batch_ids = [row[0] for row in db.execute(
                "SELECT batch_id FROM outbound_batches WHERE customer_id = ?", (workspace_id,))]
            if batch_ids:
                placeholders = ",".join("?" for _ in batch_ids)
                db.execute(f"DELETE FROM outbound_jobs WHERE batch_id IN ({placeholders})", batch_ids)
                db.execute(f"DELETE FROM outbound_batches WHERE batch_id IN ({placeholders})", batch_ids)
            # Historical calls and usage remain available for audit/retention. Remove workspace setup.
            for table in (
                "workspace_api_keys", "workspace_memberships", "provider_profiles", "number_settings",
                "agent_profiles", "mcp_servers", "knowledge_sources", "knowledge_bases",
                "postcall_configs", "usage_pricing", "telephony_usage_rates", "customer_recording_settings",
            ):
                columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                key = "workspace_id" if table in {"workspace_api_keys", "workspace_memberships"} else "customer_id"
                if key in columns:
                    db.execute(f"DELETE FROM {table} WHERE {key} = ?", (workspace_id,))
            return db.execute("DELETE FROM console_workspaces WHERE id = ?", (workspace_id,)).rowcount > 0

    def role_for(self, user_id: str, workspace_id: str) -> Role | None:
        with closing(self._connection()) as db:
            row = db.execute("SELECT role FROM workspace_memberships WHERE user_id = ? AND workspace_id = ?",
                             (user_id, workspace_id)).fetchone()
        return row[0] if row and row[0] in ROLES else None

    def members(self, workspace_id: str) -> list[dict]:
        with closing(self._connection()) as db:
            rows = db.execute("""SELECT m.user_id, m.role, m.created_at FROM workspace_memberships m
                WHERE m.workspace_id = ? ORDER BY CASE m.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, m.created_at""",
                              (workspace_id,)).fetchall()
        return [{"user_id": row["user_id"], "role": row["role"], "membership_created_at": row["created_at"]} for row in rows]

    def credit_account_for_workspace(self, workspace_id: str) -> str | None:
        with closing(self._connection()) as db:
            row = db.execute("SELECT user_id FROM workspace_memberships WHERE workspace_id = ? AND role = 'owner' LIMIT 1",
                             (workspace_id,)).fetchone()
        return str(row["user_id"]) if row else None

    def credit_owners(self) -> list[dict]:
        with closing(self._connection()) as db:
            rows = db.execute("""SELECT u.id AS user_id, u.display_name, u.email,
                    m.workspace_id, COALESCE(w.label, m.workspace_id) AS workspace_label
                FROM auth_users u JOIN workspace_memberships m ON m.user_id = u.id AND m.role = 'owner'
                LEFT JOIN console_workspaces w ON w.id = m.workspace_id
                ORDER BY u.display_name COLLATE NOCASE, u.email COLLATE NOCASE, workspace_label COLLATE NOCASE""").fetchall()
        owners: dict[str, dict] = {}
        for row in rows:
            owner = owners.setdefault(row["user_id"], {"user_id": row["user_id"],
                "display_name": row["display_name"], "email": row["email"], "workspaces": []})
            owner["workspaces"].append({"customer_id": row["workspace_id"], "label": row["workspace_label"]})
        return list(owners.values())

    def members_page(self, workspace_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
        with closing(self._connection()) as db:
            total = int(db.execute("SELECT COUNT(*) FROM workspace_memberships WHERE workspace_id = ?", (workspace_id,)).fetchone()[0])
            rows = db.execute("""SELECT m.user_id, m.role, m.created_at FROM workspace_memberships m
                WHERE m.workspace_id = ? ORDER BY CASE m.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END,
                m.created_at, m.user_id LIMIT ? OFFSET ?""", (workspace_id, limit, offset)).fetchall()
        return [{"user_id": row["user_id"], "role": row["role"], "membership_created_at": row["created_at"]} for row in rows], total

    def add_member(self, workspace_id: str, user_id: str, role: Role) -> None:
        with closing(self._connection()) as db, db:
            db.execute("INSERT INTO workspace_memberships (workspace_id, user_id, role, created_at) VALUES (?, ?, ?, ?)",
                       (workspace_id, user_id, role, self._now()))

    def update_role(self, workspace_id: str, user_id: str, role: Role) -> dict | None:
        with closing(self._connection()) as db, db:
            row = db.execute("SELECT role FROM workspace_memberships WHERE workspace_id = ? AND user_id = ?",
                             (workspace_id, user_id)).fetchone()
            if row is None or row["role"] == "owner":
                return None
            db.execute("UPDATE workspace_memberships SET role = ? WHERE workspace_id = ? AND user_id = ?",
                       (role, workspace_id, user_id))
        return next((item for item in self.members(workspace_id) if item["user_id"] == user_id), None)

    def remove_member(self, workspace_id: str, user_id: str) -> bool:
        with closing(self._connection()) as db, db:
            row = db.execute("SELECT role FROM workspace_memberships WHERE workspace_id = ? AND user_id = ?",
                             (workspace_id, user_id)).fetchone()
            if row is None or row["role"] == "owner":
                return False
            db.execute("DELETE FROM workspace_memberships WHERE workspace_id = ? AND user_id = ?",
                       (workspace_id, user_id))
        return True

    def create_api_key(self, workspace_id: str, name: str) -> dict:
        name = name.strip()
        if not name or len(name) > 80:
            raise ValueError("Enter an API key name up to 80 characters")
        token = "cv_live_" + secrets.token_urlsafe(32)
        key_id = str(uuid4())
        created_at = self._now()
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        prefix = token[:16]
        with closing(self._connection()) as db, db:
            db.execute("""INSERT INTO workspace_api_keys
                (id, workspace_id, name, token_hash, prefix, created_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                       (key_id, workspace_id, name, token_hash, prefix, created_at))
        return {"id": key_id, "name": name, "prefix": prefix, "created_at": created_at, "key": token}

    def list_api_keys(self, workspace_id: str) -> list[dict]:
        with closing(self._connection()) as db:
            rows = db.execute("""SELECT id, name, prefix, created_at, last_used_at
                FROM workspace_api_keys WHERE workspace_id = ? AND revoked_at IS NULL
                ORDER BY created_at DESC, id""",
                              (workspace_id,)).fetchall()
        return [dict(row) for row in rows]

    def revoke_api_key(self, workspace_id: str, key_id: str) -> bool:
        with closing(self._connection()) as db, db:
            result = db.execute("DELETE FROM workspace_api_keys WHERE workspace_id = ? AND id = ?",
                                (workspace_id, key_id))
            return result.rowcount == 1

    def api_key_valid(self, workspace_id: str, token: str) -> bool:
        if not token:
            return False
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with closing(self._connection()) as db, db:
            row = db.execute("""SELECT id FROM workspace_api_keys
                WHERE workspace_id = ? AND token_hash = ? AND revoked_at IS NULL""",
                             (workspace_id, token_hash)).fetchone()
            if row is None:
                return False
            db.execute("UPDATE workspace_api_keys SET last_used_at = ? WHERE id = ?", (self._now(), row["id"]))
            return True


def create_auth_provider(provider_id: str, path: str) -> AuthProvider:
    if provider_id != "local":
        raise ValueError(f"Authentication provider {provider_id!r} is not registered")
    return LocalAuthProvider(path)
