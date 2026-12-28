"""Atomic cross-worker concurrency admission using one Redis hash.

The configured call volume is small compared with media traffic, so one Lua
script scans active reservations and applies all scope limits atomically. Audio
never passes through this store. Keeping one Redis key also works with Redis
Cluster and avoids partially acquired multi-scope limits.
"""

from __future__ import annotations

import json
import time
from typing import Any

from .capacity import CallRoute


# Limits may change while an existing reservation is connecting. Compare the
# route identity independently of its admission-time limits.
_SAME_ROUTE = r"""
local function same_route(left, right)
  if left == right then return true end
  local a, b = cjson.decode(left), cjson.decode(right)
  for _, key in ipairs({'route', 'customer', 'number', 'channel', 'runtime', 'account'}) do
    if cjson.encode(a[key]) ~= cjson.encode(b[key]) then return false end
  end
  return true
end
"""


_RESERVE = r"""
local rows = redis.call('HGETALL', KEYS[1])
local now = tonumber(ARGV[1])
for i = 1, #rows, 2 do
  local item = cjson.decode(rows[i + 1])
  if not item.active and item.expires_at and item.expires_at > 0 and item.expires_at <= now then
    redis.call('HDEL', KEYS[1], rows[i])
  end
end
local id, signature = ARGV[2], ARGV[3]
local previous = redis.call('HGET', KEYS[1], id)
if previous then
  local item = cjson.decode(previous)
  if not same_route(item.route, signature) then return {0, 'route_conflict'} end
  return {1, ''}
end
local definitions = cjson.decode(ARGV[5])
local used = {}
rows = redis.call('HGETALL', KEYS[1])
for i = 2, #rows, 2 do
  local item = cjson.decode(rows[i])
  for _, scope in ipairs(item.scopes) do
    used[scope.key] = (used[scope.key] or 0) + 1
  end
end
for _, scope in ipairs(definitions) do
  if type(scope.limit) == 'number' and (used[scope.key] or 0) >= scope.limit then
    return {0, scope.name}
  end
end
local item = {route=signature, scopes=definitions, active=false, expires_at=tonumber(ARGV[4])}
redis.call('HSET', KEYS[1], id, cjson.encode(item))
return {1, ''}
"""


_RESERVE_MANY = r"""
local rows = redis.call('HGETALL', KEYS[1])
local now = tonumber(ARGV[1])
for i = 1, #rows, 2 do
  local item = cjson.decode(rows[i + 1])
  if not item.active and item.expires_at and item.expires_at > 0 and item.expires_at <= now then
    redis.call('HDEL', KEYS[1], rows[i])
  end
end
local signature = ARGV[2]
local ids = cjson.decode(ARGV[3])
local definitions = cjson.decode(ARGV[4])
local new_count = 0
for _, id in ipairs(ids) do
  local previous = redis.call('HGET', KEYS[1], id)
  if previous then
    if not same_route(cjson.decode(previous).route, signature) then return {0, 'route_conflict'} end
  else
    new_count = new_count + 1
  end
end
local used = {}
rows = redis.call('HGETALL', KEYS[1])
for i = 2, #rows, 2 do
  local item = cjson.decode(rows[i])
  for _, scope in ipairs(item.scopes) do
    used[scope.key] = (used[scope.key] or 0) + 1
  end
end
for _, scope in ipairs(definitions) do
  if type(scope.limit) == 'number' and (used[scope.key] or 0) + new_count > scope.limit then
    return {0, scope.name}
  end
end
for _, id in ipairs(ids) do
  if redis.call('HEXISTS', KEYS[1], id) == 0 then
    redis.call('HSET', KEYS[1], id,
      cjson.encode({route=signature, scopes=definitions, active=false, expires_at=0}))
  end
end
return {1, ''}
"""


_BIND = r"""
local rows = redis.call('HGETALL', KEYS[1])
local now = tonumber(ARGV[1])
for i = 1, #rows, 2 do
  local item = cjson.decode(rows[i + 1])
  if not item.active and item.expires_at and item.expires_at > 0 and item.expires_at <= now then
    redis.call('HDEL', KEYS[1], rows[i])
  end
end
local old_id, new_id, signature = ARGV[2], ARGV[3], ARGV[4]
local old_value = redis.call('HGET', KEYS[1], old_id)
local new_value = redis.call('HGET', KEYS[1], new_id)
if new_value then
  if not same_route(cjson.decode(new_value).route, signature) then return 0 end
  if old_value then redis.call('HDEL', KEYS[1], old_id) end
  return 1
end
if not old_value then return 0 end
local item = cjson.decode(old_value)
if not same_route(item.route, signature) or item.active then return 0 end
redis.call('HSET', KEYS[1], new_id, old_value)
redis.call('HDEL', KEYS[1], old_id)
return 1
"""


_ACTIVATE = r"""
local rows = redis.call('HGETALL', KEYS[1])
local now = tonumber(ARGV[1])
for i = 1, #rows, 2 do
  local item = cjson.decode(rows[i + 1])
  if not item.active and item.expires_at and item.expires_at > 0 and item.expires_at <= now then
    redis.call('HDEL', KEYS[1], rows[i])
  end
end
local value = redis.call('HGET', KEYS[1], ARGV[2])
if not value then return 0 end
local item = cjson.decode(value)
if not same_route(item.route, ARGV[3]) or item.active then return 0 end
item.active = true
item.expires_at = 0
redis.call('HSET', KEYS[1], ARGV[2], cjson.encode(item))
return 1
"""


_RESTORE = r"""
local rows = redis.call('HGETALL', KEYS[1])
local now = tonumber(ARGV[1])
for i = 1, #rows, 2 do
  local item = cjson.decode(rows[i + 1])
  if not item.active and item.expires_at and item.expires_at > 0 and item.expires_at <= now then
    redis.call('HDEL', KEYS[1], rows[i])
  end
end
local previous = redis.call('HGET', KEYS[1], ARGV[2])
if previous then
  local item = cjson.decode(previous)
  if not same_route(item.route, ARGV[3]) then return 0 end
  local replacement = cjson.decode(ARGV[4])
  item.route = replacement.route
  item.scopes = replacement.scopes
  redis.call('HSET', KEYS[1], ARGV[2], cjson.encode(item))
  return 1
end
redis.call('HSET', KEYS[1], ARGV[2], ARGV[4])
return 1
"""


_CHANGE_ACTIVE = r"""
local value = redis.call('HGET', KEYS[1], ARGV[1])
if not value then return 0 end
local item = cjson.decode(value)
item.active = ARGV[2] == '1'
item.expires_at = 0
redis.call('HSET', KEYS[1], ARGV[1], cjson.encode(item))
return 1
"""


_RELEASE = r"""
local value = redis.call('HGET', KEYS[1], ARGV[1])
if not value then return 0 end
local item = cjson.decode(value)
if ARGV[2] == '1' and item.active then return 0 end
redis.call('HDEL', KEYS[1], ARGV[1])
return 1
"""


_RECONCILE_ACTIVE = r"""
local active = {}
for _, id in ipairs(cjson.decode(ARGV[1])) do active[id] = true end
local stale = {}
for _, id in ipairs(cjson.decode(ARGV[2])) do stale[id] = true end
local removed = 0
local rows = redis.call('HGETALL', KEYS[1])
for i = 1, #rows, 2 do
  local item = cjson.decode(rows[i + 1])
  if stale[rows[i]] or (item.active and not active[rows[i]]) then
    redis.call('HDEL', KEYS[1], rows[i])
    removed = removed + 1
  end
end
return removed
"""


_STATUS = r"""
local rows = redis.call('HGETALL', KEYS[1])
local now = tonumber(ARGV[1])
for i = 1, #rows, 2 do
  local item = cjson.decode(rows[i + 1])
  if not item.active and item.expires_at and item.expires_at > 0 and item.expires_at <= now then
    redis.call('HDEL', KEYS[1], rows[i])
  end
end
rows = redis.call('HGETALL', KEYS[1])
local used, active = {}, 0
for i = 2, #rows, 2 do
  local item = cjson.decode(rows[i])
  if item.active then active = active + 1 end
  for _, scope in ipairs(item.scopes) do
    used[scope.key] = (used[scope.key] or 0) + 1
  end
end
local defs = cjson.decode(ARGV[2])
local result = {active=active, pending=#rows / 2 - active, scopes={}}
for _, scope in ipairs(defs) do
  result.scopes[scope.name] = {used=used[scope.key] or 0, limit=scope.limit}
end
return cjson.encode(result)
"""

_RESERVE = _SAME_ROUTE + _RESERVE
_RESERVE_MANY = _SAME_ROUTE + _RESERVE_MANY
_BIND = _SAME_ROUTE + _BIND
_ACTIVATE = _SAME_ROUTE + _ACTIVATE
_RESTORE = _SAME_ROUTE + _RESTORE


class RedisCallCapacity:
    """CallCapacity-compatible Redis backend with Lua-atomic scope updates."""

    blocking = True

    def __init__(self, url: str, platform_limit: int, runtime_limits: dict[str, int],
                 reservation_seconds: float = 15, namespace: str = "voice-platform") -> None:
        try:
            import redis
        except ImportError as exc:  # pragma: no cover - selected only when configured
            raise RuntimeError("Install the redis package to use shared call capacity") from exc
        if platform_limit < 0 or any(limit < 0 for limit in runtime_limits.values()):
            raise ValueError("Platform and runtime capacity must be nonnegative")
        self.redis = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2,
                                          socket_timeout=2, health_check_interval=30)
        self.redis.ping()
        self.platform_limit = platform_limit
        self.runtime_limits = dict(runtime_limits)
        self.reservation_seconds = reservation_seconds
        if not namespace or any(char in namespace for char in "{}\r\n"):
            raise ValueError("Capacity namespace must be nonempty and cannot contain braces or newlines")
        self.key = f"{namespace}:{{capacity}}:reservations"

    @staticmethod
    def _definitions(route: CallRoute, platform_limit: int, runtime_limits: dict[str, int]) -> list[dict[str, Any]]:
        account = route.account
        items = [
            ("customer", ["customer", route.customer_id], route.customer_limit),
            ("route", ["route", route.customer_id, account.key if account else None,
                       route.number_id, route.name], route.limit),
            ("runtime", ["runtime", route.runtime], runtime_limits[route.runtime]),
            ("platform", ["platform"], platform_limit),
        ]
        if route.capacity_account_id is not None:
            items.append(("account", ["account", route.capacity_account_id], route.capacity_account_limit))
        if account is not None:
            items.append(("provider_account", ["provider_account", *account.key], account.limit))
        if route.number_id is not None:
            items.append(("number", ["number", route.customer_id, route.number_id], route.number_limit))
        return [
            {"name": name, "key": json.dumps(identity, separators=(",", ":")),
             "limit": limit if isinstance(limit, int) else limit}
            for name, identity, limit in items
        ]

    def _signature(self, route: CallRoute, definitions: list[dict[str, Any]]) -> str:
        return json.dumps({"route": route.name, "customer": route.customer_id,
                           "number": route.number_id, "channel": route.channel,
                           "account": route.account.key if route.account else None,
                           "capacity_account": route.capacity_account_id,
                           "runtime": route.runtime, "scopes": definitions},
                          sort_keys=True, separators=(",", ":"))

    @staticmethod
    def _now_ms() -> int:
        return round(time.time() * 1000)

    def reserve(self, session_id: str, route: CallRoute, *, reservation_seconds: float | None = None) -> str | None:
        hold = self.reservation_seconds if reservation_seconds is None else reservation_seconds
        if hold <= 0:
            raise ValueError("Reservation duration must be positive")
        definitions = self._definitions(route, self.platform_limit, self.runtime_limits)
        signature = self._signature(route, definitions)
        result = self.redis.eval(
            _RESERVE, 1, self.key, self._now_ms(), session_id, signature,
            self._now_ms() + round(hold * 1000), json.dumps(definitions, separators=(",", ":")),
        )
        return None if int(result[0]) == 1 else str(result[1])

    def reserve_many(self, session_ids: tuple[str, ...], route: CallRoute) -> str | None:
        if len(set(session_ids)) != len(session_ids):
            return "duplicate_reservation"
        definitions = self._definitions(route, self.platform_limit, self.runtime_limits)
        signature = self._signature(route, definitions)
        result = self.redis.eval(
            _RESERVE_MANY, 1, self.key, self._now_ms(), signature,
            json.dumps(session_ids, separators=(",", ":")),
            json.dumps(definitions, separators=(",", ":")),
        )
        return None if int(result[0]) == 1 else str(result[1])

    def bind(self, reservation_id: str, session_id: str, route: CallRoute) -> bool:
        definitions = self._definitions(route, self.platform_limit, self.runtime_limits)
        signature = self._signature(route, definitions)
        result = self.redis.eval(_BIND, 1, self.key, self._now_ms(), reservation_id, session_id, signature)
        return int(result) == 1

    def activate(self, session_id: str, route: CallRoute) -> bool:
        definitions = self._definitions(route, self.platform_limit, self.runtime_limits)
        signature = self._signature(route, definitions)
        result = self.redis.eval(_ACTIVATE, 1, self.key, self._now_ms(), session_id, signature)
        return int(result) == 1

    def restore(self, reservation_id: str, route: CallRoute) -> None:
        definitions = self._definitions(route, self.platform_limit, self.runtime_limits)
        signature = self._signature(route, definitions)
        value = json.dumps({"route": signature, "scopes": definitions, "active": True,
                            "expires_at": 0}, separators=(",", ":"))
        result = self.redis.eval(_RESTORE, 1, self.key, self._now_ms(), reservation_id, signature, value)
        if int(result) != 1:
            raise ValueError("Recovered call conflicts with its existing capacity route")

    def media_closed(self, session_id: str) -> None:
        # The media runtime is gone, so don't wait indefinitely for a carrier
        # hangup webhook to release its runtime slot.
        self.release(session_id)

    def release(self, session_id: str, *, pending_only: bool = False) -> None:
        self.redis.eval(_RELEASE, 1, self.key, session_id, "1" if pending_only else "0")

    def reconcile_active(self, active_session_ids: set[str], stale_session_ids: set[str] | None = None) -> int:
        return int(self.redis.eval(_RECONCILE_ACTIVE, 1, self.key,
                                   json.dumps(sorted(active_session_ids), separators=(",", ":")),
                                   json.dumps(sorted(stale_session_ids or set()), separators=(",", ":"))))

    def status(self, route: CallRoute) -> dict:
        definitions = self._definitions(route, self.platform_limit, self.runtime_limits)
        raw = self.redis.eval(_STATUS, 1, self.key, self._now_ms(),
                              json.dumps(definitions, separators=(",", ":")))
        current = json.loads(raw)
        scopes = current["scopes"]
        finite = [scope["limit"] - scope["used"] for scope in scopes.values()
                  if isinstance(scope["limit"], int)]
        return {
            "provider": route.account.provider if route.account else None,
            "provider_account": route.account.reference if route.account else None,
            "customer_id": route.customer_id, "number_id": route.number_id,
            "channel": route.channel, "route": route.name, "runtime": route.runtime,
            "scopes": scopes, "available": min((max(0, x) for x in finite), default=0),
            "active": current["active"], "pending": current["pending"],
        }

    def close(self) -> None:
        self.redis.close()
