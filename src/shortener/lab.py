"""Opt-in, authenticated synthetic work for SIS 4 experiments."""

import asyncio
import hashlib
import logging
import os

from fastapi import APIRouter, Query, Request

from shortener.config import Settings

log = logging.getLogger(__name__)


def fixed_cpu_work(iterations: int) -> str:
    return hashlib.pbkdf2_hmac("sha256", b"sis4-lab", b"fixed-workload", iterations).hex()


def lab_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/lab", tags=["SIS4 experiments"])

    @router.get("/work")
    async def work(request: Request):
        service = request.app.state.service
        service.authenticate(request.headers.get("Authorization"))
        # Fixed bounded work; the client cannot submit arbitrary iteration counts.
        # Offload it so the event loop can continue serving probes.
        digest = await asyncio.to_thread(fixed_cpu_work, settings.lab_iterations)
        return {"digest": digest, "iterations": settings.lab_iterations}

    @router.get("/slow")
    async def slow(
        request: Request,
        seconds: float = Query(default=7, ge=0, le=10),
        token: str = Query(default="demo", max_length=64),
    ):
        request.app.state.service.authenticate(request.headers.get("Authorization"))
        log.info("lab_slow_started token=%s", token)
        # This opt-in fixture intentionally exceeds the business operation budget
        # to exercise an in-flight HTTP response across SIGTERM.
        await asyncio.sleep(seconds)
        log.info("lab_slow_finished token=%s", token)
        return {"token": token, "build": os.getenv("BUILD_VERSION", "v1")}

    return router
