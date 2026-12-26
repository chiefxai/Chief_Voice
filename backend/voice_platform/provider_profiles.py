"""Customer provider profiles for the console."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hmac
import json
import os
import sqlite3
from .database import connect as db_connect
from .provider_credentials import ProviderCredentialCipher
from uuid import uuid4

from .telephony_providers import TELEPHONY_PROVIDERS


def provider_catalog() -> list[dict]:
    telephony = [{"id": p.id, "label": p.label, "kind": "telephony", "available": True}
                 for p in TELEPHONY_PROVIDERS.values()]
    if not any(p["id"] == "piopiy" for p in telephony):
        telephony.append({"id": "piopiy", "label": "Piopiy", "kind": "telephony", "available": False})
    return [*telephony, {"id": "websocket", "label": "WebSocket", "kind": "web", "available": True}]


class ProviderProfiles:
    def __init__(self, path: str, credential_key: str | None = None):
        self.path = path
        self.credential_key = credential_key if credential_key is not None else os.getenv("VOICE_PROVIDER_CREDENTIAL_KEY", "")
        with closing(db_connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS provider_profiles (
                id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, label TEXT NOT NULL,
                kind TEXT NOT NULL, provider TEXT NOT NULL, account_id TEXT, account_source TEXT, setup TEXT,
                security TEXT NOT NULL DEFAULT '{}'
            )""")
            if "account_source" not in {row[1] for row in db.execute("PRAGMA table_info(provider_profiles)")}:
                db.execute("ALTER TABLE provider_profiles ADD COLUMN account_source TEXT")
            if "setup" not in {row[1] for row in db.execute("PRAGMA table_info(provider_profiles)")}:
                db.execute("ALTER TABLE provider_profiles ADD COLUMN setup TEXT")
            if "security" not in {row[1] for row in db.execute("PRAGMA table_info(provider_profiles)")}:
                db.execute("ALTER TABLE provider_profiles ADD COLUMN security TEXT NOT NULL DEFAULT '{}'")
            db.execute("""CREATE TABLE IF NOT EXISTS provider_profile_credentials (
                profile_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, provider TEXT NOT NULL,
                auth_id_ciphertext TEXT NOT NULL, auth_token_ciphertext TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY(profile_id) REFERENCES provider_profiles(id)
            )""")

    def list(self, customer_id: str) -> list[dict]:
        with closing(db_connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [{**dict(row), "setup": json.loads(row["setup"]) if row["setup"] else None,
                     "security": json.loads(row["security"] or "{}") if row["kind"] == "web" else None}
                    for row in db.execute(
                "SELECT id, label, kind, provider, account_id, account_source, setup, security FROM provider_profiles WHERE customer_id=? ORDER BY label, id",
                (customer_id,),
            )]

    def list_page(self, customer_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
        with closing(db_connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            total = int(db.execute("SELECT COUNT(*) FROM provider_profiles WHERE customer_id=?", (customer_id,)).fetchone()[0])
            rows = db.execute(
                "SELECT id, label, kind, provider, account_id, account_source, setup, security "
                "FROM provider_profiles WHERE customer_id=? ORDER BY label, id LIMIT ? OFFSET ?",
                (customer_id, limit, offset),
            ).fetchall()
        items = [{**dict(row), "setup": json.loads(row["setup"]) if row["setup"] else None,
                  "security": json.loads(row["security"] or "{}") if row["kind"] == "web" else None}
                 for row in rows]
        return items, total

    def get(self, customer_id: str, profile_id: str) -> dict | None:
        with closing(db_connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT id, label, kind, provider, account_id, account_source, setup, security "
                "FROM provider_profiles WHERE customer_id=? AND id=?", (customer_id, profile_id),
            ).fetchone()
        if row is None:
            return None
        return {**dict(row), "setup": json.loads(row["setup"]) if row["setup"] else None,
                "security": json.loads(row["security"] or "{}") if row["kind"] == "web" else None}

    def add(self, customer_id: str, label: str, kind: str, provider: str, account_id: str | None,
            account_source: str | None = None, setup: dict | None = None,
            security: dict | None = None) -> dict:
        profile = {"id": str(uuid4()), "label": label, "kind": kind, "provider": provider,
                   "account_id": account_id, "account_source": account_source, "setup": setup,
                   "security": security or ({"allowed_domains": [], "allowed_ips": []} if kind == "web" else None)}
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("""INSERT INTO provider_profiles
                (id, customer_id, label, kind, provider, account_id, account_source, setup, security)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (profile["id"], customer_id, label, kind, provider, account_id, account_source,
                        json.dumps(setup) if setup is not None else None,
                        json.dumps(profile["security"], separators=(",", ":"))))
        return profile

    def add_vobiz_connection(self, customer_id: str, label: str, account_id: str,
                             auth_id: str, auth_token: str) -> dict:
        profile_id = str(uuid4())
        cipher = ProviderCredentialCipher(self.credential_key)
        auth_id_ciphertext = cipher.encrypt(auth_id, f"{customer_id}:{profile_id}:auth-id")
        auth_token_ciphertext = cipher.encrypt(auth_token, f"{customer_id}:{profile_id}:auth-token")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        profile = {"id": profile_id, "label": label, "kind": "telephony", "provider": "vobiz",
                   "account_id": account_id, "account_source": "customer", "setup": None}
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("""INSERT INTO provider_profiles
                (id, customer_id, label, kind, provider, account_id, account_source, setup)
                VALUES (?, ?, ?, 'telephony', 'vobiz', ?, 'customer', NULL)""",
                       (profile_id, customer_id, label, account_id))
            db.execute("""INSERT INTO provider_profile_credentials
                (profile_id, customer_id, provider, auth_id_ciphertext, auth_token_ciphertext, created_at, updated_at)
                VALUES (?, ?, 'vobiz', ?, ?, ?, ?)""",
                       (profile_id, customer_id, auth_id_ciphertext, auth_token_ciphertext, now, now))
        return profile

    def get_vobiz_credentials(self, customer_id: str, profile_id: str) -> dict | None:
        with closing(db_connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("""SELECT p.id AS profile_id, p.account_id, c.auth_id_ciphertext,
                    c.auth_token_ciphertext FROM provider_profiles p
                JOIN provider_profile_credentials c ON c.profile_id = p.id AND c.customer_id = p.customer_id
                WHERE p.customer_id = ? AND p.id = ? AND p.provider = 'vobiz'""", (customer_id, profile_id)).fetchone()
        if row is None:
            return None
        cipher = ProviderCredentialCipher(self.credential_key)
        return {"profile_id": row["profile_id"], "account_id": row["account_id"],
                "auth_id": cipher.decrypt(row["auth_id_ciphertext"], f"{customer_id}:{profile_id}:auth-id"),
                "auth_token": cipher.decrypt(row["auth_token_ciphertext"], f"{customer_id}:{profile_id}:auth-token")}

    def find_vobiz_connection(self, customer_id: str, auth_id: str, auth_token: str) -> dict | None:
        """Find a saved workspace connection by its Vobiz credentials."""
        with closing(db_connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT p.id, p.label, p.kind, p.provider, p.account_id, p.account_source,
                    p.setup, c.auth_id_ciphertext, c.auth_token_ciphertext FROM provider_profiles p
                JOIN provider_profile_credentials c ON c.profile_id = p.id AND c.customer_id = p.customer_id
                WHERE p.customer_id = ? AND p.kind = 'telephony' AND p.provider = 'vobiz'
                ORDER BY p.id""", (customer_id,)).fetchall()
        if not rows:
            return None
        cipher = ProviderCredentialCipher(self.credential_key)
        for row in rows:
            profile_id = row["id"]
            saved_auth_id = cipher.decrypt(row["auth_id_ciphertext"], f"{customer_id}:{profile_id}:auth-id")
            saved_auth_token = cipher.decrypt(row["auth_token_ciphertext"], f"{customer_id}:{profile_id}:auth-token")
            if hmac.compare_digest(saved_auth_id, auth_id) and hmac.compare_digest(saved_auth_token, auth_token):
                return {"id": profile_id, "label": row["label"], "kind": row["kind"],
                        "provider": row["provider"], "account_id": row["account_id"],
                        "account_source": row["account_source"],
                        "setup": json.loads(row["setup"]) if row["setup"] else None}
        return None

    def customer_vobiz_accounts(self) -> list[dict]:
        with closing(db_connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT p.id AS profile_id, p.customer_id, p.account_id,
                    c.auth_id_ciphertext, c.auth_token_ciphertext FROM provider_profiles p
                JOIN provider_profile_credentials c ON c.profile_id = p.id AND c.customer_id = p.customer_id
                WHERE p.kind = 'telephony' AND p.provider = 'vobiz' ORDER BY p.id""").fetchall()
        cipher = ProviderCredentialCipher(self.credential_key) if rows else None
        return [{"profile_id": row["profile_id"], "customer_id": row["customer_id"],
                 "account_id": row["account_id"],
                 "auth_id": cipher.decrypt(row["auth_id_ciphertext"], f"{row['customer_id']}:{row['profile_id']}:auth-id"),
                 "auth_token": cipher.decrypt(row["auth_token_ciphertext"], f"{row['customer_id']}:{row['profile_id']}:auth-token")}
                for row in rows]

    def delete(self, customer_id: str, profile_id: str) -> bool:
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("DELETE FROM provider_profile_credentials WHERE customer_id=? AND profile_id=?",
                       (customer_id, profile_id))
            return db.execute("DELETE FROM provider_profiles WHERE customer_id=? AND id=?",
                              (customer_id, profile_id)).rowcount > 0

    def update(self, customer_id: str, profile_id: str, label: str, account_id: str | None,
               account_source: str | None = None, setup: dict | None = None) -> bool:
        with closing(db_connect(self.path, timeout=5)) as db, db:
            return db.execute("UPDATE provider_profiles SET label=?, account_id=?, account_source=?, setup=? WHERE customer_id=? AND id=?",
                              (label, account_id, account_source, json.dumps(setup) if setup is not None else None,
                               customer_id, profile_id)).rowcount > 0

    def update_security(self, customer_id: str, profile_id: str, security: dict) -> bool:
        with closing(db_connect(self.path, timeout=5)) as db, db:
            return db.execute(
                "UPDATE provider_profiles SET security=? WHERE customer_id=? AND id=? AND kind='web'",
                (json.dumps(security, separators=(",", ":")), customer_id, profile_id),
            ).rowcount > 0
