"""Explicit bounded retries for creation. Keep the same key across all attempts."""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable

import grpc
import httpx

from shortener.generated import shortener_pb2 as pb
from shortener.generated import shortener_pb2_grpc as rpc


class RetryableFailure(Exception):
    """A temporary error for which replay is safe with the original idempotency key."""


async def with_retries[T](
    operation: Callable[[float], Awaitable[T]],
    *,
    total_timeout: float = 2.0,
    max_attempts: int = 3,
) -> T:
    if total_timeout <= 0 or max_attempts < 1:
        raise ValueError("A positive deadline and at least one attempt are required")
    deadline = time.monotonic() + total_timeout
    async with asyncio.timeout(total_timeout):
        for attempt in range(max_attempts):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Total retry deadline exceeded")
            try:
                return await operation(min(remaining, 0.75))
            except RetryableFailure:
                if attempt == max_attempts - 1:
                    raise
                delay = random.uniform(0.025, 0.050) * (2**attempt)
                await asyncio.sleep(min(delay, max(0, deadline - time.monotonic())))
    raise TimeoutError("Total retry deadline exceeded")


class RestClient:
    def __init__(self, client: httpx.AsyncClient, api_key: str):
        self.client, self.api_key = client, api_key

    async def create(self, url: str, key: str, *, total_timeout: float = 2.0) -> dict:
        async def attempt(attempt_budget: float):
            try:
                response = await self.client.post(
                    "/api/v1/links",
                    json={"url": url},
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Idempotency-Key": key,
                        "X-Request-Timeout-Ms": str(max(1, int(attempt_budget * 1000))),
                    },
                    timeout=attempt_budget,
                )
            except httpx.TransportError as exc:
                raise RetryableFailure("HTTP connection or response timeout") from exc
            if response.status_code in {503, 504}:
                raise RetryableFailure(f"HTTP {response.status_code}")
            # Never retry invalid input, auth failures or key conflicts.
            response.raise_for_status()
            return response.json()

        return await with_retries(attempt, total_timeout=total_timeout)


class GrpcClient:
    def __init__(self, stub: rpc.ShortenerStub, api_key: str):
        self.stub, self.api_key = stub, api_key

    async def create(self, url: str, key: str, *, total_timeout: float = 2.0) -> pb.LinkReply:
        async def attempt(attempt_budget: float):
            try:
                return await self.stub.CreateLink(
                    pb.CreateLinkRequest(url=url),
                    metadata=(
                        ("authorization", f"Bearer {self.api_key}"),
                        ("idempotency-key", key),
                    ),
                    timeout=attempt_budget,
                )
            except grpc.aio.AioRpcError as exc:
                if exc.code() in {
                    grpc.StatusCode.UNAVAILABLE,
                    grpc.StatusCode.DEADLINE_EXCEEDED,
                }:
                    raise RetryableFailure(exc.code().name) from exc
                raise

        return await with_retries(attempt, total_timeout=total_timeout)
