"""Small, failure-tolerant Redis cache for expensive JSON read endpoints."""

import hashlib
import json


class RedisReadCache:
    def __init__(self, url: str, namespace: str = "voice-platform") -> None:
        import redis

        self.prefix = f"{namespace}:read-cache:v1"
        self.client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
            health_check_interval=30,
        )

    def key(self, family: str, scope: str, params: dict) -> str:
        scope_hash = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:20]
        query = json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()[:32]
        return f"{self.prefix}:{family}:{scope_hash}:{query_hash}"

    def get(self, key: str) -> dict | None:
        value = self.client.get(key)
        return json.loads(value) if value else None

    def set(self, key: str, value: dict, ttl_seconds: int) -> None:
        encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        self.client.set(key, encoded, ex=max(1, int(ttl_seconds)))

    def close(self) -> None:
        self.client.close()
