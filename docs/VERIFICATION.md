# SIS4 verification record

**5 December 2026, Asia/Almaty. Runtime verification completed.** Docker is available, cluster `sis4` is running and the base application has three Ready API Pods.

## Code and configuration

| Check | Result | Evidence |
|---|---|---|
| Full suite with real PostgreSQL and Redis | **42 passed**, including 14 storage/protocol integration tests | [tests.txt](evidence/tests.txt), [JUnit](evidence/tests.xml) |
| Domain, retries and SIS4 tests without storage | **28 passed** | [unit-tests.txt](evidence/unit-tests.txt) |
| Ruff lint and format | Passed | [lint.txt](evidence/lint.txt), [format.txt](evidence/format.txt) |
| Shell syntax | 7 scripts passed | [shell-syntax.txt](evidence/shell-syntax.txt) |
| Strict Kubernetes 1.34.3 schemas and references | **14 profiles, 284 valid object occurrences; 0 invalid/errors/skipped** | [manifests.json](evidence/manifests.json) |
| Capacity arithmetic | Passed with hypothetical inputs | [capacity-model.json](evidence/capacity-model.json) |

The 284 occurrences include base resources rendered in multiple profiles. The validator checks expected namespaces, ServiceAccount binding namespaces, selectors, references, ports, QoS, HPA settings and shutdown declarations.

## Live observations

[Report index](evidence/scenario-summary.json): the baseline and seven SIS4 scenarios passed in recorded runs after fixes. The initial combined run stopped on failures retained below.

| Scenario | Observed result | Evidence |
|---|---|---|
| Baseline | Ingress, create/idempotency/conflict, real 302, multiple API Pods, internal DNS/gRPC and replacement passed | [kubernetes.json](evidence/kubernetes.json) |
| QoS | Three Ready Pods observed as Burstable, Guaranteed and BestEffort in turn | [qos.json](evidence/qos.json) |
| Shutdown | Readiness 503; in-flight 7-second request returned 200; three API Pods Ready afterward | [graceful-shutdown.json](evidence/graceful-shutdown.json) |
| Releases | Rolling v2; blue-green switch/rollback; canary **180 v1 + 20 v2** of 200; full promotion and rollback | [releases.json](evidence/releases.json) |
| CPU | 600 successful measured requests per profile, no request errors; median trial p99 **2097.4 ms at 100m**, **192.0 ms at 1000m** | [cpu-throttling.json](evidence/cpu-throttling.json) |
| HPA | Real CPU metrics; Ready replicas **3 → 6**; no load errors | [hpa.json](evidence/hpa.json) |
| Placement | Three idle Pods requested 7000m each; a Pod became Unschedulable due to insufficient CPU on the two workers | [pending-capacity.json](evidence/pending-capacity.json) |
| Restore | 6720-byte custom dump restored to a separate DB; known link verified; source DB not overwritten | [database-backup.json](evidence/database-backup.json) |

CPU testing addresses the Pod directly, bypassing Service readiness. It uses fixed PBKDF2 work at concurrency 8 on the same target node. The approximately 10.9 ratio compares median trial p99 values, not pooled p99. Both profiles still throttled: roughly 98.7–99.0% of quota periods at 100m versus 87.5–88.0% at 1000m. These are not percentages of delayed requests. Raw samples and cgroup deltas are retained. This is not URL redirect capacity or proof of an SLO.

The HPA load generator runs inside one API Pod and contributes CPU usage. All kind nodes share one physical computer. [Environment](evidence/runtime-environment.json): Docker 29.2.1, 10 Docker CPUs, approximately 7.65Gi RAM, Kubernetes 1.34.3.

## Issues corrected

- The root Kustomize file still named SIS3. It now names SIS4, and namespace assertions were added. The accidentally created namespace in this new teaching cluster was removed.
- Readiness connections after SIGTERM caused port-forward to exit on connection-refused and tear down existing streams. The test now stops probing after the first 503. Application logs showed completion; the corrected client receives the response. [Failed observation](evidence/graceful-shutdown-initial-failure.json), [diagnostic](evidence/shutdown-portforward-debug.txt).
- Canary sampling started during controller replacement. It now waits for the old controller Pod to finish and routing to respond. Plain-text ingress errors retain their HTTP status. [Initial failure](evidence/releases-initial-failure.json). This does not prove zero downtime during replacement.
- The first CPU test used a Service. At 100m a readiness timeout withdrew its backend, causing six connection errors. Direct Pod addressing isolates CPU latency; probe warnings are recorded separately. The original Service availability failure remains evidence. [Failed run](evidence/cpu-service-path-initial-failure.json), [events](evidence/cpu-service-path-initial-events.json).

## Reproduce

```bash
uv sync --frozen
./scripts/k8s/up.sh
./scripts/k8s/demo.sh
./scripts/highload/demo.sh --scenario all
```

Full tests used temporary port-forwards of this cluster's PostgreSQL and Redis to host ports 15432 and 16379, plus the demonstration database URL and Redis URL as environment variables. Those forwarding processes were closed afterward. The base application remains at http://127.0.0.1:8084/docs. HPA and temporary experiment Deployments are removed; metrics-server remains installed.

## Limits

No infrastructure-backed node autoscaler or cloud machine was provisioned. Node autoscaling is covered by the Pending-Pod experiment and architecture explanation. There is no machine-level HA, PostgreSQL replication/failover, production RPO/RTO, continuous release-availability measurement or demonstrated 5000 RPS capacity. Historical SIS2 results do not establish Kubernetes performance. The cost model uses an assumed price. Deleting this local cluster destroys its database volume.
