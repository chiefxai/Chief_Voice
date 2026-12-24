"""Private Cloud Storage for platform-generated recordings."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote
from uuid import UUID


class GCSRecordingStorage:
    """Store and stream private recordings using the workload's ADC identity."""

    def __init__(self, bucket: str, prefix: str = "voice-recordings") -> None:
        if not bucket or bucket.startswith("-") or "/" in bucket:
            raise ValueError("Set a valid recording bucket name")
        try:
            from google.auth import default
            from google.auth.transport.requests import AuthorizedSession
        except ImportError as exc:  # pragma: no cover - only used when configured
            raise RuntimeError("Install google-auth to use recording storage") from exc
        self.bucket_name = bucket
        self.prefix = prefix.strip("/")
        credentials, _ = default(scopes=["https://www.googleapis.com/auth/devstorage.read_write"])
        self.session = AuthorizedSession(credentials)

    def key_for(self, session_id: str) -> str:
        safe_id = str(UUID(session_id))
        return f"{self.prefix}/{safe_id}.wav" if self.prefix else f"{safe_id}.wav"

    def _validate_key(self, key: str) -> None:
        if not key or (self.prefix and not key.startswith(f"{self.prefix}/")):
            raise ValueError("Recording object is outside the configured prefix")

    def publish(self, session_id: str, path: Path) -> str:
        key = self.key_for(session_id)
        url = (
            "https://storage.googleapis.com/upload/storage/v1/b/"
            f"{quote(self.bucket_name, safe='')}/o"
        )
        with path.open("rb") as body:
            with self.session.post(
                url,
                params={"uploadType": "media", "name": key},
                data=body,
                headers={
                    "Content-Type": "audio/wav",
                    "Content-Length": str(path.stat().st_size),
                },
                timeout=120,
            ) as response:
                response.raise_for_status()
        return key

    def open_download(self, key: str):
        self._validate_key(key)
        url = (
            "https://storage.googleapis.com/storage/v1/b/"
            f"{quote(self.bucket_name, safe='')}/o/{quote(key, safe='')}"
        )
        response = self.session.get(url, params={"alt": "media"}, stream=True, timeout=(10, 120))
        response.raise_for_status()
        return response

    @staticmethod
    def download_chunks(response):
        try:
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if chunk:
                    yield chunk
        finally:
            response.close()
