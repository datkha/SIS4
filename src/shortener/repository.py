from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout, TooManyRequests

from shortener.config import Settings
from shortener.domain import CreateCommand, Link, ServiceError, new_code


class PostgresRepository:
    def __init__(self, settings: Settings):
        self.pool = AsyncConnectionPool(
            settings.database_url,
            open=False,
            min_size=2,
            max_size=10,
            max_waiting=50,
            timeout=0.15,
            reconnect_timeout=3,
            kwargs={
                "row_factory": dict_row,
                "connect_timeout": 2,
                "options": (
                    f"-c statement_timeout={settings.db_statement_timeout_ms} -c lock_timeout=300"
                ),
            },
        )

    async def open(self) -> None:
        await self.pool.open(wait=True, timeout=10)

    async def close(self) -> None:
        await self.pool.close()

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[psycopg.AsyncConnection]:
        try:
            async with self.pool.connection() as conn:
                yield conn
        except (psycopg.Error, PoolTimeout, TooManyRequests) as exc:
            raise ServiceError(
                "STORAGE_UNAVAILABLE", "Database temporarily unavailable", 503
            ) from exc

    async def create(self, owner_id: int, command: CreateCommand, key: str) -> tuple[Link, bool]:
        fingerprint = command.fingerprint()
        async with self.connection() as conn, conn.transaction():
            await conn.execute(
                "DELETE FROM idempotency_keys WHERE owner_id=%s AND key=%s AND expires_at <= now()",
                (owner_id, key),
            )
            cursor = await conn.execute(
                "INSERT INTO idempotency_keys(owner_id, key, request_hash) "
                "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING key",
                (owner_id, key, fingerprint),
            )
            reserved = await cursor.fetchone()
            if reserved is None:
                cursor = await conn.execute(
                    "SELECT request_hash, code FROM idempotency_keys WHERE owner_id=%s AND key=%s",
                    (owner_id, key),
                )
                existing = await cursor.fetchone()
                if existing is None or existing["code"] is None:
                    raise ServiceError("TRY_AGAIN", "Creation is temporarily unavailable", 503)
                if existing["request_hash"] != fingerprint:
                    raise ServiceError(
                        "IDEMPOTENCY_CONFLICT", "This key was used for a different request", 409
                    )
                cursor = await conn.execute(
                    "SELECT * FROM links WHERE code=%s", (existing["code"],)
                )
                return Link(**await cursor.fetchone()), True

            # Expired payloads may replay an earlier creation, but cannot create new links.
            if command.expires_at and command.expires_at <= datetime.now(UTC):
                raise ServiceError("INVALID_EXPIRY", "Expiration must be in the future", 400)
            for _ in range(5):
                code = new_code()
                cursor = await conn.execute(
                    "INSERT INTO links(code,target_url,owner_id,expires_at) VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT (code) DO NOTHING RETURNING *",
                    (code, command.url, owner_id, command.expires_at),
                )
                row = await cursor.fetchone()
                if row is not None:
                    await conn.execute(
                        "UPDATE idempotency_keys SET code=%s WHERE owner_id=%s AND key=%s",
                        (code, owner_id, key),
                    )
                    return Link(**row), False
            raise ServiceError("CODE_EXHAUSTED", "Unable to allocate a code; retry later", 503)

    async def get(self, code: str) -> Link | None:
        async with self.connection() as conn:
            cursor = await conn.execute("SELECT * FROM links WHERE code=%s", (code,))
            row = await cursor.fetchone()
            return Link(**row) if row else None

    async def count(self, code: str) -> int:
        async with self.connection() as conn:
            cursor = await conn.execute(
                "SELECT redirects FROM link_counters WHERE code=%s", (code,)
            )
            row = await cursor.fetchone()
            return row["redirects"] if row else 0

    async def apply_counts(self, batch_id: UUID, deltas: dict[str, int]) -> None:
        async with self.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                "INSERT INTO applied_batches(batch_id) VALUES (%s) "
                "ON CONFLICT DO NOTHING RETURNING batch_id",
                (batch_id,),
            )
            if await cursor.fetchone() is None:
                return
            # Stable ordering reduces deadlocks when batches overlap.
            async with conn.cursor() as cursor:
                await cursor.executemany(
                    "INSERT INTO link_counters(code,redirects) VALUES (%s,%s) "
                    "ON CONFLICT (code) DO UPDATE SET "
                    "redirects=link_counters.redirects + EXCLUDED.redirects",
                    sorted(deltas.items()),
                )

    async def ready(self) -> bool:
        async with self.connection() as conn:
            await conn.execute("SELECT 1")
        return True
