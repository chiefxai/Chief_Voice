"""Provider-neutral lifecycle for platform-managed inbound number routing."""

from __future__ import annotations

from contextlib import closing
import json
import logging
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .database import connect as db_connect

logger = logging.getLogger("voice.bridge")
MAX_RESPONSE_BYTES = 1_048_576


class InboundRoutingError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class InboundRoutingConflict(InboundRoutingError):
    def __init__(self, application_id: str | None):
        super().__init__("inbound_number_application_conflict")
        self.application_id = application_id


class InboundRoutingStore:
    """Durable app and previous-number assignment state for provider cleanup."""

    def __init__(self, path: str):
        self.path = path
        with closing(db_connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS inbound_routing_accounts (
                account_id TEXT PRIMARY KEY,
                application_id TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS inbound_routing_numbers (
                account_id TEXT NOT NULL,
                number_id TEXT NOT NULL,
                previous_application_id TEXT,
                managed_application_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                PRIMARY KEY(account_id, number_id)
            )""")

    def application_id(self, account_id: str) -> str | None:
        with closing(db_connect(self.path)) as db:
            row = db.execute("SELECT application_id FROM inbound_routing_accounts WHERE account_id=?",
                             (account_id,)).fetchone()
        return str(row[0]) if row else None

    def save_application_id(self, account_id: str, application_id: str) -> None:
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("""INSERT INTO inbound_routing_accounts(account_id, application_id) VALUES (?, ?)
                ON CONFLICT(account_id) DO UPDATE SET application_id=excluded.application_id""",
                       (account_id, application_id))

    def number_assignment(self, account_id: str, number_id: str) -> dict | None:
        with closing(db_connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM inbound_routing_numbers WHERE account_id=? AND number_id=?",
                             (account_id, number_id)).fetchone()
        return dict(row) if row else None

    def number_assignments(self, account_id: str) -> list[dict]:
        with closing(db_connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM inbound_routing_numbers WHERE account_id=? ORDER BY number_id",
                              (account_id,)).fetchall()
        return [dict(row) for row in rows]

    def save_number_assignment(self, account_id: str, number_id: str,
                               previous_application_id: str | None, managed_application_id: str,
                               status: str = "active") -> None:
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("""INSERT INTO inbound_routing_numbers
                (account_id, number_id, previous_application_id, managed_application_id, status)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(account_id, number_id) DO UPDATE SET
                previous_application_id=excluded.previous_application_id,
                managed_application_id=excluded.managed_application_id, status=excluded.status""",
                       (account_id, number_id, previous_application_id, managed_application_id, status))

    def delete_number_assignment(self, account_id: str, number_id: str) -> None:
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("DELETE FROM inbound_routing_numbers WHERE account_id=? AND number_id=?",
                       (account_id, number_id))

    def delete_number_assignments(self, account_id: str, number_ids: list[str]) -> None:
        if not number_ids:
            return
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.executemany("DELETE FROM inbound_routing_numbers WHERE account_id=? AND number_id=?",
                           [(account_id, number_id) for number_id in number_ids])

    def active_number_count(self, account_id: str) -> int:
        with closing(db_connect(self.path)) as db:
            return int(db.execute(
                "SELECT COUNT(*) FROM inbound_routing_numbers WHERE account_id=?", (account_id,),
            ).fetchone()[0])

    def delete_application_id(self, account_id: str) -> None:
        with closing(db_connect(self.path, timeout=5)) as db, db:
            db.execute("DELETE FROM inbound_routing_accounts WHERE account_id=?", (account_id,))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class VobizInboundRouting:
    """Vobiz application and number APIs behind the generic routing contract."""

    base_url = "https://api.vobiz.ai/api/v1"

    def __init__(self, auth_id: str, auth_token: str, *, timeout_seconds: float = 12):
        if not auth_id or not auth_token:
            raise ValueError("Vobiz account credentials are required")
        self.auth_id, self.auth_token = auth_id, auth_token
        self.timeout_seconds = timeout_seconds

    def _request(self, method: str, path: str, payload: dict | None = None, *, operation: str) -> dict:
        data = json.dumps(payload, separators=(",", ":")).encode() if payload is not None else None
        request = Request(
            f"{self.base_url}/Account/{quote(self.auth_id, safe='')}/{path}",
            data=data,
            headers={"X-Auth-ID": self.auth_id, "X-Auth-Token": self.auth_token,
                     "Accept": "application/json", "Content-Type": "application/json"},
            method=method,
        )
        opener = build_opener(_NoRedirect(), ProxyHandler({}))
        try:
            with opener.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            # Keep the provider operation visible in logs without recording
            # the phone number, credentials, or provider response body.
            logger.warning("vobiz_api_request_failed operation=%s method=%s status=%s",
                           operation, method, status)
            if status == 404:
                raise InboundRoutingError("vobiz_number_or_application_not_found") from None
            raise InboundRoutingError(f"vobiz_http_{status}") from None
        except (URLError, OSError, TimeoutError):
            raise InboundRoutingError("vobiz_transport_failure") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise InboundRoutingError("vobiz_response_too_large")
        if not raw:
            return {}
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError):
            raise InboundRoutingError("vobiz_invalid_response") from None
        if not isinstance(result, dict):
            raise InboundRoutingError("vobiz_invalid_response")
        return result

    def create_application(self, name: str, answer_url: str, hangup_url: str) -> str:
        response = self._request("POST", "Application/", {
            "app_name": name[:100], "application_type": "XML",
            "answer_url": answer_url, "answer_method": "POST",
            "hangup_url": hangup_url, "hangup_method": "POST",
        }, operation="create_application")
        application = response.get("application") if isinstance(response.get("application"), dict) else response
        application_id = application.get("app_id") or application.get("application_id")
        if not isinstance(application_id, (str, int)) or not str(application_id):
            raise InboundRoutingError("vobiz_application_id_missing")
        return str(application_id)

    def current_application_id(self, number: str) -> str | None:
        # Provider inventory exposes application_id; fetching it at assignment
        # time makes the overwrite check fresh instead of relying on a UI cache.
        offset = 0
        match = None
        for _ in range(100):
            response = self._request("GET", f"numbers?limit=100&offset={offset}",
                                     operation="list_numbers")
            items = response.get("items")
            if not isinstance(items, list):
                raise InboundRoutingError("vobiz_invalid_number_inventory")
            match = next((item for item in items if isinstance(item, dict)
                          and item.get("e164") == number), None)
            if match is not None or not items:
                break
            offset += len(items)
        if match is None:
            raise InboundRoutingError("vobiz_number_not_in_account")
        application = match.get("application")
        application_id = match.get("application_id")
        if application_id is None and isinstance(application, dict):
            application_id = application.get("app_id") or application.get("id")
        return str(application_id) if application_id not in (None, "") else None

    def assign_number(self, number: str, application_id: str) -> None:
        self._request("POST", f"numbers/{quote(number, safe='')}/application",
                      {"application_id": str(application_id)}, operation="attach_application")

    def detach_number(self, number: str) -> None:
        # Vobiz's number API unlinks an application with DELETE on this
        # resource. The unlink_application flag belongs to its MCP wrapper,
        # not the underlying HTTP API.
        self._request("DELETE", f"numbers/{quote(number, safe='')}/application",
                      operation="detach_application")

    def restore_number(self, number: str, application_id: str | None) -> None:
        if application_id:
            self.assign_number(number, application_id)
        else:
            self.detach_number(number)

    def delete_application(self, application_id: str) -> None:
        self._request("DELETE", f"Application/{quote(application_id, safe='')}/",
                      operation="delete_application")


class InboundRoutingService:
    def __init__(self, store: InboundRoutingStore):
        self.store = store

    def assign(self, provider_id: str, adapter, account_id: str, number_id: str, number: str,
               answer_url: str, hangup_url: str, allow_override: bool) -> bool:
        current = adapter.current_application_id(number)
        managed_id = self.store.application_id(account_id)
        existing = self.store.number_assignment(account_id, number_id)
        previous = existing["previous_application_id"] if existing else (
            None if current and current == managed_id else current
        )
        if current and current != managed_id and not allow_override:
            logger.info("inbound_route_conflict provider=%s account_ref=%s phase=preflight",
                        provider_id, account_id)
            raise InboundRoutingConflict(current)
        if not managed_id:
            managed_id = adapter.create_application("ChiefVoice inbound", answer_url, hangup_url)
            self.store.save_application_id(account_id, managed_id)
        if current != managed_id:
            self.store.save_number_assignment(account_id, number_id, previous, managed_id, "pending")
            adapter.assign_number(number, managed_id)
        if adapter.current_application_id(number) != managed_id:
            raise InboundRoutingError("inbound_route_assignment_unverified")
        self.store.save_number_assignment(account_id, number_id, previous, managed_id, "active")
        logger.info("inbound_route_assignment provider=%s account_ref=%s phase=assign result=active",
                    provider_id, account_id)
        return current != managed_id

    def release(self, provider_id: str, adapter, account_id: str, number_id: str, number: str) -> None:
        assignment = self.store.number_assignment(account_id, number_id)
        managed_id = (assignment["managed_application_id"] if assignment
                      else self.store.application_id(account_id))
        current = adapter.current_application_id(number)

        if assignment:
            expected = assignment.get("previous_application_id")
            if current == assignment["managed_application_id"]:
                try:
                    adapter.restore_number(number, expected)
                except InboundRoutingError as exc:
                    if expected and exc.code in {
                        "vobiz_number_or_application_not_found", "vobiz_http_400",
                    }:
                        # The prior application may have been removed in the
                        # Vobiz console since this assignment was recorded.
                        # Vobiz can report an unknown application as 400, so
                        # clear our route instead of leaving it attached.
                        adapter.detach_number(number)
                        expected = None
                    elif not expected and exc.code == "vobiz_number_or_application_not_found":
                        # Treat an already-detached route as success only when
                        # a fresh inventory read confirms the number has no app.
                        if adapter.current_application_id(number) is not None:
                            raise
                    else:
                        raise
            elif current != expected:
                # Another Vobiz change happened after ChiefVoice assigned the
                # number. Preserve that external route instead of overwriting it.
                logger.info("inbound_route_assignment provider=%s account_ref=%s phase=release result=external_route_preserved",
                            provider_id, account_id)
                expected = current
        elif managed_id and current == managed_id:
            # Older/partially reconciled assignments can lack a per-number
            # record even though the account-managed ChiefVoice app is known.
            # In that case detach only our own application from this number.
            expected = None
            adapter.detach_number(number)
        else:
            # No local assignment and no evidence that this number uses our
            # managed app. Do not touch a customer-owned Vobiz application.
            logger.info("inbound_route_assignment provider=%s account_ref=%s phase=release result=no_managed_binding",
                        provider_id, account_id)
            return

        verified = False
        for delay in (0, 0.2, 0.4, 0.8):
            if delay:
                time.sleep(delay)
            if adapter.current_application_id(number) == expected:
                verified = True
                break
        if not verified:
            raise InboundRoutingError("inbound_route_release_unverified")

        if assignment:
            self.store.delete_number_assignment(account_id, number_id)
        if managed_id and self.store.active_number_count(account_id) == 0:
            try:
                adapter.delete_application(managed_id)
                self.store.delete_application_id(account_id)
                logger.info("inbound_route_assignment provider=%s account_ref=%s phase=application_cleanup result=deleted",
                            provider_id, account_id)
            except InboundRoutingError as exc:
                # The application may have been manually attached elsewhere;
                # Vobiz rejects deletion while references remain. It is safe
                # to keep the reusable application record for later cleanup.
                logger.info("inbound_route_assignment provider=%s account_ref=%s phase=application_cleanup result=deferred error_code=%s",
                            provider_id, account_id, exc.code)
        logger.info("inbound_route_assignment provider=%s account_ref=%s phase=release result=complete",
                    provider_id, account_id)

    def rollback(self, adapter, account_id: str, number_id: str, number: str) -> None:
        assignment = self.store.number_assignment(account_id, number_id)
        if assignment:
            adapter.restore_number(number, assignment.get("previous_application_id"))
            self.store.delete_number_assignment(account_id, number_id)

    def cleanup_unused_application(self, provider_id: str, adapter, account_id: str) -> None:
        application_id = self.store.application_id(account_id)
        if not application_id or self.store.active_number_count(account_id):
            return
        try:
            adapter.delete_application(application_id)
            self.store.delete_application_id(account_id)
            logger.info("inbound_route_assignment provider=%s account_ref=%s phase=application_cleanup result=deleted",
                        provider_id, account_id)
        except InboundRoutingError as exc:
            logger.info("inbound_route_assignment provider=%s account_ref=%s phase=application_cleanup result=deferred error_code=%s",
                        provider_id, account_id, exc.code)
