import asyncio

import pytest

from shortener.client import RetryableFailure, with_retries


async def test_temporary_failure_has_a_bounded_number_of_attempts():
    attempts = 0

    async def fail(_):
        nonlocal attempts
        attempts += 1
        raise RetryableFailure("temporary")

    with pytest.raises(RetryableFailure):
        await with_retries(fail)
    assert attempts == 3


async def test_validation_errors_are_not_retried():
    attempts = 0

    async def invalid(_):
        nonlocal attempts
        attempts += 1
        raise ValueError("permanent")

    with pytest.raises(ValueError):
        await with_retries(invalid)
    assert attempts == 1


async def test_total_deadline_bounds_slow_operation():
    async def slow(_):
        await asyncio.sleep(1)

    with pytest.raises(TimeoutError):
        await with_retries(slow, total_timeout=0.01)
