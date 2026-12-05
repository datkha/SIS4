# Verification record

Verified locally on 30 October 2026. This record describes checks actually run, not production guarantees.

| Check | Result |
|---|---|
| `uv run --frozen pytest -q` | 29 passed |
| `ruff check src scripts tests` | Passed |
| `ruff format --check src scripts tests` | Passed |
| `docker compose --profile full build app` | Built successfully |
| Application started from built Docker image | HTTP and gRPC available; readiness returned 200 |
| `scripts/demo.py` against local Python server | Same code on creation replay, real 302, gRPC lookup, persisted count |
| `scripts/demo.py` against Docker application | Same successful behavior |
| Protocol benchmark | 15,000 measured requests; 0 observed errors; raw samples saved |
| Redis container temporarily stopped | Read returned 200 through PostgreSQL fallback |
| PostgreSQL container temporarily stopped | Cached lookup returned 200; uncached lookup returned 503 |
| Dependency recovery | Readiness returned 200 after restart |

The local integration environment used PostgreSQL 17.11 and Redis 7 containers. The outage results are saved in `benchmarks/results/failure-smoke.json`. Protocol numbers and limitations are in `MEASUREMENTS.md`.

The 29 tests cover URL and expiry validation, request fingerprints, code generation, concurrent idempotent creation, payload conflicts, simulated response loss after a real database commit through both protocols, cross-protocol replay, ownership, expiration, code collision retry, batch deduplication, HTTP/gRPC deadlines, cache fallback and bounded client retries.

Some faults are deliberately injected in tests. Real container stop/restart checks are recorded separately. Automated standby failover, TLS termination, multiple application replicas, 100M rows and a fixed 5,000 RPS workload were not tested or deployed. In particular, the local HTTP p99 at concurrency 16 exceeds the SIS 1 target.
