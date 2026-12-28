"""Authenticated Cloud Tasks dispatch for durable post-call evaluations."""

from datetime import datetime, timezone
import os
import re
from urllib.parse import urlsplit
from uuid import uuid4


class CloudTasksDispatcher:
    def __init__(self, project: str, location: str, queue: str, target_url: str,
                 audience: str, invoker_email: str) -> None:
        parsed = urlsplit(target_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Cloud Tasks target must be an HTTPS Cloud Run service URL")
        if audience != target_url or not re.fullmatch(r"[^@\s]+@[^@\s]+\.iam\.gserviceaccount\.com", invoker_email):
            raise ValueError("Configure the Cloud Tasks OIDC audience and service account")
        try:
            from google.cloud import tasks_v2
        except ImportError as exc:  # pragma: no cover - deployment-only integration
            raise RuntimeError("Install google-cloud-tasks to use Cloud Tasks") from exc
        self.client = tasks_v2.CloudTasksClient()
        self.tasks_v2 = tasks_v2
        self.parent = self.client.queue_path(project, location, queue)
        self.project = project
        self.location = location
        self.queue = queue
        self.target_url = target_url.rstrip("/")
        self.audience = audience
        self.invoker_email = invoker_email

    @classmethod
    def from_environment(cls, prefix: str = "VOICE_CLOUD_TASKS") -> "CloudTasksDispatcher | None":
        enabled = os.getenv(f"{prefix}_ENABLED", "false").strip().lower()
        if enabled not in {"true", "false"}:
            raise ValueError(f"{prefix}_ENABLED must be true or false")
        if enabled == "false":
            return None
        names = {
            "project": f"{prefix}_PROJECT",
            "location": f"{prefix}_LOCATION",
            "queue": f"{prefix}_QUEUE",
            "target_url": f"{prefix}_TARGET_URL",
            "audience": f"{prefix}_AUDIENCE",
            "invoker_email": f"{prefix}_INVOKER_EMAIL",
        }
        values = {key: os.getenv(env_name, "").strip() for key, env_name in names.items()}
        if any(not value for value in values.values()):
            missing = ", ".join(name for key, name in names.items() if not values[key])
            raise ValueError(f"Cloud Tasks configuration is incomplete: {missing}")
        return cls(**values)

    def enqueue_outbound(self, batch_id: str) -> None:
        """Create one deterministic dispatch task for a persisted outbound batch."""
        task: dict = {
            "name": self.client.task_path(self.project, self.location, self.queue, f"outbound-{batch_id}"),
            "http_request": {
                "http_method": self.tasks_v2.HttpMethod.POST,
                "url": f"{self.target_url}/internal/tasks/programmatic-outbound/{batch_id}",
                "headers": {"Content-Type": "application/json"},
                "oidc_token": {
                    "service_account_email": self.invoker_email,
                    "audience": self.audience,
                },
            },
            "dispatch_deadline": {"seconds": 600},
        }
        try:
            self.client.create_task(parent=self.parent, task=task)
        except Exception as exc:
            # A duplicate enqueue is expected when a client retries with the same
            # idempotency key after the original response was lost.
            if getattr(exc, "code", None) != 409:
                raise

    def enqueue_evaluation(self, job_id: str, schedule_at: float | None = None) -> None:
        task: dict = {
            "name": self.client.task_path(self.project, self.location, self.queue, f"postcall-{uuid4().hex}"),
            "http_request": {
                "http_method": self.tasks_v2.HttpMethod.POST,
                "url": f"{self.target_url}/internal/tasks/postcall/{job_id}",
                "headers": {"Content-Type": "application/json"},
                "oidc_token": {
                    "service_account_email": self.invoker_email,
                    "audience": self.audience,
                },
            },
            "dispatch_deadline": {"seconds": 600},
        }
        if schedule_at is not None:
            from google.protobuf.timestamp_pb2 import Timestamp
            task["schedule_time"] = Timestamp.FromDatetime(
                datetime.fromtimestamp(max(schedule_at, 0), tz=timezone.utc)
            )
        self.client.create_task(parent=self.parent, task=task)

    def verify_token(self, authorization: str | None) -> bool:
        if not authorization or not authorization.startswith("Bearer "):
            return False
        try:
            from google.auth.transport.requests import Request
            from google.oauth2 import id_token
            claims = id_token.verify_oauth2_token(
                authorization.removeprefix("Bearer ").strip(), Request(), audience=self.audience,
            )
        except Exception:
            return False
        return claims.get("email") == self.invoker_email and claims.get("email_verified") is True
