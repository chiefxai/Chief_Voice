"""Authenticated encryption for customer-owned telephony credentials."""

from __future__ import annotations

import base64
import hashlib
import os


class ProviderCredentialCipher:
    """Encrypt provider secrets with AES-GCM and row-bound associated data."""

    def __init__(self, key: str | bytes | None) -> None:
        if isinstance(key, str):
            key = key.encode("utf-8")
        if not key:
            raise RuntimeError("VOICE_PROVIDER_CREDENTIAL_KEY is not configured")
        self._key = hashlib.sha256(key).digest()

    def encrypt(self, value: str, context: str) -> str:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        nonce = os.urandom(12)
        ciphertext = AESGCM(self._key).encrypt(nonce, value.encode("utf-8"), context.encode("utf-8"))
        return "v1:" + base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")

    def decrypt(self, value: str, context: str) -> str:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if not value.startswith("v1:"):
            raise RuntimeError("Unsupported encrypted provider credential format")
        payload = base64.urlsafe_b64decode(value[3:].encode("ascii"))
        if len(payload) < 29:
            raise RuntimeError("Invalid encrypted provider credential")
        return AESGCM(self._key).decrypt(payload[:12], payload[12:], context.encode("utf-8")).decode("utf-8")
