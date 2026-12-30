"""Read-only Vobiz number, usage, and cost adapter."""

import asyncio
from datetime import date
import json
import math
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .telephony_providers import (
    ProviderAccountSnapshot, ProviderBalanceSnapshot, ProviderConcurrencySnapshot,
    ProviderDetailsError, ProviderNumber, ProviderUsageRecord,
)

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_PAGES = 100


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        parsed = float(value.strip() if isinstance(value, str) else value)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def _seconds(value: object) -> int | None:
    parsed = _number(value)
    if parsed is None:
        return None
    integer = int(parsed)
    return integer if integer == parsed else None


def _string(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _unwrap_list(payload: object, key: str) -> tuple[list[dict], int | None]:
    if not isinstance(payload, dict):
        raise ProviderDetailsError("vobiz_invalid_response")
    items = payload.get(key)
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ProviderDetailsError("vobiz_invalid_response")
    total = payload.get("total")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        total = None
    return items, total


class VobizDetails:
    """Fetch owned numbers and provider CDRs using Vobiz's read APIs.

    Requests are authenticated only to the fixed Vobiz HTTPS origin. Redirects
    and ambient proxies are disabled so account credentials cannot be forwarded
    to another host.
    """

    base_url = "https://api.vobiz.ai/api/v1"

    def __init__(self, auth_id: str, auth_token: str, *, timeout_seconds: float = 12):
        if not auth_id or not auth_token:
            raise ValueError("Vobiz account credentials are required")
        if not 0 < timeout_seconds <= 60:
            raise ValueError("Invalid Vobiz request timeout")
        self.auth_id = auth_id
        self.auth_token = auth_token
        self.timeout_seconds = timeout_seconds

    def _request(self, url: str) -> dict:
        request = Request(
            url,
            headers={
                "X-Auth-ID": self.auth_id,
                "X-Auth-Token": self.auth_token,
                "Accept": "application/json",
            },
            method="GET",
        )
        opener = build_opener(_NoRedirect(), ProxyHandler({}))
        try:
            with opener.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            raise ProviderDetailsError(f"vobiz_http_{status}") from None
        except (URLError, OSError, TimeoutError):
            raise ProviderDetailsError("vobiz_transport_failure") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderDetailsError("vobiz_response_too_large")
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise ProviderDetailsError("vobiz_invalid_response") from None
        if not isinstance(payload, dict):
            raise ProviderDetailsError("vobiz_invalid_response")
        return payload

    def _get(self, path: str, params: dict[str, str] | None = None) -> dict:
        query = urlencode(params or {})
        suffix = f"?{query}" if query else ""
        return self._request(
            f"{self.base_url}/Account/{quote(self.auth_id, safe='')}/{path}{suffix}"
        )

    def _get_account(self) -> dict:
        return self._request(f"{self.base_url}/auth/me")

    async def fetch_numbers(self) -> list[ProviderNumber]:
        return await asyncio.to_thread(self._fetch_numbers)

    def _fetch_numbers(self) -> list[ProviderNumber]:
        output: list[ProviderNumber] = []
        expected_total: int | None = None
        offset = 0
        for _ in range(MAX_PAGES):
            payload = self._get("numbers", {"limit": "100", "offset": str(offset)})
            items, total = _unwrap_list(payload, "items")
            if expected_total is None:
                expected_total = total
            output.extend(self._normalise_number(item) for item in items)
            if not items or (expected_total is not None and len(output) >= expected_total):
                return output
            offset += len(items)
        if expected_total is not None and len(output) < expected_total:
            raise ProviderDetailsError("vobiz_number_list_limit_exceeded")
        return output

    async def fetch_account_snapshot(self, currency_hint: str | None = None) -> ProviderAccountSnapshot:
        return await asyncio.to_thread(self._fetch_account_snapshot, currency_hint)

    def _fetch_account_snapshot(self, currency_hint: str | None) -> ProviderAccountSnapshot:
        issues: list[str] = []
        account: dict = {}
        concurrency_payload: dict = {}
        balance_payload: dict = {}

        try:
            account = self._get_account()
        except ProviderDetailsError:
            issues.append("account_details_unavailable")
        try:
            concurrency_payload = self._get("concurrency")
        except ProviderDetailsError:
            issues.append("concurrency_unavailable")

        pricing_tier = account.get("pricing_tier")
        if not isinstance(pricing_tier, dict):
            pricing_tier = {}
        currency = _string(pricing_tier.get("currency")) or _string(account.get("currency"))
        if not currency:
            currency = _string(currency_hint)
        if currency:
            currency = currency.upper()
            try:
                balance_payload = self._get(f"balance/{quote(currency, safe='')}")
            except ProviderDetailsError:
                issues.append("balance_unavailable")
        else:
            issues.append("balance_currency_unavailable")

        concurrency = None
        if concurrency_payload:
            concurrency = ProviderConcurrencySnapshot(
                active_calls=_seconds(concurrency_payload.get("concurrent_calls")),
                max_calls=_seconds(concurrency_payload.get("max_concurrent")),
                utilization_pct=_number(concurrency_payload.get("utilization_pct")),
                calls_per_second=_seconds(account.get("cps_limit")),
                base_calls_per_second=_seconds(account.get("base_cps_limit")),
                purchased_calls_per_second=_seconds(account.get("purchased_cps")),
                base_max_calls=_seconds(account.get("base_concurrent_calls_limit")),
                purchased_max_calls=_seconds(account.get("purchased_concurrent_calls")),
            )
        elif any(key in account for key in ("concurrent_calls_limit", "cps_limit")):
            concurrency = ProviderConcurrencySnapshot(
                max_calls=_seconds(account.get("concurrent_calls_limit")),
                calls_per_second=_seconds(account.get("cps_limit")),
                base_calls_per_second=_seconds(account.get("base_cps_limit")),
                purchased_calls_per_second=_seconds(account.get("purchased_cps")),
                base_max_calls=_seconds(account.get("base_concurrent_calls_limit")),
                purchased_max_calls=_seconds(account.get("purchased_concurrent_calls")),
            )

        balance = None
        if balance_payload and currency:
            balance = ProviderBalanceSnapshot(
                currency=_string(balance_payload.get("currency")) or currency,
                balance=_number(balance_payload.get("balance")),
                available_balance=_number(balance_payload.get("available_balance")),
                reserved_amount=_number(balance_payload.get("reserved_funds")),
                promotional_balance=_number(balance_payload.get("promotional_balance")),
                promotional_reserved_amount=_number(balance_payload.get("promotional_reserved_balance")),
                credit_limit=_number(balance_payload.get("credit_limit")),
                credit_limit_type=_string(balance_payload.get("credit_limit_type")),
                low_balance_threshold=_number(balance_payload.get("low_balance_threshold")),
                is_postpaid=(balance_payload.get("is_postpaid")
                             if isinstance(balance_payload.get("is_postpaid"), bool)
                             else account.get("postpaid") if isinstance(account.get("postpaid"), bool) else None),
                status=_string(balance_payload.get("status")),
            )

        is_active = account.get("is_active") if isinstance(account.get("is_active"), bool) else None
        return ProviderAccountSnapshot(
            account_type=_string(account.get("account_type")),
            country=_string(account.get("country")),
            status="active" if is_active else "inactive" if is_active is False else None,
            is_active=is_active,
            is_verified=account.get("is_verified") if isinstance(account.get("is_verified"), bool) else None,
            is_trial=account.get("is_trial_account") if isinstance(account.get("is_trial_account"), bool) else None,
            currency=currency,
            concurrency=concurrency,
            balance=balance,
            issues=tuple(issues),
        )

    @staticmethod
    def _normalise_number(item: dict) -> ProviderNumber:
        number = _string(item.get("e164"))
        if not number:
            raise ProviderDetailsError("vobiz_invalid_number_record")
        capabilities = item.get("capabilities")
        if isinstance(capabilities, dict):
            names = tuple(sorted(str(key) for key, enabled in capabilities.items() if enabled is True))
        elif isinstance(capabilities, list):
            names = tuple(sorted(str(value) for value in capabilities if isinstance(value, str)))
        else:
            names = ()
        return ProviderNumber(
            id=_string(item.get("id")) or number,
            number=number,
            status=_string(item.get("status")) or "unknown",
            currency=_string(item.get("currency")),
            setup_cost=_number(item.get("setup_fee")),
            monthly_cost=_number(item.get("monthly_fee")),
            capabilities=names,
            purchased_at=_string(item.get("purchased_at")),
            next_billing_at=_string(item.get("next_billing_date")),
            application_id=_string(item.get("application_id")) or (
                _string(item.get("application", {}).get("app_id"))
                if isinstance(item.get("application"), dict) else None
            ),
            application_name=_string(item.get("application", {}).get("app_name"))
            if isinstance(item.get("application"), dict) else None,
        )

    async def fetch_usage(self, start_date: str, end_date: str) -> list[ProviderUsageRecord]:
        try:
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
        except (TypeError, ValueError):
            raise ValueError("Usage dates must use YYYY-MM-DD") from None
        if end < start or (end - start).days > 90:
            raise ValueError("Choose a date range of up to 90 days")
        return await asyncio.to_thread(self._fetch_usage, start.isoformat(), end.isoformat())

    async def fetch_call_cost(self, provider_call_id: str, start_date: str,
                              end_date: str) -> ProviderUsageRecord | None:
        records = await self.fetch_usage(start_date, end_date)
        return next((record for record in records if record.id == provider_call_id), None)

    def _fetch_usage(self, start_date: str, end_date: str) -> list[ProviderUsageRecord]:
        output: list[ProviderUsageRecord] = []
        expected_total: int | None = None
        for page in range(1, MAX_PAGES + 1):
            payload = self._get("cdr", {
                "start_date": start_date,
                "end_date": end_date,
                "page": str(page),
                "per_page": "100",
            })
            items, _ = _unwrap_list(payload, "data")
            pagination = payload.get("pagination")
            if isinstance(pagination, dict):
                total = pagination.get("total")
                if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
                    expected_total = total
            output.extend(self._normalise_usage(item) for item in items)
            if not items or (expected_total is not None and len(output) >= expected_total):
                return output
        if expected_total is not None and len(output) < expected_total:
            raise ProviderDetailsError("vobiz_usage_list_limit_exceeded")
        return output

    @staticmethod
    def _normalise_usage(item: dict) -> ProviderUsageRecord:
        identifier = _string(item.get("uuid")) or _string(item.get("id"))
        if not identifier:
            raise ProviderDetailsError("vobiz_invalid_usage_record")
        direction = _string(item.get("call_direction")) or _string(item.get("direction")) or "unknown"
        total_cost = item.get("total_cost")
        if total_cost is None or total_cost == "":
            total_cost = item.get("cost")
        return ProviderUsageRecord(
            id=identifier,
            direction=direction,
            from_number=_string(item.get("caller_id_number")),
            to_number=_string(item.get("destination_number")),
            started_at=_string(item.get("start_time")) or _string(item.get("start_stamp")),
            duration_seconds=_seconds(item.get("duration")),
            billable_seconds=_seconds(item.get("billsec")),
            cost=_number(total_cost),
            currency=_string(item.get("currency")),
        )
