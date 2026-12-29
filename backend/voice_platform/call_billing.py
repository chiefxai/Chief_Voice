"""Pre-call customer credit checks based on configured customer-facing rates."""

import asyncio
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .pricing_units import customer_units_per_call_second, is_call_time_unit
from .telephony_billing import pulse_billable_seconds


@dataclass(frozen=True)
class InsufficientCallBalance(Exception):
    balance: Decimal
    required_balance: Decimal
    currency: str


def estimated_customer_call_minute(pricing: dict, agent: dict | None, *,
                                   telephony_provider: str | None = None,
                                   telephony_direction: str | None = None) -> Decimal:
    """Return the configured customer charge for one active call minute.

    AI entries are included only when their customer unit is active call time;
    token and character units remain billed from their actual measured usage.
    Provider cost fields are deliberately not used here.
    """
    rates = pricing.get("rates", [])
    total = Decimal(0)
    model_keys: set[tuple[str, str, str]] = set()
    if agent:
        for category, default_provider, default_model in (
            ("stt", "sherpa", "indicconformer-ta-ctc-int8"),
            ("tts", "chiefvoice", ""),
            ("llm", "gcp", ""),
        ):
            provider = str(agent.get(f"{category}_provider") or default_provider)
            model = str(agent.get(f"{category}_model") or default_model)
            if model:
                model_keys.add((category, provider, model))

    for rate in rates:
        if (rate.get("category"), rate.get("provider_id"), rate.get("model_id")) not in model_keys:
            continue
        unit = rate.get("customer_unit")
        price = rate.get("customer_price")
        if price in (None, "") or not is_call_time_unit(unit):
            continue
        try:
            amount = Decimal(str(price))
            per_second = customer_units_per_call_second(unit)
        except (InvalidOperation, ValueError):
            continue
        if amount.is_finite() and amount > 0:
            total += amount * per_second * 60

    if telephony_provider and telephony_direction in {"inbound", "outbound"}:
        metric = f"{telephony_direction}_minute"
        rate = next((item for item in rates
                     if item.get("category") == "telephony"
                     and item.get("provider_id") == telephony_provider
                     and item.get("metric") == metric), None)
        if rate and rate.get("customer_price") not in (None, ""):
            try:
                amount = Decimal(str(rate["customer_price"]))
                billed_seconds = pulse_billable_seconds(
                    60, rate.get("first_pulse_seconds"), rate.get("incremental_pulse_seconds"),
                )
            except (InvalidOperation, TypeError, ValueError):
                amount = Decimal(0)
                billed_seconds = 0
            if amount.is_finite() and amount > 0 and billed_seconds > 0:
                total += amount * Decimal(billed_seconds) / 60
    return total


async def ensure_call_credit(state, workspace_id: str, agent: dict | None, *,
                             telephony_provider: str | None = None,
                             telephony_direction: str | None = None) -> None:
    """Require a positive account balance, plus two minutes of priced call usage.

    Calls with only post-call token/character pricing cannot be estimated up
    front, but an empty or negative account must never be admitted on that
    basis. The smallest supported ledger amount is the fallback threshold.
    """
    pricing = await asyncio.to_thread(state.platform_pricing.get)
    minute_price = estimated_customer_call_minute(
        pricing, agent, telephony_provider=telephony_provider,
        telephony_direction=telephony_direction,
    )
    currency = str(pricing.get("currency") or "USD").upper()
    required_balance = max(Decimal("0.00000001"), minute_price * 2)
    account_id = await asyncio.to_thread(
        state.workspace_access.credit_account_for_workspace, workspace_id,
    )
    summary = await asyncio.to_thread(state.credit_ledger.summary, account_id or workspace_id)
    current = next((item for item in summary.get("balances", [])
                    if item.get("currency") == currency), None)
    balance = Decimal(str((current or {}).get("balance", 0)))
    if balance < required_balance:
        raise InsufficientCallBalance(balance, required_balance, currency)
