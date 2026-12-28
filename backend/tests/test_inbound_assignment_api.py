"""HTTP-level inbound assignment lifecycle with a simulated provider API."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from dataclasses import replace
import voice_platform.app as application
from voice_platform.telephony_providers import TELEPHONY_PROVIDERS


class FakeRoutingAdapter:
    def __init__(self):
        self.application_id = None
        self.created = 0
        self.assigned = []
        self.detached = []
        self.deleted_applications = []

    def create_application(self, name, answer_url, hangup_url):
        self.created += 1
        self.answer_url, self.hangup_url = answer_url, hangup_url
        return "chiefvoice-app"

    def current_application_id(self, number):
        return self.application_id

    def assign_number(self, number, application_id):
        self.application_id = application_id
        self.assigned.append(number)

    def detach_number(self, number):
        self.application_id = None
        self.detached.append(number)

    def restore_number(self, number, application_id):
        if application_id:
            self.assign_number(number, application_id)
        else:
            self.detach_number(number)

    def delete_application(self, application_id):
        self.deleted_applications.append(application_id)


def scope(path, token, method="GET"):
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
            "root_path": "", "headers": [(b"authorization", ("Bearer " + token).encode()),
                                              (b"content-type", b"application/json")],
            "client": ("127.0.0.1", 12345), "server": ("localhost", 80),
            "method": method, "subprotocols": []}


async def request(app, token, path, method="GET", body=None):
    incoming = asyncio.Queue()
    await incoming.put({"type": "http.request", "body": json.dumps(body).encode() if body is not None else b"",
                        "more_body": False})
    output = []
    async def send(message):
        output.append(message)
    await app(scope(path, token, method), incoming.get, send)
    status = next(message["status"] for message in output if message["type"] == "http.response.start")
    raw = b"".join(message.get("body", b"") for message in output if message["type"] == "http.response.body")
    return status, raw


class InboundAssignmentApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_assignment_requires_override_and_revocation_clears_local_agent_route(self):
        with tempfile.TemporaryDirectory() as folder:
            token = "inbound-api-test-" + "x" * 32
            env = {"VOICE_PUBLIC_ORIGIN": "https://api.example",
                   "VOICE_MEDIA_SECRET": "media-test-" + "x" * 32,
                   "VOICE_OPERATOR_TOKEN": token,
                   "VOICE_RUNTIME_URL": "ws://127.0.0.1:8765/realtime",
                   "VOICE_DB_PATH": str(Path(folder) / "calls.sqlite3"),
                   "VOICE_RECORDING_DIR": str(Path(folder) / "recordings"),
                   "VOBIZ_AUTH_TOKEN": "test-token", "VOBIZ_AUTH_ID": "test-auth"}
            adapter = FakeRoutingAdapter()
            provider = replace(TELEPHONY_PROVIDERS["vobiz"], inbound_routing_factory=lambda account: adapter)
            async def unchanged(body, request):
                return body
            async def no_validation(*args, **kwargs):
                return None
            with (patch.dict(os.environ, env, clear=True),
                  patch.dict(TELEPHONY_PROVIDERS, {"vobiz": provider}),
                  patch.object(application, "validate_agent_stages", unchanged),
                  patch.object(application, "validate_agent_knowledge", no_validation),
                  patch.object(application, "validate_agent_mcp", no_validation)):
                async with application.app.router.lifespan_context(application.app):
                    prefix = "/customers/default"
                    status, raw = await request(application.app, token, prefix + "/telephony-config")
                    self.assertEqual(status, 200, raw)
                    account_id = json.loads(raw)["accounts"][0]["id"]
                    status, raw = await request(application.app, token, prefix + "/telephony-config/numbers", "POST", {
                        "account_id": account_id, "number": "+14155550100", "concurrency": 2,
                        "route_concurrency": "unlimited", "direction": "inbound",
                    })
                    self.assertEqual(status, 200, raw)
                    number_id = json.loads(raw)["id"]
                    self.assertEqual(adapter.created, 0)  # Importing is inventory-only.
                    adapter.application_id = "existing-vobiz-app"
                    status, raw = await request(
                        application.app, token,
                        f"{prefix}/phone-numbers/{number_id}/inbound-routing",
                    )
                    self.assertEqual(status, 200, raw)
                    self.assertTrue(json.loads(raw)["has_existing_application"])
                    body = {"name": "Inbound test", "connection_type": "telephony",
                            "call_direction": "inbound", "inbound_number_id": number_id,
                            "stt_provider": "sherpa", "stt_model": "indicconformer-ta-ctc-int8",
                            "tts_provider": "sarvam", "tts_model": "bulbul:v4-flash",
                            "llm_provider": "sarvam", "llm_model": "sarvam-105b-conversations",
                            "languages": ["Tamil"], "live_prompt": "Respond in Tamil.",
                            "post_call_enabled": False, "post_call_prompt": "Summarize.",
                            "criteria": [], "output_schema": {"type": "object", "properties": {}}}
                    status, raw = await request(application.app, token, prefix + "/agents", "POST", body)
                    self.assertEqual(status, 409, raw)
                    body["allow_inbound_routing_override"] = True
                    status, raw = await request(application.app, token, prefix + "/agents", "POST", body)
                    self.assertEqual(status, 200, raw)
                    agent_id = json.loads(raw)["id"]
                    self.assertEqual(adapter.created, 1)
                    self.assertEqual(adapter.application_id, "chiefvoice-app")
                    self.assertTrue(adapter.answer_url.endswith("/vobiz/accounts/default/answer"))
                    self.assertTrue(adapter.hangup_url.endswith("/vobiz/accounts/default/hangup"))
                    state = application.app.state
                    account = state.directory.numbers[number_id].account
                    adapter.application_id = None  # Vobiz account owner removed the number.
                    await application.reconcile_provider_number_inventory(
                        "default", account, [], SimpleNamespace(app=SimpleNamespace(state=state)),
                    )
                    revoked_agent = await asyncio.to_thread(state.agents.get, "default", agent_id)
                    self.assertEqual(revoked_agent["connection_type"], "websocket")
                    self.assertNotIn(number_id, state.directory.numbers)
                    self.assertIsNone(state.inbound_routing_store.number_assignment("default", number_id))
                    self.assertEqual(adapter.deleted_applications, ["chiefvoice-app"])


if __name__ == "__main__":
    unittest.main()
