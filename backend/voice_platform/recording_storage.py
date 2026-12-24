"""Private object storage for platform-generated recordings."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID


class GCSRecordingStorage:
    """Upload closed WAV files and issue short-lived private download links.

    Uses Cloud Storage's S3-compatible XML API with HMAC credentials. The bucket
    should remain private and have a lifecycle policy matching product retention.
    Uploads use one PutObject request, whose maximum supported object size is 5 GiB.
    """

    MAX_SINGLE_PUT_BYTES = 5 * 1024 * 1024 * 1024

    def __init__(self, bucket: str, access_id: str, secret: str,
                 prefix: str = "voice-recordings") -> None:
        if not bucket or bucket.startswith("-") or "/" in bucket:
            raise ValueError("Set a valid recording bucket name")
        if not access_id or not secret:
            raise ValueError("Set Cloud Storage HMAC access credentials for recordings")
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - only used when configured
            raise RuntimeError("Install boto3 to use Cloud Storage recording storage") from exc
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.client = boto3.session.Session().client(
            "s3",
            endpoint_url="https://storage.googleapis.com",
            region_name="auto",
            aws_access_key_id=access_id,
            aws_secret_access_key=secret,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def key_for(self, session_id: str) -> str:
        safe_id = str(UUID(session_id))
        return f"{self.prefix}/{safe_id}.wav" if self.prefix else f"{safe_id}.wav"

    def publish(self, session_id: str, path: Path) -> str:
        key = self.key_for(session_id)
        size = path.stat().st_size
        if size > self.MAX_SINGLE_PUT_BYTES:
            raise ValueError("Recording exceeds the 5 GiB Cloud Storage single-upload limit")
        with path.open("rb") as body:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=body,
                ContentLength=size,
                ContentType="audio/wav",
            )
        return key

    def download_url(self, key: str, expires_seconds: int = 60) -> str:
        if not key.startswith(f"{self.prefix}/") and self.prefix:
            raise ValueError("Recording object is outside the configured prefix")
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key,
                                  "ResponseContentType": "audio/wav"},
            ExpiresIn=expires_seconds,
        )
