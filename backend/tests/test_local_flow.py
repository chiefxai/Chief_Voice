"""In-process functional smoke test with temporary data and a simulated runtime."""

import asyncio
import base64
from contextlib import asynccontextmanager
import io
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import voice_platform.app as application


class SimulatedRuntime:
    def __init__(self):
        self.messages = asyncio.Queue()

    async def send(self, raw):
        event = json.loads(raw)
        if event["type"] == "session.update":
            await self.messages.put({"type": "session.updated"})
        elif event["type"] == "input_audio_buffer.append":
            await self.messages.put({"type": "response.created", "response": {"id": "reply"}})
            await self.messages.put({"type": "response.output_audio.delta", "response_id": "reply",
                                     "event_id": "audio-1",
                                     "delta": base64.b64encode(b"\x11\x01" * 480).decode()})
            await self.messages.put({"type": "response.done", "response": {"id": "reply", "status": "completed"}})

    async def recv(self):
        return json.dumps(await self.messages.get())


@asynccontextmanager
async def simulated_connection(*args, **kwargs):
    yield SimulatedRuntime()


def scope(kind, path, token=""):
    return {
        "type": kind, "asgi": {"version": "3.0"}, "http_version": "1.1",
        "scheme": "http" if kind == "http" else "ws", "path": path, "raw_path": path.encode(),
        "query_string": b"", "root_path": "", "headers": [(b"authorization", ("Bearer " + token).encode()),
                                                           (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 12345), "server": ("localhost", 80),
        "method": "GET", "subprotocols": [],
    }


async def http(app, token, path, method="GET", body=None):
    request_scope = scope("http", path, token)
    request_scope["method"] = method
    messages = asyncio.Queue()
    await messages.put({"type": "http.request", "body": json.dumps(body).encode() if body is not None else b"",
                        "more_body": False})
    result = []

    async def send(message):
        result.append(message)

    await app(request_scope, messages.get, send)
    status = next(m["status"] for m in result if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in result if m["type"] == "http.response.body")
    return status, content


class LocalFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_console_settings_and_direct_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            token = "local-test-operator-" + "x" * 32
            env = {
                "VOICE_PUBLIC_ORIGIN": "https://localhost",
                "VOICE_MEDIA_SECRET": "local-test-media-" + "x" * 32,
                "VOICE_OPERATOR_TOKEN": token,
                "VOICE_RUNTIME_URL": "ws://127.0.0.1:8765/realtime",
                "VOICE_DB_PATH": str(Path(folder) / "calls.sqlite3"),
                "VOICE_RECORDING_DIR": str(Path(folder) / "recordings"),
                "VOICE_MAX_CALLS": "2", "VOICE_RUNTIME_MAX_CALLS": "2",
                "VOBIZ_AUTH_TOKEN": "local-placeholder",
            }
            app = application.app
            with patch.dict(os.environ, env, clear=True), patch.object(application, "connect", simulated_connection):
                async with app.router.lifespan_context(app):
                    async def request(path, method="GET", body=None):
                        return await http(app, token, path, method, body)

                    status, raw = await request("/health")
                    self.assertEqual(status, 200)
                    self.assertEqual(json.loads(raw)["status"], "ok")
                    prefix = "/customers/default"
                    status, raw = await request(prefix + "/telephony-config")
                    self.assertEqual(status, 200)
                    config = json.loads(raw)
                    self.assertEqual(config["supported_providers"][0]["id"], "vobiz")
                    account = config["accounts"][0]["id"]
                    status, raw = await request(prefix + "/telephony-config/numbers", "POST", {
                        "account_id": account, "number": "+14155550100", "concurrency": 2,
                        "route_concurrency": "unlimited",
                    })
                    self.assertEqual(status, 200, raw)
                    number = json.loads(raw)
                    self.assertEqual(number["concurrency"], 2)
                    for mode in ("off", "provider", "platform"):
                        status, _ = await request(prefix + "/recording-config", "PUT", {"mode": mode})
                        self.assertEqual(status, 200)
                        status, raw = await request(prefix + "/recording-config")
                        self.assertEqual(json.loads(raw)["mode"], mode)
                    status, raw = await request(prefix + "/telephony-config/numbers/" + number["id"], "PUT", {
                        "account_id": account, "number": "+14155550100", "concurrency": 1,
                        "route_concurrency": "unlimited",
                    })
                    self.assertEqual(status, 200, raw)
                    self.assertEqual(json.loads(raw)["concurrency"], 1)
                    status, raw = await request(prefix + "/capacity")
                    self.assertEqual(status, 200)
                    self.assertTrue(any(r["number"] == "+14155550100" for r in json.loads(raw)["routes"]))
                    agent_body = {
                        "name": "Tamil Attendance Manager",
                        "connection_type": "telephony", "call_direction": "outbound",
                        "outbound_number_id": number["id"],
                        "stt_provider": "sherpa", "stt_model": "indicconformer-ta-ctc-int8",
                        "tts_provider": "chiefvoice", "tts_model": "chiefvoice-indic-onnx-v1",
                        "tts_voice": "female", "llm_provider": "gcp", "llm_model": "gemini-3.5-flash-lite",
                        "languages": ["Tamil"], "language": "Tamil",
                        "live_prompt": "தமிழில் மட்டும் பேசுங்கள்.", "post_call_enabled": False,
                        "post_call_prompt": "சுருக்கமாக பதிவு செய்யுங்கள்.",
                        "post_call_provider": "gcp", "post_call_model": "gemini-3.5-flash-lite",
                        "criteria": [], "output_schema": {"type": "object", "properties": {}},
                    }
                    status, raw = await request(prefix + "/agents", "POST", agent_body)
                    self.assertEqual(status, 200, raw)
                    attendance_agent_id = json.loads(raw)["id"]
                    status, _ = await request(prefix + "/direct-sessions", "POST", {
                        "channel": "web", "recording": "off", "agent_id": attendance_agent_id,
                    })
                    self.assertEqual(status, 422)
                    status, raw = await request(prefix + "/direct-sessions", "POST", {
                        "channel": "web", "recording": "off", "agent_id": attendance_agent_id,
                        "test_mode": True,
                    })
                    self.assertEqual(status, 200, raw)
                    status, raw = await request(prefix + "/direct-sessions", "POST",
                                                {"channel": "web", "recording": "platform"})
                    self.assertEqual(status, 200, raw)
                    session = json.loads(raw)
                    event_in, event_out = asyncio.Queue(), asyncio.Queue()
                    await event_in.put({"type": "websocket.connect"})
                    event_task = asyncio.create_task(app(scope("websocket", prefix + "/events", token),
                                                         event_in.get, event_out.put))
                    async with asyncio.timeout(5):
                        self.assertEqual((await event_out.get())["type"], "websocket.accept")
                        self.assertEqual(json.loads((await event_out.get())["text"])["type"], "ready")
                    incoming, outgoing = asyncio.Queue(), asyncio.Queue()
                    await incoming.put({"type": "websocket.connect"})
                    task = asyncio.create_task(app(scope("websocket", urlsplit(session["websocket_url"]).path),
                                                   incoming.get, outgoing.put))
                    try:
                        async with asyncio.timeout(5):
                            self.assertEqual((await outgoing.get())["type"], "websocket.accept")
                            event = json.loads((await event_out.get())["text"])
                            self.assertEqual(event["type"], "call.media_connected")
                            await incoming.put({"type": "websocket.receive", "bytes": b"\x22\x02" * 480})
                            audio = await outgoing.get()
                            self.assertEqual(audio["bytes"], b"\x11\x01" * 480)
                            checkpoint = json.loads((await outgoing.get())["text"])
                            self.assertEqual(checkpoint["type"], "checkpoint")
                            await incoming.put({"type": "websocket.receive", "text": json.dumps({
                                "type": "checkpoint_reached", "name": checkpoint["name"],
                            })})
                    finally:
                        await incoming.put({"type": "websocket.disconnect", "code": 1000})
                        await asyncio.wait_for(task, 5)
                        await event_in.put({"type": "websocket.disconnect", "code": 1000})
                        await asyncio.wait_for(event_task, 5)
                    sid = session["session_id"]
                    status, raw = await request(prefix + "/calls/" + sid)
                    self.assertEqual(status, 200)
                    detail = json.loads(raw)
                    self.assertIsNone(detail["bill_duration_seconds"])
                    self.assertEqual(detail["recording"]["status"], "ready")
                    status, wav = await request(prefix + "/calls/" + sid + "/recording")
                    self.assertEqual(status, 200)
                    with wave.open(io.BytesIO(wav)) as recording:
                        self.assertEqual(recording.getnchannels(), 2)
                        samples = recording.readframes(recording.getnframes())
                        self.assertTrue(any(samples[0::4]) or any(samples[1::4]))
                        self.assertTrue(any(samples[2::4]) or any(samples[3::4]))
