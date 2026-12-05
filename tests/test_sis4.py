import asyncio
import logging
from types import SimpleNamespace

import httpx
import pytest

from scripts.highload.capacity import cpu_millis, memory_mib, node_lower_bound, qos
from scripts.highload.load import percentile
from scripts.highload.runtime import request
from shortener.config import Settings
from shortener.http_api import create_app
from shortener.lifecycle import DrainState
from shortener.service import ShortenerService


@pytest.mark.parametrize(
    "raw,expected", [("false", False), ("0", False), ("true", True), ("1", True)]
)
def test_lab_flag_is_explicit(monkeypatch, raw, expected):
    monkeypatch.setenv("ENABLE_LAB_ENDPOINTS", raw)
    assert Settings.from_env().enable_lab_endpoints is expected


def test_invalid_lab_configuration_rejected(monkeypatch):
    monkeypatch.setenv("ENABLE_LAB_ENDPOINTS", "yes")
    with pytest.raises(ValueError, match="ENABLE_LAB_ENDPOINTS"):
        Settings.from_env()
    monkeypatch.setenv("ENABLE_LAB_ENDPOINTS", "false")
    monkeypatch.setenv("LAB_ITERATIONS", "200001")
    with pytest.raises(ValueError, match="LAB_ITERATIONS"):
        Settings.from_env()


def test_container_restart_clears_only_its_drain_marker(tmp_path):
    state = DrainState(str(tmp_path / "drain"))
    neighbor = tmp_path / "other"
    neighbor.write_text("keep")
    state.begin()
    assert state.draining
    state.reset()
    assert not state.draining and neighbor.read_text() == "keep"


def application(tmp_path, enabled=False):
    settings = Settings(
        drain_file=str(tmp_path / "drain"), enable_lab_endpoints=enabled, lab_iterations=1000
    )
    calls = []

    async def ready():
        calls.append("database check")
        return True

    # Intentionally avoid lifespan/storage: these are ASGI behavior tests.
    app = create_app(settings, enable_grpc=False)
    app.state.service = ShortenerService(SimpleNamespace(ready=ready), None, settings)
    return app, DrainState(settings.drain_file), calls


async def test_readiness_drains_without_restarting_liveness(tmp_path):
    app, drain, calls = application(tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/health/ready")).status_code == 200
        assert len(calls) == 1
        drain.begin()
        rejected = await client.get("/health/ready")
        assert rejected.status_code == 503 and rejected.json()["error"]["code"] == "DRAINING"
        assert len(calls) == 1
        assert (await client.get("/health/live")).status_code == 200


async def test_synthetic_routes_require_opt_in_and_authentication(tmp_path):
    app, _, _ = application(tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/api/v1/lab/work")).status_code == 404
    app, _, _ = application(tmp_path, enabled=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/api/v1/lab/work")).status_code == 401
        result = await client.get(
            "/api/v1/lab/work", headers={"Authorization": "Bearer local-demo-key"}
        )
        assert result.status_code == 200 and result.json()["iterations"] == 1000


async def test_readiness_withdrawal_preserves_already_running_response(tmp_path, caplog):
    app, drain, _ = application(tmp_path, enabled=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        with caplog.at_level(logging.INFO, logger="shortener.lab"):
            running = asyncio.create_task(
                client.get(
                    "/api/v1/lab/slow?seconds=0.1&token=existing",
                    headers={"Authorization": "Bearer local-demo-key"},
                )
            )
            for _ in range(100):
                if any("lab_slow_started" in record.message for record in caplog.records):
                    break
                await asyncio.sleep(0)
            assert any("lab_slow_started" in record.message for record in caplog.records)
            drain.begin()
            assert (await client.get("/health/ready")).status_code == 503
            result = await running
            assert result.status_code == 200 and result.json()["token"] == "existing"


def test_quantiles_handle_small_and_empty_samples():
    assert percentile([], 0.99) is None
    assert percentile([3, 1, 2], 0.99) == 3
    assert percentile([100, 1, 2, 3], 0.50) == 2


def test_plaintext_ingress_error_preserves_http_status(monkeypatch):
    closed = []
    connection = SimpleNamespace(
        request=lambda *args: None,
        getresponse=lambda: SimpleNamespace(status=503, read=lambda: b"Service Unavailable"),
        close=lambda: closed.append(True),
    )
    monkeypatch.setattr(
        "scripts.highload.runtime.http.client.HTTPConnection", lambda *args, **kwargs: connection
    )
    assert request("/api/v1/instance") == (503, {"raw": "Service Unavailable"})
    assert closed == [True]


def test_qos_accounts_for_every_container():
    resources = {
        "requests": {"cpu": "250m", "memory": "256Mi"},
        "limits": {"cpu": "0.25", "memory": "0.25Gi"},
    }
    assert qos([{"resources": resources}]) == "Guaranteed"
    assert qos([{"resources": resources}, {"resources": {}}]) == "Burstable"
    assert qos([{}, {}]) == "BestEffort"


def test_capacity_distinguishes_aggregate_room_from_individual_fit():
    rows = [{"replicas": 3, "pod_cpu_m": 750, "pod_memory_mib": 256}]
    assert node_lower_bound(rows, 2000, 2048) == 2
    oversized = [{"replicas": 1, "pod_cpu_m": 2500, "pod_memory_mib": 256}]
    assert node_lower_bound(oversized, 2000, 2048) is None
    assert cpu_millis("0.5") == 500 and memory_mib("1Gi") == 1024
