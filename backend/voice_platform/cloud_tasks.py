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
    def from_environment(cls) -> "CloudTasksDispatcher | None":
        enabled = os.getenv("VOICE_CLOUD_TASKS_ENABLED", "false").strip().lower()
        if enabled not in {"true", "false"}:
            raise ValueError("VOICE_CLOUD_TASKS_ENABLED must be true or false")
        if enabled == "false":
            return None
        names = {
            "project": "VOICE_CLOUD_TASKS_PROJECT",
            "location": "VOICE_CLOUD_TASKS_LOCATION",
            "queue": "VOICE_CLOUD_TASKS_QUEUE",
            "target_url": "VOICE_CLOUD_TASKS_TARGET_URL",
            "audience": "VOICE_CLOUD_TASKS_AUDIENCE",
            "invoker_email": "VOICE_CLOUD_TASKS_INVOKER_EMAIL",
        }
        values = {key: os.getenv(env_name, "").strip() for key, env_name in names.items()}
        if any(not value for value in values.values()):
            missing = ", ".join(name for key, name in names.items() if not values[key])
            raise ValueError(f"Cloud Tasks configuration is incomplete: {missing}")
        return cls(**values)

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
