"""Customer billing units and conversions from metered provider quantities."""

from decimal import Decimal


_CALL_TIME_OPTIONS: tuple[tuple[str, str, Decimal], ...] = (
    ("call_second", "Active call second", Decimal(1)),
    ("call_minute", "Active call minute", Decimal(1) / Decimal(60)),
)

_UNIT_OPTIONS: dict[str, tuple[tuple[str, str, Decimal], ...]] = {
    "audio_minute": (("minute", "Minute", Decimal(1)),
                     ("second", "Second", Decimal(60))),
    "characters_1000": (("character", "Character", Decimal(1000)),
                        ("1000_characters", "1,000 characters", Decimal(1))),
    "input_tokens_1m": (("token", "Token", Decimal(1)),
                        ("1000_tokens", "1,000 tokens", Decimal("0.001")),
                        ("1m_tokens", "1 million tokens", Decimal("0.000001"))),
    "output_tokens_1m": (("token", "Token", Decimal(1)),
                         ("1000_tokens", "1,000 tokens", Decimal("0.001")),
                         ("1m_tokens", "1 million tokens", Decimal("0.000001"))),
}

_DEFAULT_UNITS = {
    "audio_minute": "minute",
    "characters_1000": "1000_characters",
    "input_tokens_1m": "1m_tokens",
    "output_tokens_1m": "1m_tokens",
}


def customer_unit_options(metric: str) -> list[dict[str, str]]:
    options = (*_UNIT_OPTIONS.get(metric, ()), *_CALL_TIME_OPTIONS)
    return [{"value": value, "label": label} for value, label, _ in options]


def normalize_customer_unit(metric: str, unit: object = None) -> str:
    options = _UNIT_OPTIONS.get(metric)
    if not options:
        raise ValueError(f"Customer pricing units are not supported for metric {metric}")
    selected = str(unit or _DEFAULT_UNITS[metric])
    if selected not in ({value for value, _, _ in options} | {value for value, _, _ in _CALL_TIME_OPTIONS}):
        raise ValueError(f"Choose a valid customer usage unit for {metric}")
    return selected


def is_call_time_unit(unit: object) -> bool:
    return unit in {value for value, _, _ in _CALL_TIME_OPTIONS}


def customer_units_per_call_second(unit: object) -> Decimal:
    selected = str(unit)
    for value, _, scale in _CALL_TIME_OPTIONS:
        if selected == value:
            return scale
    raise ValueError("Choose an active call time unit")


def customer_units_per_provider_unit(metric: str, unit: object = None) -> Decimal | None:
    if metric == "ai_call_seconds" and unit is None:
        # Compatibility with historical aggregate per-minute ledger entries.
        return Decimal(1) / Decimal(60)
    selected = normalize_customer_unit(metric, unit)
    if is_call_time_unit(selected):
        return None
    return next(scale for value, _, scale in _UNIT_OPTIONS[metric] if value == selected)


def default_customer_unit(metric: str) -> str | None:
    return _DEFAULT_UNITS.get(metric)
