"""Vobiz Voice XML and bidirectional WebSocket protocol adapter."""

import asyncio
import base64
import hashlib
import hmac
import os
import re
import sqlite3
import struct
from collections.abc import Callable, Mapping
from contextlib import closing
from urllib.parse import urlsplit, urlunsplit
from xml.etree.ElementTree import Element, SubElement, tostring

from starlette.websockets import WebSocket, WebSocketDisconnect

from .contracts import AudioCleared, CallerAudio, MediaClosed, PlaybackMark, ProtocolError
from .database import connect as db_connect
from .telephony_providers import (
    CallOutcome, InboundAnswerRequest, InboundEventKind, ProviderCallEvent,
    ProviderMediaConnection, ProviderResponse,
)


PCM_RATE = 24_000
VOBIZ_CALLER_RATE = 8_000
VOBIZ_PLAYBACK_RATE = 16_000
LINEAR_PCM = "audio/x-l16"
MULAW = "audio/x-mulaw"
INPUT_FORMATS = {(LINEAR_PCM, 8_000), (LINEAR_PCM, 16_000), (MULAW, VOBIZ_CALLER_RATE)}
MAX_INPUT_FRAME_MS = 250


def answer_xml(
    media_url: str, *, recording_notice: str | None = None,
    recording_callback: str | None = None, recording_limit_seconds: int = 1800,
) -> str:
    response = Element("Response")
    if recording_notice:
        SubElement(response, "Speak").text = recording_notice
    if recording_callback:
        SubElement(response, "Record", {
            "recordSession": "true", "callbackUrl": recording_callback,
            "callbackMethod": "POST", "redirect": "false", "playBeep": "false",
            "fileFormat": "mp3", "maxLength": str(recording_limit_seconds),
            "timeout": str(recording_limit_seconds),
        })
    stream = SubElement(
        response,
        "Stream",
        {
            "bidirectional": "true",
            "keepCallAlive": "true",
            "audioTrack": "inbound",
            # Production L16 caller samples arrived with the opposite byte order
            # from the documented format. Single-byte G.711 avoids that ambiguity.
            "contentType": f"{MULAW};rate={VOBIZ_CALLER_RATE}",
        },
    )
    stream.text = media_url
    return tostring(response, encoding="unicode")


def valid_recording_url(value: str) -> bool:
    if not value or len(value) > 4096 or any(char.isspace() or ord(char) < 32 for char in value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme == "https" and url.netloc == "media.vobiz.ai" and bool(url.path)
    except ValueError:
        return False


def verify_webhook(
    callback_url: str,
    auth_token: str,
    headers: Mapping[str, str],
    form: Mapping[str, str],
) -> bool:
    """Verify both the URL (V3) and the form fields (V1)."""
    if not auth_token:
        return False
    normalized_headers = {name.lower(): value for name, value in headers.items()}
    nonce = normalized_headers.get("x-vobiz-signature-v3-nonce")
    signature_v3 = normalized_headers.get("x-vobiz-signature-v3")
    signature_v1 = normalized_headers.get("x-vobiz-signature")
    if not nonce or not signature_v3 or not signature_v1:
        return False
    url = urlsplit(callback_url)
    base_url = urlunsplit((url.scheme, url.netloc, url.path, "", ""))
    signed_fields = "&".join(f"{name}={form[name]}" for name in sorted(form))
    key = auth_token.encode()
    computed_v3 = base64.b64encode(hmac.digest(key, f"{base_url}.{nonce}".encode(), "sha256"))
    computed_v1 = base64.b64encode(hmac.digest(key, (base_url + signed_fields).encode(), "sha1"))
    valid = hmac.compare_digest(computed_v3, signature_v3.encode()) and hmac.compare_digest(
        computed_v1, signature_v1.encode()
    )
    if not valid:
        return False
    return _consume_webhook_nonce(auth_token, nonce)


def _consume_webhook_nonce(auth_token: str, nonce: str) -> bool:
    """Atomically persist a provider nonce so a signed callback is single-use.

    Nonces are retained without expiry: the provider's signed nonce has no
    authenticated timestamp contract, so pruning by age would reopen replay.
    The unique database key makes consumption safe across workers.
    """
    database = os.getenv("VOICE_DATABASE_URL") or os.getenv("VOICE_DB_PATH", "data/calls.sqlite3")
    nonce_hash = hashlib.sha256((hashlib.sha256(auth_token.encode()).hexdigest() + "\0" + nonce).encode()).hexdigest()
    try:
        with closing(db_connect(database, timeout=5)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS vobiz_callback_nonces (nonce_hash TEXT PRIMARY KEY)")
            db.execute("INSERT INTO vobiz_callback_nonces (nonce_hash) VALUES (?)", (nonce_hash,))
        return True
    except sqlite3.IntegrityError:
        return False
    except Exception:
        # Fail closed if durable replay protection is unavailable.
        return False


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
        raise ProtocolError("vobiz_invalid_identifier")
    return value


def _counter(value: object) -> int | None:
    if type(value) is int and 0 <= value < 2**63:
        return value
    if isinstance(value, str) and len(value) <= 18 and value.isascii() and value.isdecimal():
        return int(value)
    return None


def parse_start(message: dict) -> tuple[str, str, str, int]:
    if not isinstance(message, dict) or message.get("event") != "start":
        raise ProtocolError("vobiz_expected_start")
    start = message.get("start")
    if not isinstance(start, dict) or not isinstance(start.get("mediaFormat"), dict):
        raise ProtocolError("vobiz_missing_start_metadata")
    media_format = start["mediaFormat"]
    encoding = media_format.get("encoding")
    rate = _counter(media_format.get("sampleRate"))
    if rate is None or not isinstance(encoding, str) or (encoding, rate) not in INPUT_FORMATS:
        raise ProtocolError("vobiz_unsupported_input_format")
    return _identifier(start.get("callId")), _identifier(start.get("streamId")), encoding, rate


def _callback_counter(value: object) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, str) and len(value) <= 9 and value.isascii() and value.isdecimal():
        return int(value)
    return None


class VobizInbound:
    """Vobiz implementation of the provider-neutral inbound lifecycle contract."""

    def __init__(self, auth_token: str, recording_callback: str):
        self.auth_token = auth_token
        self._recording_callback = recording_callback

    def verify_callback(
        self, callback_url: str, headers: Mapping[str, str], form: Mapping[str, str],
    ) -> bool:
        return verify_webhook(callback_url, self.auth_token, headers, form)

    def parse_callback(self, form: Mapping[str, str], kind: InboundEventKind) -> ProviderCallEvent:
        if kind == "recording_ready" and form.get("Event") != "RecordStop":
            raise ProtocolError("vobiz_expected_recording_completion")
        call_id = _identifier(form.get("CallUUID"))
        status = form.get("CallStatus", "").strip().lower() or None
        cause = form.get("HangupCause", "").strip().upper() or None
        machine = form.get("Machine", "").strip().lower() == "true"
        outcome: CallOutcome | None = None
        if status == "busy" or cause == "USER_BUSY":
            outcome = "busy"
        elif machine:
            outcome = "voicemail"
        elif status in {"failed", "no-answer", "no_answer", "rejected", "cancelled", "canceled"}:
            outcome = "failed"
        elif status == "completed":
            outcome = "completed"
        duration = _callback_counter(form.get("Duration"))
        bill_duration = _callback_counter(form.get("BillDuration"))
        recording_id = form.get("RecordingID", "").strip() or None
        if recording_id is not None:
            recording_id = _identifier(recording_id)
        recording_candidates = (form.get("RecordFile", "").strip(), form.get("RecordUrl", "").strip())
        recording_url = next((candidate for candidate in recording_candidates if valid_recording_url(candidate)), None)
        recording_ms = _callback_counter(form.get("RecordingDurationMs"))
        if recording_ms is None:
            seconds = _callback_counter(form.get("RecordingDuration"))
            recording_ms = seconds * 1000 if seconds is not None else None
        return ProviderCallEvent(
            kind=kind,
            call_id=call_id,
            from_number=form.get("From", "").strip() or None,
            to_number=form.get("To", "").strip() or None,
            outcome=outcome,
            normal_clearing=cause == "NORMAL_CLEARING",
            duration_seconds=duration,
            billable_seconds=bill_duration,
            recording_id=recording_id,
            recording_url=recording_url,
            recording_duration_ms=recording_ms,
        )

    def render_answer(self, request: InboundAnswerRequest) -> ProviderResponse:
        return ProviderResponse(
            answer_xml(
                request.media_url,
                recording_notice=request.recording_notice,
                recording_callback=request.recording_callback,
                recording_limit_seconds=request.recording_limit_seconds,
            ),
            "application/xml",
        )

    def render_reject(self) -> ProviderResponse:
        return ProviderResponse("<Response><Hangup/></Response>", "application/xml")

    def recording_callback_path(self) -> str:
        return self._recording_callback

    async def connect_media(
        self, socket: WebSocket, *, on_event: Callable[..., None] | None = None,
    ) -> ProviderMediaConnection:
        async with asyncio.timeout(5):
            try:
                start = await socket.receive_json()
            except (ValueError, TypeError, KeyError) as exc:
                raise ProtocolError("vobiz_invalid_carrier_start") from exc
        call_id, stream_id, encoding, rate = parse_start(start)
        return ProviderMediaConnection(
            call_id=call_id,
            stream_id=stream_id,
            media=VobizMedia(socket, stream_id, encoding, rate, on_event=on_event),
            encoding=encoding,
            sample_rate=rate,
        )

    def recording_url_allowed(self, url: str) -> bool:
        return valid_recording_url(url)


def _decode_mulaw(code: int) -> int:
    code ^= 0xFF
    magnitude = (((code & 0x0F) << 3) + 0x84) << ((code >> 4) & 0x07)
    return 0x84 - magnitude if code & 0x80 else magnitude - 0x84


MULAW_SAMPLES = tuple(_decode_mulaw(code) for code in range(256))


def _resample_linear_pcm16le(pcm: bytes, source_rate: int, target_rate: int) -> bytes:
    """Resample internal mono PCM16LE at the Vobiz playback boundary."""
    if len(pcm) % 2 or source_rate <= 0 or target_rate <= 0:
        raise ProtocolError("vobiz_invalid_playback_frame_size")
    if source_rate == target_rate or not pcm:
        return pcm

    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    output_count = len(samples) * target_rate // source_rate
    output: list[int] = []
    for output_index in range(output_count):
        position, fraction = divmod(output_index * source_rate, target_rate)
        left = samples[min(position, len(samples) - 1)]
        right = samples[min(position + 1, len(samples) - 1)]
        value = left + round((right - left) * fraction / target_rate)
        output.append(max(-32768, min(32767, value)))
    return struct.pack(f"<{len(output)}h", *output)


class _InputAudio:
    """Convert Vobiz source audio to signed little endian PCM at 24 kHz."""

    def __init__(self, encoding: str, rate: int):
        self.encoding = encoding
        self.rate = rate
        self.previous: int | None = None
        self.phase = 0

    def convert(self, payload: object) -> bytes:
        bytes_per_sample = 2 if self.encoding == LINEAR_PCM else 1
        max_bytes = self.rate * MAX_INPUT_FRAME_MS // 1000 * bytes_per_sample
        if not isinstance(payload, str) or len(payload) > (max_bytes + 2) // 3 * 4:
            raise ProtocolError("vobiz_invalid_audio_payload_size")
        try:
            data = base64.b64decode(payload, validate=True)
        except ValueError as exc:
            raise ProtocolError("vobiz_invalid_audio_encoding") from exc
        if not data or len(data) > max_bytes or len(data) % bytes_per_sample:
            raise ProtocolError("vobiz_invalid_audio_frame_size")
        if self.encoding == LINEAR_PCM:
            samples = struct.unpack(f">{len(data) // 2}h", data)
        else:
            samples = (MULAW_SAMPLES[code] for code in data)

        # Keep one sample and the fractional position across packets to avoid
        # clicks and sample count drift when packets end between output samples.
        output: list[int] = []
        previous = self.previous
        phase = self.phase
        for sample in samples:
            if previous is None:
                previous = sample
            while phase < PCM_RATE:
                output.append(previous + (sample - previous) * phase // PCM_RATE)
                phase += self.rate
            phase -= PCM_RATE
            previous = sample
        self.previous = previous
        self.phase = phase
        return struct.pack(f"<{len(output)}h", *output)


class VobizMedia:
    def __init__(
        self,
        socket: WebSocket,
        stream_id: str,
        encoding: str,
        rate: int,
        on_event: Callable[..., None] | None = None,
    ):
        self.socket = socket
        self.stream_id = stream_id
        self.on_event = on_event
        self.input_audio = _InputAudio(encoding, rate)
        self.last_chunk: int | None = None

    async def receive(self) -> CallerAudio | PlaybackMark | AudioCleared:
        while True:
            try:
                message = await self.socket.receive_json()
            except WebSocketDisconnect as exc:
                raise MediaClosed("vobiz_media_disconnected") from exc
            except (KeyError, TypeError, ValueError) as exc:
                raise ProtocolError("vobiz_invalid_media_message") from exc
            if not isinstance(message, dict):
                raise ProtocolError("vobiz_invalid_media_message")
            event = message.get("event")
            if event in ("media", "clearedAudio") and message.get("streamId") != self.stream_id:
                raise ProtocolError("vobiz_mismatched_stream_id")
            if event == "playedStream":
                return PlaybackMark(_identifier(message.get("name")))
            if event == "clearedAudio":
                return AudioCleared()
            if event == "start":
                raise ProtocolError("vobiz_duplicate_start")
            if event != "media":
                continue
            media = message.get("media")
            if not isinstance(media, dict) or media.get("track") != "inbound":
                raise ProtocolError("vobiz_invalid_audio_track")
            chunk = _counter(media.get("chunk"))
            if chunk is not None and self.last_chunk is not None:
                if chunk <= self.last_chunk:
                    if self.on_event:
                        self.on_event("media.input.duplicate", chunk=chunk)
                    continue
                if chunk > self.last_chunk + 1:
                    if self.on_event:
                        self.on_event("media.input.sequence_gap", missing_frames=chunk - self.last_chunk - 1)
                    self.input_audio.previous = None
            pcm = self.input_audio.convert(media.get("payload"))
            if chunk is not None:
                self.last_chunk = chunk
            return CallerAudio(pcm)

    async def send_audio(self, pcm: bytes) -> None:
        if not pcm or len(pcm) % 2:
            raise ProtocolError("vobiz_invalid_playback_frame_size")
        # Keep 24 kHz PCM inside the app, then send the phone-facing stream at
        # Vobiz's widely supported 16 kHz L16 rate.
        playback_pcm = _resample_linear_pcm16le(pcm, PCM_RATE, VOBIZ_PLAYBACK_RATE)
        await self._send(
            "playAudio",
            media={
                "contentType": LINEAR_PCM,
                "sampleRate": VOBIZ_PLAYBACK_RATE,
                "payload": base64.b64encode(playback_pcm).decode("ascii"),
            },
        )

    async def checkpoint(self, name: str) -> None:
        await self._send("checkpoint", name=name)

    async def clear(self) -> None:
        await self._send("clearAudio")

    async def _send(self, event: str, **fields: object) -> None:
        try:
            await self.socket.send_json({"event": event, "streamId": self.stream_id, **fields})
        except (OSError, WebSocketDisconnect) as exc:
            raise MediaClosed("vobiz_media_disconnected") from exc
