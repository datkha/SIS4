"""Closed-loop REST/gRPC comparison. No retries hide failures in these measurements."""

import argparse
import asyncio
import importlib.metadata
import json
import math
import os
import platform
import random
import statistics
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import grpc
import httpx

from shortener.generated import shortener_pb2 as pb
from shortener.generated import shortener_pb2_grpc as rpc


def percentile(samples: list[float], fraction: float) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1)]


async def measure(operation, requests: int, concurrency: int) -> dict:
    latencies, sizes = [], []
    failures: Counter[str] = Counter()
    sequence = iter(range(requests))

    async def worker():
        for index in sequence:
            before = time.perf_counter_ns()
            try:
                size = await operation(index)
            except (httpx.HTTPError, grpc.RpcError) as exc:
                failures[type(exc).__name__] += 1
            else:
                latencies.append((time.perf_counter_ns() - before) / 1_000_000)
                sizes.append(size)

    start = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    duration = time.perf_counter() - start
    return {
        "requests": requests,
        "concurrency": concurrency,
        "successes": len(latencies),
        "errors": sum(failures.values()),
        "error_types": dict(failures),
        "duration_seconds": duration,
        "achieved_success_rps": len(latencies) / duration,
        "latency_ms": {
            "p50": percentile(latencies, 0.50),
            "p95": percentile(latencies, 0.95),
            "p99": percentile(latencies, 0.99),
            "mean": statistics.mean(latencies),
        }
        if latencies
        else None,
        "mean_response_payload_bytes": statistics.mean(sizes) if sizes else None,
        "raw_success_latency_ms": latencies,
    }


async def main(args):
    api_key = os.getenv("API_KEY", "local-demo-key")
    authorization = {"Authorization": f"Bearer {api_key}"}
    metadata = (("authorization", f"Bearer {api_key}"),)
    run_id = str(uuid4())
    url = "https://example.com/articles/" + "system-design-" * 10 + "?source=sis2"
    results = []
    async with (
        httpx.AsyncClient(base_url=args.http, timeout=1, follow_redirects=False) as http,
        grpc.aio.insecure_channel(args.grpc) as channel,
    ):
        (await http.get("/health/ready")).raise_for_status()
        await asyncio.wait_for(channel.channel_ready(), 5)
        stub = rpc.ShortenerStub(channel)
        seed = await http.post(
            "/api/v1/links",
            json={"url": url},
            headers={**authorization, "Idempotency-Key": f"bench-seed-{run_id}"},
        )
        seed.raise_for_status()
        code = seed.json()["code"]
        sample_json = await http.get(f"/api/v1/links/{code}")
        sample_json.raise_for_status()
        sample_proto = await stub.ResolveLink(pb.ResolveLinkRequest(code=code), timeout=1)
        assert sample_json.json()["url"] == sample_proto.url
        assert sample_json.json()["code"] == sample_proto.code
        assert sample_json.json()["created_at"] == sample_proto.created_at

        async def rest_read(_):
            response = await http.get(f"/api/v1/links/{code}")
            response.raise_for_status()
            return len(response.content)

        async def grpc_read(_):
            response = await stub.ResolveLink(pb.ResolveLinkRequest(code=code), timeout=1)
            return response.ByteSize()

        async def rest_create(index):
            response = await http.post(
                "/api/v1/links",
                json={"url": url},
                headers={**authorization, "Idempotency-Key": f"{run_id}-rest-{uuid4()}-{index}"},
            )
            response.raise_for_status()
            return len(response.content)

        async def grpc_create(index):
            response = await stub.CreateLink(
                pb.CreateLinkRequest(url=url),
                metadata=(*metadata, ("idempotency-key", f"{run_id}-grpc-{uuid4()}-{index}")),
                timeout=1,
            )
            return response.ByteSize()

        async def redirect(_):
            response = await http.get(f"/{code}")
            if response.status_code != 302:
                response.raise_for_status()
                raise httpx.HTTPStatusError(
                    "Expected 302", request=response.request, response=response
                )
            return len(response.content)

        operations = {
            "rest_resolve": rest_read,
            "grpc_resolve": grpc_read,
            "rest_create": rest_create,
            "grpc_create": grpc_create,
            "http_redirect": redirect,
        }
        # Warm both channels/HTTP connection pools and every operation before measurements.
        for operation in operations.values():
            await measure(operation, 30, 1)
        for trial in range(1, args.trials + 1):
            order = [(name, c) for name in operations for c in args.concurrency]
            random.Random(trial).shuffle(order)
            for name, concurrency in order:
                result = await measure(operations[name], args.requests, concurrency)
                result.update(case=name, trial=trial)
                results.append(result)
                p99 = result["latency_ms"]["p99"] if result["latency_ms"] else -1
                print(
                    f"trial={trial} case={name} c={concurrency} "
                    f"p99={p99:.3f}ms errors={result['errors']}",
                    flush=True,
                )

        report = {
            "run_id": run_id,
            "measured_at": datetime.now(ZoneInfo("Asia/Almaty")).isoformat(),
            "method": (
                "closed-loop, warm cache, persistent connections, plaintext loopback, no retries"
            ),
            "requests_per_case": args.requests,
            "trials": args.trials,
            "environment": {
                "platform": platform.platform(),
                "machine": platform.machine(),
                "logical_cpus": os.cpu_count(),
                "python": platform.python_version(),
                "client_and_server": "same machine; server is a separate single-process Python app",
                "storage": "PostgreSQL 17 and Redis 7 in Docker",
                "versions": {
                    name: importlib.metadata.version(name)
                    for name in ["fastapi", "grpcio", "protobuf", "httpx", "uvicorn", "psycopg"]
                },
            },
            "payload_comparison": {
                "rest_create_json_body_bytes": len(
                    httpx.Request("POST", "http://example.com", json={"url": url}).content
                ),
                "grpc_create_protobuf_body_bytes": pb.CreateLinkRequest(url=url).ByteSize(),
                "rest_resolve_response_json_bytes": len(sample_json.content),
                "grpc_resolve_response_protobuf_bytes": sample_proto.ByteSize(),
                "scope": (
                    "Application bodies only. Excludes HTTP headers, HPACK, "
                    "gRPC 5-byte envelope, HTTP/2 frames, TCP and TLS."
                ),
                "note": (
                    "GET resolve carries code in the URL path; its request body is empty. "
                    "It is not compared to a protobuf request body as though fields were absent."
                ),
            },
            "cache_diagnostics": (await http.get("/api/v1/metrics", headers=authorization)).json(),
            "results": results,
        }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(output.write_text, json.dumps(report, indent=2))
    print(f"Saved raw measurements to {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--http", default="http://127.0.0.1:8000")
    parser.add_argument("--grpc", default="127.0.0.1:50051")
    parser.add_argument("--requests", type=int, default=500)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 16])
    parser.add_argument("--output", default="benchmarks/results/latest.json")
    arguments = parser.parse_args()
    if arguments.requests < 1 or arguments.trials < 1 or min(arguments.concurrency) < 1:
        parser.error("Request counts, trial counts and concurrency must be positive")
    asyncio.run(main(arguments))
