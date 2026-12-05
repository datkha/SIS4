"""Produce a report from actual saved samples; no hand-entered benchmark numbers."""

import argparse
import json
import statistics
from pathlib import Path


def summarize(source: Path, output: Path) -> None:
    report = json.loads(source.read_text())
    rows = report["results"]
    environment = report["environment"]
    payload = report["payload_comparison"]
    lines = [
        "# Protocol measurements",
        "",
        f"Measured at {report['measured_at']} (Asia/Almaty).",
        f"Raw source: `{source.as_posix()}`; run ID `{report['run_id']}`.",
        "",
        "## Setup",
        "",
        f"- Python {environment['python']}, {environment['platform']}, "
        f"{environment['logical_cpus']} logical CPUs.",
        "- Server: a separate single-process FastAPI and grpc.aio application.",
        "- PostgreSQL and Redis are real local Docker services, not memory mocks.",
        "- Both clients run on the same machine over plaintext loopback.",
        "- REST uses HTTP/1.1 keep-alive; gRPC uses an HTTP/2 channel.",
        f"- {report['trials']} trials, {report['requests_per_case']} measured requests "
        "per trial/case/concurrency, plus 30 unmeasured warmup calls per operation.",
        "- A single warm code is resolved repeatedly. Creation uses new keys and "
        "performs real database transactions. Only public redirects increment counters.",
        "- Case order is deterministically shuffled by trial. "
        "Compression and retries are disabled.",
        "",
        "## Latency",
        "",
        "Values below are **medians of the per-trial statistics**. "
        "Raw successful latency samples and individual trial results are retained.",
        "Latency begins immediately before the client call and includes client and network work; "
        "it is not a server-only measurement.",
        "",
        "| Operation | Concurrency | p50 ms | p95 ms | p99 ms | Achieved success RPS | Errors |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    names = ["rest_resolve", "grpc_resolve", "rest_create", "grpc_create", "http_redirect"]
    for name in names:
        for concurrency in sorted({row["concurrency"] for row in rows}):
            cases = [r for r in rows if r["case"] == name and r["concurrency"] == concurrency]
            valid = [r for r in cases if r["latency_ms"] is not None]
            if not valid:
                raise ValueError(f"No successful samples for {name} concurrency {concurrency}")
            p50, p95, p99 = [
                statistics.median(r["latency_ms"][q] for r in valid) for q in ["p50", "p95", "p99"]
            ]
            rps = statistics.median(r["achieved_success_rps"] for r in valid)
            errors = sum(r["errors"] for r in cases)
            lines.append(
                f"| {name} | {concurrency} | {p50:.3f} | {p95:.3f} | "
                f"{p99:.3f} | {rps:.1f} | {errors} |"
            )
    total = sum(r["requests"] for r in rows)
    failures = sum(r["errors"] for r in rows)
    lines += [
        "",
        f"Total measured attempts: **{total:,}**. Errors: **{failures:,}**. "
        "Percentiles describe successful calls only; failures are reported separately.",
        "",
        "## Application payload sizes",
        "",
        "| Equivalent data | REST JSON bytes | Protobuf bytes |",
        "|---|---:|---:|",
        f"| Create request URL | {payload['rest_create_json_body_bytes']} | "
        f"{payload['grpc_create_protobuf_body_bytes']} |",
        f"| Resolved link representation | {payload['rest_resolve_response_json_bytes']} | "
        f"{payload['grpc_resolve_response_protobuf_bytes']} |",
        "",
        payload["scope"],
        payload["note"],
        "The empty 302 body is intentionally excluded from the Protobuf comparison: "
        "it performs browser navigation rather than returning a full link object.",
        "",
        "## Interpretation",
        "",
        "In this run gRPC's measured transport stack has lower latency than the REST stack. "
        "Protobuf also uses fewer application body bytes for the sample link. "
        "This is evidence for these implementations under these conditions, "
        "not a universal claim about every REST or gRPC service.",
        "",
        "I retain HTTP redirects for browser compatibility. REST/JSON also keeps the small "
        "public management API easy to inspect. gRPC remains a useful typed internal interface; "
        "the result does not justify replacing a browser 302 with an RPC response.",
        "",
        "## Limits and unresolved performance work",
        "",
        "- The local HTTP redirect p99 at concurrency 16 exceeds the SIS 1 50 ms target. "
        "I do not claim that this prototype meets the original production NFRs.",
        "- The dataset is small, not 100 million rows. No 5,000 RPS arrival-rate test was run.",
        "- Closed-loop workers stop issuing work while awaiting a response; achieved RPS is "
        "observed throughput, not a fixed offered-load capacity result. "
        "This test can underrepresent queueing compared with an open-loop test.",
        "- Client scheduling, HTTPX pooling, HTTP version and server adapter overhead are "
        "included. The test does not isolate serialization performance.",
        "- The cache is warm and a single code is hot. Cold-cache behavior and realistic "
        "popularity distributions need separate capacity measurements.",
        "- Local plaintext connections omit WAN latency and TLS costs. "
        "Three trials and 500 samples per cell provide a limited tail estimate.",
        "- A useful next step is profiling client versus server latency, testing "
        "HTTP/2 or a production HTTP stack, multiple API processes, and an open-loop "
        "generator before claiming the original SLO.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "uv run --env-file .env python scripts/benchmark.py \\",
        "  --requests 500 --trials 3 --concurrency 1 16 \\",
        "  --output benchmarks/results/local.json",
        "uv run python scripts/summarize_benchmark.py",
        "```",
        "",
        "Exact numbers will vary. Run correctness tests first and keep the server running "
        "separately during the benchmark. Do not run tests or other load generators concurrently.",
    ]
    output.write_text("\n".join(lines) + "\n")
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("benchmarks/results/local.json"))
    parser.add_argument("--output", type=Path, default=Path("docs/MEASUREMENTS.md"))
    arguments = parser.parse_args()
    summarize(arguments.source, arguments.output)
