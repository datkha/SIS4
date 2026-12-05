# Protocol measurements

Measured at 2026-10-30T22:19:25.816370+05:00 (Asia/Almaty).
Raw source: `benchmarks/results/local.json`; run ID `fd9ec10a-934f-4777-9b0a-54c37434b4c4`.

## Setup

- Python 3.12.13, macOS-15.6.1-arm64-arm-64bit, 10 logical CPUs.
- Server: a separate single-process FastAPI and grpc.aio application.
- PostgreSQL and Redis are real local Docker services, not memory mocks.
- Both clients run on the same machine over plaintext loopback.
- REST uses HTTP/1.1 keep-alive; gRPC uses an HTTP/2 channel.
- 3 trials, 500 measured requests per trial/case/concurrency, plus 30 unmeasured warmup calls per operation.
- A single warm code is resolved repeatedly. Creation uses new keys and performs real database transactions. Only public redirects increment counters.
- Case order is deterministically shuffled by trial. Compression and retries are disabled.

## Latency

Values below are **medians of the per-trial statistics**. Raw successful latency samples and individual trial results are retained.
Latency begins immediately before the client call and includes client and network work; it is not a server-only measurement.

| Operation | Concurrency | p50 ms | p95 ms | p99 ms | Achieved success RPS | Errors |
|---|---:|---:|---:|---:|---:|---:|
| rest_resolve | 1 | 1.957 | 2.708 | 3.359 | 496.1 | 0 |
| rest_resolve | 16 | 11.044 | 89.393 | 175.582 | 636.1 | 0 |
| grpc_resolve | 1 | 0.741 | 1.254 | 1.847 | 1240.8 | 0 |
| grpc_resolve | 16 | 3.179 | 4.260 | 5.080 | 4903.9 | 0 |
| rest_create | 1 | 3.755 | 5.132 | 6.094 | 262.3 | 0 |
| rest_create | 16 | 15.880 | 98.579 | 192.071 | 536.0 | 0 |
| grpc_create | 1 | 2.384 | 3.619 | 4.349 | 392.5 | 0 |
| grpc_create | 16 | 9.283 | 12.742 | 24.192 | 1634.7 | 0 |
| http_redirect | 1 | 1.711 | 2.528 | 3.218 | 560.8 | 0 |
| http_redirect | 16 | 13.957 | 75.489 | 116.207 | 634.0 | 0 |

Total measured attempts: **15,000**. Errors: **0**. Percentiles describe successful calls only; failures are reported separately.

## Application payload sizes

| Equivalent data | REST JSON bytes | Protobuf bytes |
|---|---:|---:|
| Create request URL | 191 | 184 |
| Resolved link representation | 315 | 255 |

Application bodies only. Excludes HTTP headers, HPACK, gRPC 5-byte envelope, HTTP/2 frames, TCP and TLS.
GET resolve carries code in the URL path; its request body is empty. It is not compared to a protobuf request body as though fields were absent.
The empty 302 body is intentionally excluded from the Protobuf comparison: it performs browser navigation rather than returning a full link object.

## Interpretation

In this run gRPC's measured transport stack has lower latency than the REST stack. Protobuf also uses fewer application body bytes for the sample link. This is evidence for these implementations under these conditions, not a universal claim about every REST or gRPC service.

I retain HTTP redirects for browser compatibility. REST/JSON also keeps the small public management API easy to inspect. gRPC remains a useful typed internal interface; the result does not justify replacing a browser 302 with an RPC response.

## Limits and unresolved performance work

- The local HTTP redirect p99 at concurrency 16 exceeds the SIS 1 50 ms target. I do not claim that this prototype meets the original production NFRs.
- The dataset is small, not 100 million rows. No 5,000 RPS arrival-rate test was run.
- Closed-loop workers stop issuing work while awaiting a response; achieved RPS is observed throughput, not a fixed offered-load capacity result. This test can underrepresent queueing compared with an open-loop test.
- Client scheduling, HTTPX pooling, HTTP version and server adapter overhead are included. The test does not isolate serialization performance.
- The cache is warm and a single code is hot. Cold-cache behavior and realistic popularity distributions need separate capacity measurements.
- Local plaintext connections omit WAN latency and TLS costs. Three trials and 500 samples per cell provide a limited tail estimate.
- A useful next step is profiling client versus server latency, testing HTTP/2 or a production HTTP stack, multiple API processes, and an open-loop generator before claiming the original SLO.

## Reproduce

```bash
uv run --env-file .env python scripts/benchmark.py \
  --requests 500 --trials 3 --concurrency 1 16 \
  --output benchmarks/results/local.json
uv run python scripts/summarize_benchmark.py
```

Exact numbers will vary. Run correctness tests first and keep the server running separately during the benchmark. Do not run tests or other load generators concurrently.
