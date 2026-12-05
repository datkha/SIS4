from dataclasses import replace

import grpc
import httpx
import pytest

from shortener.config import Settings
from shortener.generated import shortener_pb2_grpc as rpc
from shortener.grpc_api import GrpcShortener
from shortener.http_api import create_app


@pytest.fixture
async def app():
    # A long automatic flush interval makes explicit counter assertions deterministic.
    settings = replace(Settings.from_env(), counter_flush_seconds=3600)
    application = create_app(settings, enable_grpc=False)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def http(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client


@pytest.fixture
async def stub(app):
    server = grpc.aio.server()
    rpc.add_ShortenerServicer_to_server(GrpcShortener(app.state.service), server)
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
        yield rpc.ShortenerStub(channel)
    await server.stop(0)


@pytest.fixture
def headers(app):
    return {"Authorization": f"Bearer {app.state.service.settings.api_key}"}
