"""Provider pulse rules for customer-facing carrier billing."""

def pulse_billable_seconds(
    duration_seconds: int | None,
    first_pulse_seconds: int | None,
    incremental_pulse_seconds: int | None,
) -> int | None:
    """Round connected duration using a provider's first and following pulses.

    A first pulse of 60 and following pulse of 6 bills 42 seconds as 60, and
    64 seconds as 66. Configure 6/6 for providers that bill six-second pulses
    from the start of the call.
    """
    if duration_seconds is None:
        return None
    if duration_seconds <= 0:
        return 0
    first = first_pulse_seconds or 60
    increment = incremental_pulse_seconds or 60
    if first <= 0 or increment <= 0:
        raise ValueError("Telephony pulse durations must be positive")
    if duration_seconds <= first:
        return first
    remaining = duration_seconds - first
    return first + ((remaining + increment - 1) // increment) * increment
