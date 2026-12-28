"""Admission policy shared by telephony providers and media routes."""

import time
import asyncio
from dataclasses import dataclass
from .telemetry import count, observe, span

PlanLimit = int | str


def parse_plan_limit(value: str) -> PlanLimit:
    normalized = value.strip().lower()
    if normalized in {"unknown", "unlimited"}:
        return normalized
    if not normalized.isascii() or not normalized.isdecimal():
        raise ValueError("Carrier capacity must be a nonnegative integer, unknown, or unlimited")
    return int(normalized)


@dataclass(frozen=True, slots=True)
class CarrierAccount:
    provider: str
    reference: str
    limit: PlanLimit

    @property
    def key(self) -> tuple[str, str]:
        return (self.provider, self.reference)


@dataclass(frozen=True, slots=True)
class CallRoute:
    name: str
    account: CarrierAccount | None
    runtime: str
    limit: PlanLimit = "unlimited"
    customer_id: str = "default"
    customer_limit: PlanLimit = "unlimited"
    number_id: str | None = None
    number_limit: PlanLimit = "unlimited"
    channel: str = "telephony"
    capacity_account_id: str | None = None
    capacity_account_limit: PlanLimit = "unlimited"


def same_route(left: CallRoute, right: CallRoute) -> bool:
    """A reservation keeps its route identity when limits change."""
    return (left.name, left.customer_id, left.number_id, left.channel, left.runtime,
            left.account.key if left.account else None, left.capacity_account_id) == (
                right.name, right.customer_id, right.number_id, right.channel, right.runtime,
                right.account.key if right.account else None, right.capacity_account_id)


@dataclass(slots=True)
class Reservation:
    route: CallRoute
    expires_at: float | None
    active: bool = False


class CallCapacity:
    """One process owns these slots. Methods run synchronously on its event loop."""

    def __init__(self, platform_limit: int, runtime_limits: dict[str, int], reservation_seconds: float = 15):
        if platform_limit < 0 or any(limit < 0 for limit in runtime_limits.values()):
            raise ValueError("Platform and runtime capacity must be nonnegative")
        self.platform_limit = platform_limit
        self.runtime_limits = dict(runtime_limits)
        self.reservation_seconds = reservation_seconds
        self.reservations: dict[str, Reservation] = {}

    def _expire_pending(self) -> None:
        now = time.monotonic()
        for session_id, reservation in list(self.reservations.items()):
            if reservation.expires_at is not None and reservation.expires_at <= now:
                del self.reservations[session_id]

    def _scopes(self, route: CallRoute) -> dict:
        reservations = self.reservations.values()
        account_key = route.account.key if route.account else None
        scopes = {
            "customer": {
                "used": sum(x.route.customer_id == route.customer_id for x in reservations),
                "limit": route.customer_limit,
            },
            "route": {
                "used": sum(
                    x.route.customer_id == route.customer_id and x.route.account == route.account
                    and x.route.number_id == route.number_id and x.route.name == route.name
                    for x in reservations
                ),
                "limit": route.limit,
            },
            "runtime": {
                "used": sum(x.route.runtime == route.runtime for x in reservations),
                "limit": self.runtime_limits[route.runtime],
            },
            "platform": {"used": len(reservations), "limit": self.platform_limit},
        }
        if route.capacity_account_id is not None:
            scopes["account"] = {
                "used": sum(x.route.capacity_account_id == route.capacity_account_id for x in reservations),
                "limit": route.capacity_account_limit,
            }
        if route.account is not None:
            scopes["provider_account"] = {
                "used": sum(x.route.account is not None and x.route.account.key == account_key for x in reservations),
                "limit": route.account.limit,
            }
        if route.number_id is not None:
            scopes["number"] = {
                "used": sum(x.route.number_id == route.number_id and x.route.customer_id == route.customer_id for x in reservations),
                "limit": route.number_limit,
            }
        return scopes

    def reserve(self, session_id: str, route: CallRoute, *, reservation_seconds: float | None = None) -> str | None:
        """Return a blocking scope, or reserve a slot and return None."""
        self._expire_pending()
        previous = self.reservations.get(session_id)
        if previous:
            return None if same_route(previous.route, route) else "route_conflict"
        for name, scope in self._scopes(route).items():
            limit = scope["limit"]
            if isinstance(limit, int) and scope["used"] >= limit:
                return name
        hold = self.reservation_seconds if reservation_seconds is None else reservation_seconds
        self.reservations[session_id] = Reservation(route, time.monotonic() + hold)
        return None

    def activate(self, session_id: str, route: CallRoute) -> bool:
        """Consume an outstanding reservation exactly once."""
        self._expire_pending()
        reservation = self.reservations.get(session_id)
        if reservation is None or not same_route(reservation.route, route) or reservation.active:
            return False
        reservation.expires_at = None
        reservation.active = True
        return True

    def reserve_many(self, session_ids: tuple[str, ...], route: CallRoute) -> str | None:
        """Atomically acquire a batch or acquire no slots."""
        self._expire_pending()
        if len(set(session_ids)) != len(session_ids):
            return "duplicate_reservation"
        if any(sid in self.reservations and not same_route(self.reservations[sid].route, route) for sid in session_ids):
            return "route_conflict"
        new = tuple(sid for sid in session_ids if sid not in self.reservations)
        for name, scope in self._scopes(route).items():
            if isinstance(scope["limit"], int) and scope["used"] + len(new) > scope["limit"]:
                return name
        # Outbound calls occupy a slot until a definite failure or hangup.
        for sid in new:
            self.reservations[sid] = Reservation(route, None)
        return None

    def bind(self, reservation_id: str, session_id: str, route: CallRoute) -> bool:
        self._expire_pending()
        if session_id in self.reservations:
            existing = self.reservations[session_id]
            if not same_route(existing.route, route):
                return False
            duplicate = self.reservations.get(reservation_id)
            if reservation_id != session_id and duplicate is not None and same_route(duplicate.route, route) and not duplicate.active:
                del self.reservations[reservation_id]
            return True
        reserved = self.reservations.get(reservation_id)
        if reserved is None or not same_route(reserved.route, route) or reserved.active:
            return False
        existing = self.reservations.get(session_id)
        if existing is not None:
            if not same_route(existing.route, route):
                return False
            del self.reservations[reservation_id]
            return True
        self.reservations[session_id] = self.reservations.pop(reservation_id)
        return True

    def restore(self, reservation_id: str, route: CallRoute) -> None:
        """Recover a known or uncertain carrier call without granting new capacity."""
        self.reservations.setdefault(reservation_id, Reservation(route, None))

    def media_closed(self, session_id: str) -> None:
        # A closed media bridge cannot use runtime capacity. Keeping an
        # inactive, non-expiring reservation would consume a slot forever if
        # the carrier hangup callback never arrives.
        self.reservations.pop(session_id, None)

    def release(self, session_id: str, *, pending_only: bool = False) -> None:
        reservation = self.reservations.get(session_id)
        if reservation is not None and (not pending_only or not reservation.active):
            del self.reservations[session_id]

    def reconcile_active(self, active_session_ids: set[str], stale_session_ids: set[str] | None = None) -> int:
        """Drop active leases for sessions that the durable call store says ended."""
        stale = [session_id for session_id, item in self.reservations.items()
                 if item.active and session_id not in active_session_ids]
        stale.extend(session_id for session_id in (stale_session_ids or set())
                     if session_id in self.reservations)
        stale = list(set(stale))
        for session_id in stale:
            del self.reservations[session_id]
        return len(stale)

    def status(self, route: CallRoute) -> dict:
        self._expire_pending()
        scopes = self._scopes(route)
        available = min(
            max(0, scope["limit"] - scope["used"])
            for scope in scopes.values()
            if isinstance(scope["limit"], int)
        )
        active = sum(reservation.active for reservation in self.reservations.values())
        return {
            "provider": route.account.provider if route.account else None,
            "provider_account": route.account.reference if route.account else None,
            "customer_id": route.customer_id,
            "number_id": route.number_id,
            "channel": route.channel,
            "route": route.name,
            "runtime": route.runtime,
            "scopes": scopes,
            "available": available,
            "active": active,
            "pending": len(self.reservations) - active,
        }


async def capacity_call(capacity, method: str, *args, **kwargs):
    """Run a shared-store capacity operation without blocking the API loop.

    The in-process backend is intentionally synchronous and tiny. Remote stores
    opt into a worker thread so network delays cannot stall active media tasks.
    """
    operation = getattr(capacity, method)
    started = time.perf_counter()
    with span("voice.capacity.operation", {"voice.capacity.operation": method}):
        if getattr(capacity, "blocking", False):
            result = await asyncio.to_thread(operation, *args, **kwargs)
        else:
            result = operation(*args, **kwargs)
    if method in {"reserve", "reserve_many"}:
        outcome = "rejected" if isinstance(result, str) else "accepted"
    elif method == "activate":
        outcome = "accepted" if result else "rejected"
    else:
        outcome = "ok"
    observe("voice.capacity.operation.duration", (time.perf_counter() - started) * 1000,
            attributes={"voice.capacity.operation": method, "voice.outcome": outcome})
    count("voice.capacity.operations", attributes={"voice.capacity.operation": method, "voice.outcome": outcome})
    if method == "status" and isinstance(result, dict):
        dimensions = {
            "voice.channel": result.get("channel", "unknown"),
            "voice.provider": result.get("provider") or "direct",
        }
        for scope_name, scope in result.get("scopes", {}).items():
            if not isinstance(scope, dict):
                continue
            used = scope.get("used")
            limit = scope.get("limit")
            attributes = {**dimensions, "voice.capacity.scope": scope_name}
            if isinstance(used, int) and not isinstance(used, bool):
                observe("voice.capacity.scope.used", used, unit="{call}", attributes=attributes)
            if isinstance(limit, int) and not isinstance(limit, bool):
                observe("voice.capacity.scope.limit", limit, unit="{call}", attributes=attributes)
                if isinstance(used, int) and not isinstance(used, bool):
                    observe("voice.capacity.scope.available", max(0, limit - used),
                            unit="{call}", attributes=attributes)
        for field in ("active", "pending", "available"):
            value = result.get(field)
            if isinstance(value, int) and not isinstance(value, bool):
                observe(f"voice.capacity.{field}", value, unit="{call}", attributes=dimensions)
    return result
