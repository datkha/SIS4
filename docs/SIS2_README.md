# URL Shortener SIS 2

**Syrym Datkha, group P1.** Protocol implementation of my SIS 1 URL shortener.

I keep REST/JSON and HTTP redirects as the public interface because ordinary browsers can follow a `302 Location` response directly. I also implement a gRPC/Protobuf interface over the **same service and PostgreSQL repository**, and measure equivalent operations rather than assuming either protocol is always faster.

## Run locally

Requirements: Docker with Compose and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv installs the requested Python version when needed.

```bash
docker compose up -d --wait postgres redis
uv sync --python 3.12 --frozen
cp .env.example .env
uv run --env-file .env python -m shortener.main
```

The service exposes:

- REST and browser redirects: `http://127.0.0.1:8000`
- Interactive HTTP API documentation: `http://127.0.0.1:8000/docs`
- gRPC: `127.0.0.1:50051`
- Liveness: `/health/live`; database readiness: `/health/ready`.

The default key `local-demo-key` is a **local demonstration credential**, mapped to owner 42. Replace it through `API_KEY` before using a different environment. This prototype does not implement account registration or a multi-user key management service.

Alternatively, run the application and dependencies entirely in Docker:

```bash
docker compose --profile full up --build -d --wait
curl --fail http://127.0.0.1:8000/health/ready
```

Do not run the local Python server and the Docker app on the same ports simultaneously. Stop the Python server first. PostgreSQL and Redis ports are bound to loopback. Use `docker compose down` to stop the stack; this preserves PostgreSQL data.

## Demo

With the server running, open another terminal in this repository:

```bash
uv run --env-file .env python scripts/demo.py
```

This creates a link, repeats creation with the same idempotency key, checks that the returned code is unchanged, observes an actual HTTP 302, resolves the same code through gRPC, and reads the asynchronously saved redirect count. It does not visit the external destination.

Manual HTTP example:

```bash
curl -i http://127.0.0.1:8000/api/v1/links \
  -H 'Authorization: Bearer local-demo-key' \
  -H 'Idempotency-Key: my-first-link' \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com/article"}'
```

Copy the returned `code` into the requests below:

```bash
curl -i http://127.0.0.1:8000/YOURCODE
curl -s http://127.0.0.1:8000/api/v1/links/YOURCODE/stats \
  -H 'Authorization: Bearer local-demo-key'
```

`YOURCODE` is a placeholder; real codes have eight Base62 characters. Reusing `my-first-link` with a different URL gives `409`, rather than silently returning the wrong result.

## What SIS 2 adds to SIS 1

| Requirement | Implementation and evidence |
|---|---|
| Implement the previous design | Create, redirect, expiration, ownership checks and approximate redirect counts |
| Protocol choice | REST/HTTP for browsers; real gRPC interface for comparison |
| Idempotency | Required `Idempotency-Key` or gRPC `idempotency-key`, PostgreSQL-backed reservation and result reference |
| Timeouts | HTTP operation budget, gRPC deadlines, DB statement/lock/pool limits, short Redis timeouts |
| Retries | Explicit clients with three attempts, exponential backoff with jitter and a total deadline |
| Latency measurements | Warmed REST, gRPC and public redirect measurements, p50/p95/p99 and errors |
| Payload measurements | Actual JSON and Protobuf application body sizes |
| Repository documentation | This README, two diagrams, protocol decision and a measurement report |

Unlike the SIS 1 base contract, **SIS 2 creation requires an idempotency key**. I added this because retries can otherwise create duplicate links after a response is lost.

## Architecture

```mermaid
flowchart LR
    Browser[Browser or HTTP client] --> REST[FastAPI REST and 302 redirect]
    RPC[gRPC client] --> GRPC[gRPC Python adapter]
    REST --> Service[Shared ShortenerService]
    GRPC --> Service
    Service --> Cache[(Redis link cache)]
    Service --> Repo[PostgresRepository and bounded pool]
    Repo --> DB[(PostgreSQL)]
    REST -. issued redirect count .-> Buffer[Bounded in-memory counter buffer]
    Buffer -. transaction with batch ID .-> Repo
```

Both adapters run in one Python process and use one async event loop. The comparison is therefore between transport stacks around shared application logic, not two separately optimized implementations. A reverse proxy, multiple API replicas and a standby database remain **SIS 1 deployment choices**; they are not deployed in this SIS 2 local stack. HTTP and gRPC are plaintext on loopback for the demonstration. A remote deployment needs TLS termination and certificate configuration.

```mermaid
sequenceDiagram
    participant C as Client
    participant A as HTTP or gRPC adapter
    participant S as Shared service
    participant P as PostgreSQL
    C->>A: Create URL with idempotency key K
    A->>S: Validated command and owner
    S->>P: BEGIN and reserve owner plus K
    alt First use of K
        S->>P: Insert link and store result code
    else K already exists
        S->>P: Check request fingerprint and read existing result
    end
    S->>P: COMMIT
    A-->>C: Original created link
    Note over C,P: Lost response can be retried with K without another link
```

## Code map

| File | Responsibility |
|---|---|
| `src/shortener/http_api.py` | HTTP routes, response status codes, validation and server deadline |
| `src/shortener/grpc_api.py` | gRPC adapter, metadata, error mapping and deadlines |
| `src/shortener/service.py` | Authentication, shared creation, lookup and ownership rules |
| `src/shortener/domain.py` | Link model, URL validation, random codes and request fingerprint |
| `src/shortener/repository.py` | SQL, transactions, pool limits and idempotency reservation |
| `src/shortener/cache.py` | Redis cache-aside support with bounded socket waits |
| `src/shortener/counters.py` | Approximate batch counting with retry deduplication |
| `src/shortener/client.py` | Bounded, retry-safe creation clients for both protocols |
| `proto/shortener.proto` | gRPC service and Protobuf schema |
| `scripts/benchmark.py` | Reproducible measurements without automatic retries |
| `tests/` | Domain, retry and real-storage integration checks |

Generated bindings are committed for convenience. Regenerate them after changing the schema:

```bash
uv run python scripts/generate_proto.py
```

## API contract

| HTTP endpoint | gRPC equivalent | Result |
|---|---|---|
| `POST /api/v1/links` | `CreateLink` | Created link; requires owner key and idempotency key |
| `GET /{code}` | None | Browser 302 with Location; increments approximate count |
| `GET /api/v1/links/{code}` | `ResolveLink` | Read-only link representation, used for equivalent protocol comparison |
| `GET /api/v1/links/{code}/stats` | `GetStats` | Persisted count; requires the owner key |

`GET /api/v1/links/{code}` and `ResolveLink` do **not** record a redirect. They return equivalent fields: `code`, `short_url`, `url`, `created_at` and optional `expires_at`. Protobuf omits an absent optional field; JSON uses `null`. A gRPC client cannot return a native browser HTTP redirect, so I do not compare a 302 response with a full gRPC link representation.

Create request: `{"url":"https://example.com/article","expires_at":null}`. Expiry must include a timezone and must be in the future for a new creation. A replay can still return its original result after that link has expired. URLs are limited to 2,048 UTF-8 bytes, must be absolute HTTP(S), cannot contain credentials or control characters, and cannot point to this service's own configured hostname. Original path/query case and order are preserved. The service does not fetch the external page.

| Condition | HTTP | gRPC |
|---|---|---|
| Created, including identical replay | 201 | OK with original result |
| Invalid request or missing idempotency key | 400 | INVALID_ARGUMENT |
| Missing or wrong owner key | 401 | UNAUTHENTICATED |
| Statistics belong to another owner | 403 | PERMISSION_DENIED |
| Code not found | 404 | NOT_FOUND |
| Same key with a different payload | 409 | ALREADY_EXISTS |
| Link expired | 410 | FAILED_PRECONDITION |
| Database unavailable or saturated | 503 | UNAVAILABLE |
| Operation deadline exceeded | 504 | DEADLINE_EXCEEDED |

HTTP errors use `{"error":{"code":"...","message":"..."}}`. A replay includes `Idempotency-Replayed: true`; gRPC uses initial metadata `idempotency-replayed`. Redirect responses and JSON reads use `Cache-Control: no-store`.

## Idempotency and retry semantics

The idempotency key is scoped by owner and retained for **24 hours**. In one PostgreSQL transaction, the service reserves `(owner_id, key)`, compares the request fingerprint when the key already exists, creates the link if needed, and stores its code. A competing request for the same key waits for the first transaction or receives a temporary storage error if its lock deadline is exceeded. Clients can retry that temporary error using the same key.

The fingerprint includes the exact original URL and normalized UTC expiry. A different payload cannot reuse an active key. Separate keys may intentionally create separate short links for the same URL. After 24 hours, reuse of the key may create a new link; it is not an eternal exactly-once guarantee. Random code collisions are handled by the primary key plus up to five generation attempts.

`RestClient` and `GrpcClient` retry only temporary transport failures, unavailable responses and deadline failures. They reuse the **same payload and key**, allow at most three attempts, use jittered exponential delays, and enforce one two-second total deadline. Each attempt receives at most 750 ms of the remaining budget. Validation, authentication and conflict failures are not retried. The public redirect is not automatically retried because issued redirects affect the counter.

## Timeouts and bounded work

| Boundary | Default |
|---|---|
| HTTP service operation | 1,000 ms, can only be shortened with `X-Request-Timeout-Ms` |
| gRPC service operation | Minimum of caller deadline and 1,000 ms |
| PostgreSQL statement | 500 ms |
| PostgreSQL lock wait | 300 ms |
| Pool acquisition | 150 ms; 10 connections; at most 50 waiters |
| Redis connect and socket operation | 30 ms each, no automatic Redis retries |
| Creation SDK | 2 seconds total, at most 3 attempts |

These safety timeouts are not the SIS 1 p99 latency target. A 1,000 ms upper budget does not prove p99 below 50 ms. Deadline cancellation can race a database commit; a timeout is not proof that nothing was saved. That is why creation retries require idempotency.

The HTTP server limits concurrent connections/tasks, and gRPC limits concurrent RPCs. This prototype does not implement distributed per-owner rate limiting, singleflight cache misses, Redis circuit breaking, TLS, a load balancer or automated database failover. They must not be claimed as already running features.

## Caching and statistics

Redis stores immutable mappings with expiry information. Positive TTL is randomly selected from 54 to 60 minutes, capped by the link expiry. The service checks link expiry even on a cache hit. Redis uses `allkeys-lfu`; cache failure causes a bounded PostgreSQL fallback, never an invented 404.

Only the public `GET /{code}` records a redirect. Each process accumulates per-code deltas, then writes batches every second. Registration of `batch_id` and counter UPSERTs is transactional. The same uncertain batch retains its UUID on retry, so a lost database acknowledgment does not double-apply it.

Buffers allow at most 10,000 distinct pending codes; an uncertain batch is retried for up to 60 seconds. Overflow/abandoned batch counts appear in `dropped_redirect_counts`. Process termination can lose buffered counts. These are **approximate issued redirects**, not unique visitors or confirmed page loads. The statistics `as_of` field is the aggregate read time, not a completeness watermark. Exact lossless analytics would require durable event acknowledgment and retry-safe processing.

Run transient-key maintenance periodically on a real deployment:

```bash
uv run --env-file .env python scripts/cleanup.py
```

It removes expired idempotency records and batch IDs older than 24 hours. The retry window is much shorter. Expired link rows are retained, so old codes are never reassigned.

## Tests and measurements

Start the database containers, then run:

```bash
uv run pytest -q
uv run ruff check src scripts tests
uv run ruff format --check src scripts tests
```

Integration tests use real PostgreSQL and Redis. Fault tests identify where a controlled fault is injected; they are not evidence of a multi-node failover deployment.

With the application running separately:

```bash
uv run --env-file .env python scripts/benchmark.py \
  --requests 500 --trials 3 --concurrency 1 16 \
  --output benchmarks/results/local.json
```

Read [the measurement report](MEASUREMENTS.md), [the protocol decision](PROTOCOL_DECISION.md), and [the defense guide](SIS2_DEFENSE_RU.md). Raw results include successful request latencies, failures, dependency versions and environment details. This is a **closed-loop local comparison**, not a 5,000 RPS capacity certification or a run against 100 million rows.

## References

- [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/)
- [gRPC deadlines](https://grpc.io/docs/guides/deadlines/)
- [gRPC retry guide](https://grpc.io/docs/guides/retry/)
- [PostgreSQL INSERT and conflict handling](https://www.postgresql.org/docs/17/sql-insert.html)
- [Psycopg connection pools](https://www.psycopg.org/psycopg3/docs/advanced/pool.html)
- [Redis eviction](https://redis.io/docs/latest/develop/reference/eviction/)
- [HTTP semantics RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html)

## Submission

Submit the Git repository URL with this README, source code, schema, tests and measurement files. The English implementation report is in `docs/MEASUREMENTS.md`; the Russian walkthrough is study material for the defense.

Optional local outage demonstration:

```bash
uv run --env-file .env python scripts/failure_smoke.py
```

This script temporarily stops this project's Redis and PostgreSQL containers and restarts them. Run it separately from benchmarks. It checks real Redis fallback, cached reads during a PostgreSQL outage, and recovery. It does not test standby failover.
