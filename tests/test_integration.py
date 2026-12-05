import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import grpc
import httpx
import pytest

from shortener.cache import LinkCache
from shortener.client import GrpcClient, RestClient
from shortener.config import Settings
from shortener.domain import CreateCommand, ServiceError
from shortener.generated import shortener_pb2 as pb

pytestmark = pytest.mark.integration


async def create(http, headers, **body):
    return await http.post(
        "/api/v1/links",
        json={"url": "https://example.com/article", **body},
        headers={**headers, "Idempotency-Key": str(uuid4())},
    )


async def test_real_redirect_and_counter_flush(http, headers, app):
    response = await create(http, headers)
    assert response.status_code == 201
    code = response.json()["code"]
    redirect = await http.get(f"/{code}", follow_redirects=False)
    assert redirect.status_code == 302
    assert redirect.headers["location"] == "https://example.com/article"
    assert redirect.headers["cache-control"] == "no-store"
    await app.state.service.counters.flush()
    stats = await http.get(f"/api/v1/links/{code}/stats", headers=headers)
    assert stats.json()["redirects"] == 1
    assert stats.json()["approximate"] is True


async def test_concurrent_same_key_creates_one_link(http, headers):
    key = str(uuid4())
    responses = await asyncio.gather(
        *[
            http.post(
                "/api/v1/links",
                json={"url": "https://example.com/concurrent"},
                headers={**headers, "Idempotency-Key": key},
            )
            for _ in range(8)
        ]
    )
    assert all(response.status_code == 201 for response in responses)
    assert len({response.json()["code"] for response in responses}) == 1
    assert sum(response.headers["idempotency-replayed"] == "false" for response in responses) == 1


async def test_same_key_different_body_is_conflict(http, headers):
    key = str(uuid4())
    first = await http.post(
        "/api/v1/links",
        json={"url": "https://example.com/a"},
        headers={**headers, "Idempotency-Key": key},
    )
    second = await http.post(
        "/api/v1/links",
        json={"url": "https://example.com/b"},
        headers={**headers, "Idempotency-Key": key},
    )
    assert first.status_code == 201
    assert second.status_code == 409


async def test_lost_response_retry_returns_committed_link(http, headers):
    saved_codes = []
    calls = 0

    async def lose_first_response(request):
        nonlocal calls
        calls += 1
        response = await http.post(
            request.url.path, content=request.content, headers=dict(request.headers)
        )
        saved_codes.append(response.json()["code"])
        if calls == 1:
            raise httpx.ReadTimeout("Simulated lost response AFTER commit", request=request)
        return httpx.Response(response.status_code, json=response.json())

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lose_first_response), base_url="http://testserver"
    ) as transport:
        result = await RestClient(transport, headers["Authorization"].split(" ", 1)[1]).create(
            "https://example.com/retry", str(uuid4())
        )
    assert calls == 2 and saved_codes == [result["code"], result["code"]]


async def test_cross_protocol_idempotency_and_read_equivalence(http, headers, stub):
    key = str(uuid4())
    response = await http.post(
        "/api/v1/links",
        json={"url": "https://example.com/grpc"},
        headers={**headers, "Idempotency-Key": key},
    )
    metadata = (("authorization", headers["Authorization"]), ("idempotency-key", key))
    replay = await stub.CreateLink(
        pb.CreateLinkRequest(url="https://example.com/grpc"), metadata=metadata, timeout=1
    )
    assert replay.code == response.json()["code"]
    rest = await http.get(f"/api/v1/links/{replay.code}")
    other = await stub.ResolveLink(pb.ResolveLinkRequest(code=replay.code), timeout=1)
    assert rest.json()["url"] == other.url
    assert rest.json()["created_at"] == other.created_at
    assert not other.HasField("expires_at")


async def test_grpc_lost_reply_retries_same_creation(stub, headers, app, monkeypatch):
    original = app.state.service.create
    codes = []

    async def lose_first_reply(*args):
        result = await original(*args)
        codes.append(result[0].code)
        if len(codes) == 1:
            raise ServiceError("INJECTED_LOSS", "Injected response loss after commit", 503)
        return result

    monkeypatch.setattr(app.state.service, "create", lose_first_reply)
    key = str(uuid4())
    client = GrpcClient(stub, headers["Authorization"].split(" ", 1)[1])
    reply = await client.create("https://example.com/grpc-retry", key)
    assert codes == [reply.code, reply.code]


async def test_expired_and_missing_codes_are_distinct(http, headers, app):
    response = await create(http, headers)
    code = response.json()["code"]
    # Change only our new fixture row before it is ever cached.
    async with app.state.service.repository.connection() as conn:
        await conn.execute(
            "UPDATE links SET expires_at=%s WHERE code=%s",
            (datetime.now(UTC) - timedelta(seconds=1), code),
        )
    assert (await http.get(f"/{code}")).status_code == 410
    assert (await http.get("/bad-code")).status_code == 404


async def test_ownership_and_authentication(http, headers, app):
    link, _ = await app.state.service.repository.create(
        9999, CreateCommand("https://example.com/other-owner"), str(uuid4())
    )
    assert (await http.get(f"/api/v1/links/{link.code}/stats")).status_code == 401
    assert (await http.get(f"/api/v1/links/{link.code}/stats", headers=headers)).status_code == 403


async def test_batch_retry_does_not_double_count(http, headers, app):
    code = (await create(http, headers)).json()["code"]
    batch_id = uuid4()
    repository = app.state.service.repository
    await repository.apply_counts(batch_id, {code: 17})
    await repository.apply_counts(batch_id, {code: 17})
    assert await repository.count(code) == 17


async def test_http_and_grpc_deadlines_cancel_work(http, headers, app, stub, monkeypatch):
    async def slow_resolve(_):
        await asyncio.sleep(0.2)
        raise AssertionError("Deadline should cancel this operation")

    monkeypatch.setattr(app.state.service, "resolve", slow_resolve)
    response = await http.get("/aB3dE9xQ", headers={"X-Request-Timeout-Ms": "10"})
    assert response.status_code == 504
    with pytest.raises(grpc.aio.AioRpcError) as raised:
        await stub.ResolveLink(pb.ResolveLinkRequest(code="aB3dE9xQ"), timeout=0.01)
    assert raised.value.code() == grpc.StatusCode.DEADLINE_EXCEEDED


async def test_redis_outage_uses_real_postgres(http, headers, app):
    response = await create(http, headers)
    code = response.json()["code"]
    broken = LinkCache(Settings(redis_url="redis://127.0.0.1:1/0"))
    original = app.state.service.cache
    app.state.service.cache = broken
    try:
        result = await http.get(f"/api/v1/links/{code}")
        assert result.status_code == 200 and broken.failures >= 1
    finally:
        app.state.service.cache = original
        await broken.close()


async def test_database_failure_is_not_reported_as_missing(http, app, monkeypatch):
    async def cache_miss(_):
        return None

    async def failed_database(_):
        raise ServiceError("STORAGE_UNAVAILABLE", "Database temporarily unavailable", 503)

    monkeypatch.setattr(app.state.service.cache, "get", cache_miss)
    monkeypatch.setattr(app.state.service.repository, "get", failed_database)
    response = await http.get("/aB3dE9xQ")
    assert response.status_code == 503 and response.headers["retry-after"] == "1"


async def test_input_rejection(http, headers):
    assert (await create(http, headers, url="javascript:alert(1)")).status_code == 400
    assert (await create(http, headers, unexpected=True)).status_code == 400
    response = await http.post(
        "/api/v1/links", json={"url": "https://example.com"}, headers=headers
    )
    assert response.status_code == 400


async def test_collision_retries_without_overwriting(http, headers, monkeypatch):
    existing = (await create(http, headers)).json()["code"]
    from shortener.domain import new_code

    alternate = new_code()
    codes = iter([existing, alternate])
    monkeypatch.setattr("shortener.repository.new_code", lambda: next(codes))
    created = await create(http, headers, url="https://example.com/collision")
    assert created.status_code == 201 and created.json()["code"] == alternate
    original = await http.get(f"/api/v1/links/{existing}")
    assert original.json()["url"] == "https://example.com/article"
