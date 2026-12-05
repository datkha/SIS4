"""Maintenance for transient deduplication records. Never deletes or reuses link codes."""

import asyncio

import psycopg

from shortener.config import Settings


async def main():
    async with await psycopg.AsyncConnection.connect(
        Settings.from_env().database_url
    ) as connection:
        await connection.execute("DELETE FROM idempotency_keys WHERE expires_at < now()")
        await connection.execute(
            "DELETE FROM applied_batches WHERE applied_at < now() - interval '24 hours'"
        )
    print("Removed expired idempotency keys and batch IDs; all short codes were preserved")


if __name__ == "__main__":
    asyncio.run(main())
