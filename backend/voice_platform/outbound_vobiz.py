"""Single-attempt Vobiz Voice API call origination."""

import asyncio
from http.client import HTTPException
import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .outbound import (
    IDENTIFIER,
    OriginationRejected,
    OriginationUncertain,
    OutboundJob,
    normalize_number,
)


MAX_RESPONSE_BYTES = 64 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _validate_callback(url: str) -> None:
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise OriginationRejected("vobiz_invalid_callback_url") from exc
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or not parsed.path or parsed.query or parsed.fragment):
        raise OriginationRejected("vobiz_invalid_callback_url")


class VobizOrigination:
    """Originate one destination per REST request, with per-job callback URLs.

    A successful request returns an accepted call identity. Answer, ring and
    termination are independent lifecycle events. No HTTP retry is performed:
    the API documents call creation but no request idempotency guarantee.
    """

    def __init__(
        self, auth_id: str, auth_token: str, *, ring_timeout_seconds: int = 30,
        max_call_seconds: int = 1800, request_timeout_seconds: float = 10,
    ):
        if not auth_token or not IDENTIFIER.fullmatch(auth_id):
            raise ValueError("Vobiz account credentials are required")
        if not 1 <= ring_timeout_seconds <= 120 or not 1 <= max_call_seconds <= 86_400:
            raise ValueError("Invalid Vobiz call timeout")
        if not 0 < request_timeout_seconds <= 60:
            raise ValueError("Invalid Vobiz request timeout")
        self.auth_id = auth_id
        self.auth_token = auth_token
        self.ring_timeout_seconds = ring_timeout_seconds
        self.max_call_seconds = max_call_seconds
        self.request_timeout_seconds = request_timeout_seconds

    async def originate(
        self, job: OutboundJob, source_number: str, *, answer_url: str, hangup_url: str,
        ring_url: str | None = None,
    ) -> str:
        try:
            source = normalize_number(source_number)
            destination = normalize_number(job.destination)
        except ValueError as exc:
            raise OriginationRejected("vobiz_invalid_phone_number") from exc
        for url in (answer_url, hangup_url, ring_url):
            if url is not None:
                _validate_callback(url)
        if job.status != "dispatching":
            raise OriginationRejected("vobiz_job_not_claimed")
        body = {
            "from": source,
            "to": destination,
            "answer_url": answer_url,
            "answer_method": "POST",
            "hangup_url": hangup_url,
            "hangup_method": "POST",
            "ring_timeout": self.ring_timeout_seconds,
            "time_limit": self.max_call_seconds,
        }
        if ring_url is not None:
            body.update(ring_url=ring_url, ring_method="POST")
        return await asyncio.to_thread(self._send, body)

    async def hangup(self, call_id: str) -> None:
        """End an active call through Vobiz call control, without retrying."""
        if not isinstance(call_id, str) or not IDENTIFIER.fullmatch(call_id):
            raise OriginationRejected("vobiz_invalid_call_id")
        await asyncio.to_thread(self._hangup, call_id)

    def _hangup(self, call_id: str) -> None:
        request = Request(
            url=(f"https://api.vobiz.ai/api/v1/Account/{quote(self.auth_id, safe='')}/"
                 f"Call/{quote(call_id, safe='')}"),
            headers={
                "X-Auth-ID": self.auth_id,
                "X-Auth-Token": self.auth_token,
                "Accept": "application/json",
            },
            method="DELETE",
        )
        opener = build_opener(_NoRedirect(), ProxyHandler({}))
        try:
            with opener.open(request, timeout=self.request_timeout_seconds) as response:
                if response.status not in {200, 202, 204}:
                    raise OriginationUncertain("vobiz_unexpected_hangup_status")
                response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            # A callback can race the explicit hangup request. If Vobiz has
            # already removed the call, the desired terminal state is reached.
            if status == 404:
                return
            if status in {400, 401, 402, 403, 422, 429}:
                raise OriginationRejected(f"vobiz_hangup_rejected_{status}") from None
            raise OriginationUncertain(f"vobiz_hangup_ambiguous_{status}") from None
        except (URLError, OSError, HTTPException):
            raise OriginationUncertain("vobiz_hangup_transport_failure") from None

    def _send(self, body: dict) -> str:
        request = Request(
            url=f"https://api.vobiz.ai/api/v1/Account/{self.auth_id}/Call/",
            data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
            headers={
                "X-Auth-ID": self.auth_id,
                "X-Auth-Token": self.auth_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        # Disable redirects and implicit proxy configuration for credentialed
        # API traffic. Every attempt addresses the same documented HTTPS host.
        opener = build_opener(_NoRedirect(), ProxyHandler({}))
        try:
            with opener.open(request, timeout=self.request_timeout_seconds) as response:
                if response.status != 200:
                    raise OriginationUncertain("vobiz_unexpected_success_status")
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if status in {400, 401, 402, 403, 404, 422, 429}:
                raise OriginationRejected(f"vobiz_request_rejected_{status}") from None
            raise OriginationUncertain(f"vobiz_ambiguous_response_{status}") from None
        except (URLError, OSError, HTTPException):
            raise OriginationUncertain("vobiz_origination_transport_failure") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise OriginationUncertain("vobiz_origination_response_too_large")
        try:
            response_data = json.loads(raw)
        except (ValueError, UnicodeError):
            raise OriginationUncertain("vobiz_invalid_origination_response") from None
        if not isinstance(response_data, dict):
            raise OriginationUncertain("vobiz_invalid_origination_response")
        request_id = response_data.get("request_uuid")
        call_id = response_data.get("call_uuid")
        if request_id is not None and call_id is not None and request_id != call_id:
            raise OriginationUncertain("vobiz_conflicting_call_ids")
        identifier = request_id if request_id is not None else call_id
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            raise OriginationUncertain("vobiz_missing_call_id")
        return identifier
