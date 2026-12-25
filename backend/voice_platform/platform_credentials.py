"""Encrypted platform-managed credentials for AI stage providers."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import os
import sqlite3

from .database import connect as db_connect, database_location, ensure_database_parent
from .provider_credentials import ProviderCredentialCipher
from .stage_providers import STAGES, stage_catalog


# Keep this map explicit. Secret fields are never selected into an API response.
PROVIDER_CREDENTIAL_FIELDS: dict[str, dict[str, str]] = {
    "sarvam": {"api_key": "API key"},
    "gcp": {"service_account_json": "Service account JSON"},
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class PlatformProviderCredentialStore:
    def __init__(self, path: str, credential_key: str | None = None) -> None:
        self.path = database_location(path)
        self.credential_key = credential_key if credential_key is not None else os.getenv("VOICE_PROVIDER_CREDENTIAL_KEY", "")

    def initialize(self) -> None:
        ensure_database_parent(self.path)
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS platform_provider_credentials (
                stage TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                field_name TEXT NOT NULL,
                ciphertext TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(stage, provider_id, field_name)
            )""")

    def _validate_provider(self, stage: str, provider_id: str) -> dict[str, str]:
        if stage not in STAGES or provider_id not in {p["id"] for p in stage_catalog().get(stage, [])}:
            raise ValueError("Choose a registered STT, TTS, or LLM provider")
        return PROVIDER_CREDENTIAL_FIELDS.get(provider_id, {})

    def status(self, stage: str, provider_id: str) -> dict:
        allowed = self._validate_provider(stage, provider_id)
        with closing(db_connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT field_name, updated_at FROM platform_provider_credentials
                WHERE stage = ? AND provider_id = ? ORDER BY field_name""", (stage, provider_id)).fetchall()
        saved = {row["field_name"] for row in rows if row["field_name"] in allowed}
        return {"configured": bool(saved), "fields": sorted(saved),
                "updated_at": max((row["updated_at"] for row in rows), default=None)}

    def save(self, stage: str, provider_id: str, credentials: dict[str, str]) -> dict:
        allowed = self._validate_provider(stage, provider_id)
        if not allowed:
            raise ValueError("Credential management is not available for this provider")
        if not credentials:
            raise ValueError("Enter at least one credential value")
        normalized: dict[str, str] = {}
        for field, value in credentials.items():
            if field not in allowed:
                raise ValueError("Unsupported credential field for this provider")
            if not isinstance(value, str) or not value.strip() or len(value) > 20000:
                raise ValueError("Credential values must be non-empty and no longer than 20,000 characters")
            if any(ord(char) < 32 and char not in "\r\n\t" for char in value):
                raise ValueError("Credential values cannot contain control characters")
            normalized[field] = value
        cipher = ProviderCredentialCipher(self.credential_key)
        updated_at = _now()
        encrypted = [(stage, provider_id, field,
                      cipher.encrypt(value, f"platform:{stage}:{provider_id}:{field}"), updated_at)
                     for field, value in normalized.items()]
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.executemany("""INSERT INTO platform_provider_credentials
                (stage, provider_id, field_name, ciphertext, updated_at) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(stage, provider_id, field_name) DO UPDATE SET
                ciphertext=excluded.ciphertext, updated_at=excluded.updated_at""", encrypted)
        return self.status(stage, provider_id)

    def get_secret_values(self, stage: str, provider_id: str) -> dict[str, str]:
        allowed = self._validate_provider(stage, provider_id)
        with closing(db_connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT field_name, ciphertext FROM platform_provider_credentials
                WHERE stage = ? AND provider_id = ?""", (stage, provider_id)).fetchall()
        cipher = ProviderCredentialCipher(self.credential_key) if rows else None
        return {row["field_name"]: cipher.decrypt(
                    row["ciphertext"], f"platform:{stage}:{provider_id}:{row['field_name']}")
                for row in rows if row["field_name"] in allowed}

    def delete(self, stage: str, provider_id: str) -> dict:
        self._validate_provider(stage, provider_id)
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("DELETE FROM platform_provider_credentials WHERE stage = ? AND provider_id = ?",
                       (stage, provider_id))
        return self.status(stage, provider_id)
