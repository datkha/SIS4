import json
import random
from datetime import UTC, datetime

from redis.asyncio import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from shortener.config import Settings
from shortener.domain import Link


class LinkCache:
    """Best effort cache. A cache outage never becomes an authoritative 404."""

    def __init__(self, settings: Settings):
        seconds = settings.cache_timeout_ms / 1000
        self.redis = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_timeout=seconds,
            socket_connect_timeout=seconds,
            max_connections=20,
            retry=Retry(NoBackoff(), 0),
        )
        self.hits = 0
        self.misses = 0
        self.failures = 0

    async def close(self) -> None:
        await self.redis.aclose()

    async def get(self, code: str) -> Link | None:
        try:
            raw = await self.redis.get(f"link:{code}")
            if raw is None:
                self.misses += 1
                return None
            row = json.loads(raw)
            row["created_at"] = datetime.fromisoformat(row["created_at"])
            row["expires_at"] = (
                datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None
            )
            link = Link(**row)
            self.hits += 1
            return link
        except (RedisError, ValueError, TypeError, KeyError):
            self.failures += 1
            return None

    async def put(self, link: Link) -> None:
        # Negative jitter preserves the hard upper bound of one hour.
        ttl = random.randint(3240, 3600)
        if link.expires_at:
            ttl = min(ttl, int((link.expires_at - datetime.now(UTC)).total_seconds()))
        if ttl < 1:
            return
        row = {
            "code": link.code,
            "target_url": link.target_url,
            "owner_id": link.owner_id,
            "created_at": link.created_at.isoformat(),
            "expires_at": link.expires_at.isoformat() if link.expires_at else None,
        }
        try:
            await self.redis.set(f"link:{link.code}", json.dumps(row), ex=ttl)
        except RedisError:
            self.failures += 1
