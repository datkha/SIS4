# SIS4 verification record

Date: **5 December 2026**, Asia/Almaty. This record separates local code/configuration checks from cluster observations.

## Checks completed

| Check | Observed result | Evidence |
|---|---|---|
| Domain, retries and SIS4 unit tests | **27 passed** | [unit-tests.txt](evidence/unit-tests.txt) |
| Ruff lint | Passed | [lint.txt](evidence/lint.txt) |
| Ruff format check | 53 files already formatted | [format.txt](evidence/format.txt) |
| Shell syntax | 7 scripts passed `bash -n` | [shell-syntax.txt](evidence/shell-syntax.txt) |
| All Kustomize profiles, references and strict schemas | **14 profiles, 284 valid object occurrences; 0 invalid/errors/skipped**, Kubernetes 1.34.3 schemas, kubeconform v0.7.0 | [manifests.json](evidence/manifests.json) |
| Capacity arithmetic from rendered manifests | Completed with explicit illustrative inputs | [capacity-model.json](evidence/capacity-model.json) |

Object occurrences include the same base resources rendered in different profiles; they are not 284 different resources deployed into a cluster. The validator also checks selectors, named ports, configuration references, HPA replica ownership, declared QoS, shutdown settings, canary weights, duplicate SQL initialization content and the vendored metrics-server SHA-256.

The unit tests check configuration parsing, drain-marker reset, readiness/liveness behavior, authenticated opt-in lab fixtures, an in-process in-flight response, percentile handling and capacity calculations. ASGI unit tests do not send real Kubernetes termination signals. Existing storage integration tests require PostgreSQL/Redis and were not run during this SIS4 verification.

## Runtime blocker

Docker Engine checks timed out. A normal `docker desktop restart --timeout 30` failed to stop the existing Docker Desktop/backend/helper processes before its deadline. The final [setup preflight](evidence/docker-preflight.txt) exited before cluster creation. No force quit, factory reset, volume deletion or deletion of another project's containers was performed.

Consequently, the following are **not verified** in this delivery:

- Docker image builds and creation of the SIS4 kind cluster.
- Live Pod QoS status, CPU throttling/p99 measurements and metrics-server availability.
- HPA creating additional Ready Pods, or real node provisioning.
- Live graceful shutdown, routing transitions, canary proportions and rollback.
- Live PostgreSQL dump/restore and storage integration tests.

No SIS4 runtime reports or latency numbers were fabricated. `manifests.json` describes offline declarations; `capacity-model.json` is a calculation. Historical SIS2 measurements and SIS3 records remain historical.

## Complete runtime verification

After Docker Desktop shows a working Engine:

```bash
uv sync --frozen
./scripts/k8s/up.sh
./scripts/k8s/demo.sh
./scripts/highload/demo.sh --scenario all
```

Review every live report listed in [EXPERIMENTS.md](EXPERIMENTS.md), including errors and scope, before updating this record. A failed experiment should remain a failed observation until its cause is fixed. Node autoscaling remains an architectural explanation and Pending-Pod experiment: this kind lab intentionally has no infrastructure provider that provisions new nodes.

The setup is restricted to local cluster `sis4`. Intentional deletion via `down.sh --delete-lab-data` destroys this cluster's local database data and is not a runtime verification step.
