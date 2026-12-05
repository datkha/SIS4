import hmac
from datetime import UTC, datetime

from shortener.cache import LinkCache
from shortener.config import Settings
from shortener.counters import CounterBuffer
from shortener.domain import CreateCommand, Link, ServiceError, iso_time, validate_code
from shortener.repository import PostgresRepository


class ShortenerService:
    def __init__(self, repository: PostgresRepository, cache: LinkCache, settings: Settings):
        self.repository, self.cache, self.settings = repository, cache, settings
        self.counters = CounterBuffer(repository, settings.counter_flush_seconds)

    def authenticate(self, authorization: str | None) -> int:
        expected = f"Bearer {self.settings.api_key}"
        if not authorization or not hmac.compare_digest(authorization.encode(), expected.encode()):
            raise ServiceError("UNAUTHORIZED", "A valid API key is required", 401)
        return self.settings.owner_id

    async def create(
        self, owner_id: int, command: CreateCommand, key: str | None
    ) -> tuple[Link, bool]:
        if not key or not 1 <= len(key) <= 128 or not key.isascii() or not key.isprintable():
            raise ServiceError(
                "INVALID_KEY", "Idempotency-Key must contain 1-128 ASCII characters", 400
            )
        command.validate(self.settings.short_base_url, require_future=False)
        # Key reservation, link creation and saved response reference are atomic.
        return await self.repository.create(owner_id, command, key)

    async def resolve(self, code: str) -> Link:
        validate_code(code)
        link = await self.cache.get(code)
        if link is None:
            link = await self.repository.get(code)
            if link is None:
                raise ServiceError("NOT_FOUND", "Unknown short code", 404)
            self.check_expiry(link)
            await self.cache.put(link)
        self.check_expiry(link)
        return link

    @staticmethod
    def check_expiry(link: Link) -> None:
        if link.expires_at and link.expires_at <= datetime.now(UTC):
            raise ServiceError("EXPIRED", "This link has expired", 410)

    async def stats(self, owner_id: int, code: str) -> dict:
        validate_code(code)
        link = await self.repository.get(code)
        if link is None:
            raise ServiceError("NOT_FOUND", "Unknown short code", 404)
        if link.owner_id != owner_id:
            raise ServiceError("FORBIDDEN", "This link belongs to another owner", 403)
        count = await self.repository.count(code)
        return {
            "code": code,
            "redirects": count,
            "as_of": iso_time(datetime.now(UTC)),
            "approximate": True,
        }
