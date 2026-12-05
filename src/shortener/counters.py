import asyncio
import logging
import time
from collections import Counter
from contextlib import suppress
from uuid import UUID, uuid4

from shortener.domain import ServiceError
from shortener.repository import PostgresRepository

log = logging.getLogger(__name__)


class CounterBuffer:
    """Bounded approximate statistics; an uncertain batch retains its UUID for retry."""

    def __init__(self, repository: PostgresRepository, interval: float):
        self.repository = repository
        self.interval = interval
        self.pending: Counter[str] = Counter()
        self.inflight: tuple[UUID, dict[str, int], float] | None = None
        self.dropped = 0
        self.task: asyncio.Task | None = None
        self.flush_lock = asyncio.Lock()

    def record(self, code: str) -> None:
        if code not in self.pending and len(self.pending) >= 10000:
            self.dropped += 1
        else:
            self.pending[code] += 1

    def start(self) -> None:
        self.task = asyncio.create_task(self.run(), name="counter-batch-writer")

    async def flush(self) -> None:
        async with self.flush_lock:
            if self.inflight is not None and time.monotonic() - self.inflight[2] > 60:
                self.dropped += sum(self.inflight[1].values())
                self.inflight = None
            if self.inflight is None:
                if not self.pending:
                    return
                self.inflight = (uuid4(), dict(self.pending), time.monotonic())
                self.pending.clear()
            batch_id, deltas, _ = self.inflight
            await self.repository.apply_counts(batch_id, deltas)
            self.inflight = None

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.flush()
            except ServiceError:
                log.warning("Counter flush failed; the same batch will be retried")

    async def close(self) -> None:
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        try:
            async with asyncio.timeout(2):
                # One previous uncertain batch and one currently buffered batch.
                await self.flush()
                await self.flush()
        except (TimeoutError, ServiceError):
            log.warning("Shutdown left unsaved approximate statistics")
