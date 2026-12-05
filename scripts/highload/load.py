"""Standard-library closed-loop client, also streamed into an existing API Pod."""

import argparse
import http.client
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit


def percentile(samples, quantile):
    if not samples:
        return None
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(len(ordered) * quantile) - 1)]


def measure(url, requests, concurrency, duration, key):
    target = urlsplit(url)
    latencies = []
    errors = {}
    guard = threading.Lock()
    completed = 0
    started = time.perf_counter()
    deadline = started + duration

    def worker():
        nonlocal completed
        while True:
            with guard:
                if (duration and time.perf_counter() >= deadline) or (
                    not duration and completed >= requests
                ):
                    return
                completed += 1
            connection = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=15)
            call_start = time.perf_counter()
            try:
                connection.request(
                    "GET", target.path or "/", headers={"Authorization": f"Bearer {key}"}
                )
                response = connection.getresponse()
                response.read()
                elapsed = (time.perf_counter() - call_start) * 1000
                with guard:
                    if response.status == 200:
                        latencies.append(elapsed)
                    else:
                        code = str(response.status)
                        errors[code] = errors.get(code, 0) + 1
            except (OSError, TimeoutError, http.client.HTTPException) as exc:
                with guard:
                    name = type(exc).__name__
                    errors[name] = errors.get(name, 0) + 1
            finally:
                connection.close()

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        list(executor.map(lambda _: worker(), range(concurrency)))
    elapsed = time.perf_counter() - started
    return {
        "attempts": completed,
        "successes": len(latencies),
        "errors": errors,
        "elapsed_seconds": elapsed,
        "achieved_success_rps": len(latencies) / elapsed,
        "p50_ms": percentile(latencies, 0.50),
        "p95_ms": percentile(latencies, 0.95),
        "p99_ms": percentile(latencies, 0.99),
        "latencies_ms": latencies,
        "method": "closed-loop; percentiles of successful calls only",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--duration", type=int, default=0)
    parser.add_argument("--include-samples", action="store_true")
    args = parser.parse_args()
    if args.requests < 1 or not 1 <= args.concurrency <= 64 or not 0 <= args.duration <= 300:
        parser.error("Use positive requests, concurrency 1..64, duration 0..300 seconds")
    report = measure(
        args.url,
        args.requests,
        args.concurrency,
        args.duration,
        os.getenv("API_KEY", "local-demo-key"),
    )
    if not args.include_samples:
        report.pop("latencies_ms")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
