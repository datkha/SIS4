import asyncio
import os
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from shortener.cache import LinkCache
from shortener.config import Settings
from shortener.domain import CreateCommand, ServiceError
from shortener.grpc_api import start_grpc
from shortener.lab import lab_router
from shortener.lifecycle import DrainState
from shortener.repository import PostgresRepository
from shortener.service import ShortenerService


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=2048)
    expires_at: datetime | None = None


def create_app(settings: Settings | None = None, *, enable_grpc: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    drain = DrainState(settings.drain_file)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        drain.reset()
        repository = PostgresRepository(settings)
        cache = LinkCache(settings)
        await repository.open()
        service = ShortenerService(repository, cache, settings)
        app.state.service = service
        server = await start_grpc(service) if enable_grpc else None
        service.counters.start()
        try:
            yield
        finally:
            if server:
                await server.stop(grace=2)
            await service.counters.close()
            await cache.close()
            await repository.close()

    app = FastAPI(
        title="SIS 4 Kubernetes Highload URL Shortener", version="0.3.0", lifespan=lifespan
    )
    if settings.enable_lab_endpoints:
        app.include_router(lab_router(settings))

    @app.exception_handler(ServiceError)
    async def service_error(_: Request, exc: ServiceError):
        headers = {"Cache-Control": "no-store"}
        if exc.status == 503:
            headers["Retry-After"] = "1"
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message}},
            status_code=exc.status,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_body(_: Request, __: RequestValidationError):
        return JSONResponse(
            {"error": {"code": "INVALID_REQUEST", "message": "Invalid JSON fields or types"}},
            status_code=400,
        )

    async def bounded[T](request: Request, work: Callable[[], Awaitable[T]]) -> T:
        try:
            millis = int(request.headers.get("X-Request-Timeout-Ms", settings.request_timeout_ms))
        except ValueError as exc:
            raise ServiceError("INVALID_DEADLINE", "Timeout must be an integer", 400) from exc
        if millis < 1:
            raise ServiceError("INVALID_DEADLINE", "Timeout must be positive", 400)
        try:
            async with asyncio.timeout(min(millis, settings.request_timeout_ms) / 1000):
                return await work()
        except TimeoutError as exc:
            raise ServiceError("DEADLINE_EXCEEDED", "Request deadline exceeded", 504) from exc

    @app.get("/health/live", tags=["health"])
    async def live():
        return {"status": "alive"}

    @app.get("/health/ready", tags=["health"])
    async def ready(request: Request):
        if drain.draining:
            raise ServiceError("DRAINING", "Pod is withdrawing from traffic", 503)
        await bounded(request, request.app.state.service.repository.ready)
        return {"status": "ready"}

    @app.get("/api/v1/metrics", tags=["diagnostics"])
    async def metrics(request: Request):
        service = request.app.state.service
        service.authenticate(request.headers.get("Authorization"))
        return {
            "cache_hits": service.cache.hits,
            "cache_misses": service.cache.misses,
            "cache_failures": service.cache.failures,
            "pending_counter_keys": len(service.counters.pending),
            "dropped_redirect_counts": service.counters.dropped,
        }

    @app.get("/api/v1/instance", tags=["diagnostics"])
    async def instance(request: Request):
        request.app.state.service.authenticate(request.headers.get("Authorization"))
        return {
            "pod": os.getenv("POD_NAME", "local"),
            "node": os.getenv("NODE_NAME", "local"),
            "revision": os.getenv("APP_REVISION", "v1"),
            "build": os.getenv("BUILD_VERSION", "v1"),
        }

    @app.post("/api/v1/links", status_code=201, tags=["links"])
    async def create_link(body: CreateBody, request: Request):
        service = request.app.state.service
        owner = service.authenticate(request.headers.get("Authorization"))
        link, replayed = await bounded(
            request,
            lambda: service.create(
                owner,
                CreateCommand(body.url, body.expires_at),
                request.headers.get("Idempotency-Key"),
            ),
        )
        return JSONResponse(
            link.public(settings.short_base_url),
            status_code=201,
            headers={"Idempotency-Replayed": str(replayed).lower(), "Cache-Control": "no-store"},
        )

    @app.get("/api/v1/links/{code}", tags=["comparison"])
    async def resolve_json(code: str, request: Request):
        # Read-only baseline for gRPC ResolveLink: no redirect-count side effects.
        service = request.app.state.service
        link = await bounded(request, lambda: service.resolve(code))
        return JSONResponse(
            link.public(settings.short_base_url), headers={"Cache-Control": "no-store"}
        )

    @app.get("/api/v1/links/{code}/stats", tags=["links"])
    async def stats(code: str, request: Request):
        service = request.app.state.service
        owner = service.authenticate(request.headers.get("Authorization"))
        result = await bounded(request, lambda: service.stats(owner, code))
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/{code}", tags=["redirect"])
    async def redirect(code: str, request: Request):
        service = request.app.state.service
        link = await bounded(request, lambda: service.resolve(code))
        service.counters.record(code)
        return RedirectResponse(
            link.target_url, status_code=302, headers={"Cache-Control": "no-store"}
        )

    return app
