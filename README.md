# SIS 4 — Kubernetes for highload II

Repository for submission: [datkha/SIS4](https://github.com/datkha/SIS4).

**Syrym Datkha, group P1.** I extended my Python URL shortener from SIS 3 with resource and QoS profiles, graceful shutdown, CPU-based HPA, release strategies, database restore checks and a capacity model.

**Verification status, 5 December 2026:** the local cluster is running. All **42 tests** and all **7 SIS4 scenarios** passed in recorded runs. HPA reached 6 Ready API Pods from an initial 3; canary routing returned 180 v1 and 20 v2 responses out of 200; the database dump restored successfully into a separate database. See [verification](docs/VERIFICATION.md), [experiment instructions](docs/EXPERIMENTS.md) and [the Russian defense guide](docs/DEFENSE_RU.md).

## 1. Start the application

Requirements: working Docker Engine, `kubectl`, Python 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/). First setup downloads images and a checksum-verified kind v0.31.0 binary. Allow several GB of Docker memory for the three-node teaching cluster.

```bash
uv sync --frozen
./scripts/k8s/up.sh
./scripts/k8s/demo.sh
```

Open **http://127.0.0.1:8084/docs**. This is cluster `sis4`, namespace `sis4`, with a private `.local/kubeconfig`; the scripts explicitly use context `kind-sis4`. They do not switch your global context or modify the SIS 3 cluster.

```bash
# A short SIS4 scenario, after setup succeeds:
./scripts/highload/demo.sh --scenario qos

# Individual experiments, or all seven sequentially:
./scripts/highload/demo.sh --scenario shutdown
./scripts/highload/demo.sh --scenario releases
./scripts/highload/demo.sh --scenario cpu
./scripts/highload/demo.sh --scenario hpa
./scripts/highload/demo.sh --scenario capacity
./scripts/highload/demo.sh --scenario backup
./scripts/highload/demo.sh --scenario all
```

Experiments change only this teaching cluster, and mostly restore the base profile afterward. HPA installs metrics-server in `kube-system`; it stays installed until cluster deletion. Run scenarios sequentially. The `capacity` scenario reserves CPU without burning it and temporarily creates unschedulable Pods. Backup restoration uses a separate disposable database.

## 2. Architecture and assignment coverage

```mermaid
flowchart LR
    U[Browser localhost 8084] --> T[Traefik Ingress controller]
    I[Ingress rules] -. configuration .-> T
    T --> P[Ready API Pods: normally 3]
    S[Service and EndpointSlices] -. backend discovery .-> T
    P --> R[(Redis cache)]
    P --> DB[(PostgreSQL StatefulSet and PVC)]
    K[kubelet CPU metrics] --> M[metrics-server]
    M --> H[HPA: CPU target 60 percent]
    H -. updates replicas .-> D[API Deployment: 3 to 6]
    D -. maintains .-> P
```

The application still creates short links, returns HTTP 302 redirects and exposes approximate counts. REST is used for browser-facing operations; the existing gRPC adapter remains internal on Service port 50051. SIS 4 focuses on running the application. Redis is optional cache storage; PostgreSQL is the source of truth. Base Traefik discovers ready Pod endpoints from the Service. The canary extension explicitly routes through two internal Services.

| Course topic | Implementation or analysis |
|---|---|
| Requests, limits and QoS | `k8s/base/api.yaml`, `qos-guaranteed`, `qos-best-effort`; observed QoS experiment |
| CPU throttling and p99 | `cpu-low` / `cpu-high`; fixed CPU work, latency samples and cgroup deltas |
| Startup, readiness, liveness | Three probes and separate health endpoints |
| Graceful shutdown | preStop drain marker, routing delay and bounded Uvicorn shutdown |
| HPA | CPU metrics, 3–6 replicas, 60% target and stabilization |
| Cluster autoscaling | Placement experiment and explanation of a provider-backed node autoscaler; not installed in kind |
| Rolling / blue-green / canary | Separate profiles, version observations, promotion and rollback script |
| Stateful workloads | PostgreSQL StatefulSet, PVC, logical backup and separate-database restore |
| Cost of capacity | Manifest-derived requests and explicit hypothetical price inputs |

## 3. Resources and QoS

One API Pod requests **100m CPU / 128Mi RAM** and has limits of **500m / 256Mi**. `1000m` is one CPU core; `128Mi` is 128 × 1,048,576 bytes. Requests guide placement and CPU allocation under contention; unused CPU can be borrowed up to the configured limit. A CPU limit can throttle execution. A memory limit can lead to an OOM kill; memory does not behave like CPU throttling. These are lab starting values, not values derived from a production load test. [Kubernetes resource management](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/).

| Profile | API CPU request / limit | API memory request / limit | Expected Pod QoS |
|---|---|---|---|
| Base | 100m / 500m | 128Mi / 256Mi | Burstable |
| `qos-guaranteed` | 250m / 250m | 256Mi / 256Mi | Guaranteed |
| `qos-best-effort` | none / none | none / none | BestEffort |

For the one-container Pods used here, matching CPU and memory requests and limits produces Guaranteed QoS. Across multi-container Pods every container must meet the corresponding requirements. Admission defaults can change a declared BestEffort profile. QoS influences behavior under resource pressure; Guaranteed does not promise zero restarts or a latency SLO. [Pod QoS](https://kubernetes.io/docs/concepts/workloads/pods/pod-qos/).

The CPU experiment keeps the request at 50m and memory at 128Mi / 256Mi, changing only the CPU limit from **100m to 1000m**. It targets the Pod IP directly to isolate CPU latency from Service readiness withdrawal; probe warnings are reported separately. Both profiles remain Burstable. It runs fixed PBKDF2 work at concurrency 8, on the same target node, and records three trials plus changes in `nr_periods`, `nr_throttled` and throttled time. The expected mechanism is that quota waits add latency, especially to the tail; actual results must come from the experiment. `p99` is the latency at or below which approximately 99% of successful measured calls fall. The experiment is synthetic CPU work, not URL redirect capacity. In this run, median trial p99 was **2097.4 ms at 100m** and **192.0 ms at 1000m**, with 600 successful measured requests per profile and no measured request errors. Throttling remained observable in both profiles.

## 4. Probes and graceful shutdown

| Probe | Endpoint | Purpose and configuration |
|---|---|---|
| Startup | `/health/live` | Allows roughly 120 seconds of startup checks before restart; gates other probes |
| Readiness | `/health/ready` | PostgreSQL check and not draining; every 2 seconds, one failure withdraws readiness |
| Liveness | `/health/live` | Checks application responsiveness without a database dependency; 3 failures at 10-second intervals |

Readiness controls eligibility for normal Service traffic; it does not restart a container. Startup/liveness failures can trigger restarts. A DB outage deliberately removes the API from routing, including cached-read paths. This conservative choice avoids advertising an API whose write and statistics operations cannot work. Redis failure alone does not fail readiness. [Probe semantics](https://kubernetes.io/docs/concepts/workloads/pods/probes/).

```mermaid
sequenceDiagram
    participant K as kubelet
    participant H as preStop hook
    participant A as API process
    participant N as Network routing
    K->>H: Begin termination; 30-second grace starts
    H->>A: Write drain marker in shared tmp volume
    A-->>K: Readiness becomes 503
    K-->>N: Endpoint readiness / termination changes propagate
    H->>H: Wait 5 seconds
    K->>A: SIGTERM after hook returns
    A->>A: Stop accepting; wait up to 8 seconds for HTTP work
    A->>A: Stop gRPC, flush counters, close connections
    A-->>K: Exit before grace expires, if cleanup completes
```

Implementation: `src/shortener/pre_stop.py`, `lifecycle.py`, `http_api.py` and `main.py`. The 30-second Pod budget includes the hook; it is not an extra 30 seconds after it. The nominal budget is 5 seconds of drain delay + 8 seconds for HTTP work + time for gRPC/counter/connection cleanup. The slow 7-second fixture checks a request spanning the hook and SIGTERM. The delay allows propagation but cannot guarantee that every router has updated in every environment. Forced shutdown, host failure or an overlong request can still lose work. [Pod termination](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/) and [Uvicorn settings](https://uvicorn.dev/settings/).

## 5. HPA and node autoscaling

The HPA overlay uses `autoscaling/v2`, min 3 / max 6 replicas and CPU target **60% of requests**. With a 100m request, that target is approximately 60m average CPU per API Pod, not 60% of the 500m limit. A simplified example: 3 replicas at 120% request utilization give `ceil(3 × 120 / 60) = 6` desired replicas. Real decisions also consider available metrics, tolerance and stabilization. The overlay omits `spec.replicas` so subsequent declarative applies do not keep overriding HPA. [HPA algorithm](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/).

metrics-server v0.8.1 is vendored with its source and checksum. The local overlay allows self-signed kubelet certificates with `--kubelet-insecure-tls`; production should configure trusted certificates instead. Scale-up allows up to 2 Pods per 15 seconds. Scale-down uses a 60-second stabilization window and up to 50% per 30 seconds.

HPA adds **Pods**. A node autoscaler provisions or removes **nodes** through an infrastructure provider. If Pods cannot fit by requests, HPA alone leaves them Pending. `pending.py` demonstrates that scheduling condition on the two kind workers. It does not provision machines. A cloud deployment would need a compatible autoscaler, provider permissions, worker group limits, suitable node sizes and topology/storage constraints. [Node autoscaling](https://kubernetes.io/docs/concepts/cluster-administration/node-autoscaling/).

CPU is a useful teaching signal; real I/O-heavy URL traffic may need request rate, queue length or latency metrics. More API replicas also create more DB connections: a pool maximum of 10 per process means up to 30 connections at 3 replicas and 60 at 6, before other clients. HPA cannot remove a database bottleneck.

## 6. Release strategies

The setup builds `sis4-shortener:1.0.0` with build marker `v1` and `1.1.0` with `v2`. Both contain the same functional application code. `/api/v1/instance` exposes the baked marker so routing can be observed without inventing a feature change.

| Strategy | Mechanism in this project | Capacity and tradeoff |
|---|---|---|
| Rolling | `rolling-v2`; maxUnavailable 0, maxSurge 1; Deployment creates a new ReplicaSet | Normally 3 plus 1 active Pod; draining Pods can briefly consume additional resources |
| Blue-green | Prepare 3 green Pods beside the existing 3 stable blue Pods; switch Service selector to green; switch back for rollback | Approximately two complete API fleets; allow endpoint propagation and compatible DB schemas |
| Canary | Traefik weighted service sends 90% to stable and 10% to candidate; promote to 100% candidate or restore base | 3 stable + 1 candidate Pod; weights come from routing, not the replica ratio |

The canary weights are a **Traefik file-provider extension**, not a standard Ingress field. `canary-10/routing.yaml` defines the weights and internal Service backends. A finite sample need not produce exactly 10% candidate responses. The promotion changes generated configuration; this single-controller lab rolls Traefik to load it and may briefly interrupt traffic. The script checks stage outcomes, not uninterrupted availability throughout a release. [Deployment rollout behavior](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/) and [Traefik weighted services](https://doc.traefik.io/traefik/reference/routing-configuration/http/load-balancing/service/).

In production I would compare error rate, p99, saturation and business outcomes before promotion, use compatible expand/contract migrations, automate rollback criteria and provide ingress redundancy. A successful readiness check alone does not prove a release is good.

## 7. Stateful workloads and database recovery

PostgreSQL runs as **one StatefulSet replica**, with stable identity `postgres-0` and a 1Gi ReadWriteOnce PVC. The StatefulSet gives identity/storage association; it does not configure PostgreSQL replication. Increasing its replica count would create independent databases, not a safe database cluster. In kind the local volume survives ordinary Pod replacement but remains tied to the local node/cluster. [StatefulSets](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/).

`backup.py` creates a link, takes `pg_dump --format=custom`, restores it with `pg_restore` into a newly named disposable database, verifies that link and deletes only the temporary database. The dump is under ignored `.local/backup.dump`. This tests a logical restore, not failover or point-in-time recovery. Production needs protected off-cluster backups, tested restore procedures and an explicit RPO/RTO; replicated storage or a database operator addresses different failure modes. [PostgreSQL SQL dumps](https://www.postgresql.org/docs/17/backup-dump.html).

Redis remains a disposable cache. API counters are buffered separately in each Pod and flushed periodically; abrupt termination can lose counts. Graceful shutdown attempts a bounded final flush but does not make these counts exact. SQL initialization runs only for an empty data directory; editing the SQL ConfigMap is not a migration.

## 8. Capacity and cost

```bash
uv run --frozen python -m scripts.highload.capacity \
  --node-cpu 2 --node-memory-mib 2048 --minimum-workers 2 \
  --node-price-per-hour 0.10 --hours 730
```

This offline model reads requests from rendered manifests. The example assumes 2 allocatable CPU cores and 2048Mi per worker, a minimum of 2 workers and a **hypothetical** price of $0.10 per worker-hour. It is not a provider quote or a bill for kind.

| Scenario | API Pods modeled | Total requested CPU | Total requested memory |
|---|---|---|---|
| Base | 3 | 500m | 608Mi |
| Rolling active surge | 4 | 600m | 736Mi |
| Rolling with old Pods still terminating, illustrative | 6 | 800m | 992Mi |
| Blue-green prepared | 6 | 800m | 992Mi |
| Canary | 4 | 600m | 736Mi |
| HPA minimum, including metrics-server | 3 | 600m | 808Mi |
| HPA maximum, including metrics-server | 6 | 900m | 1192Mi |

Base totals include API, PostgreSQL, Redis and Traefik. The model's lower bound is `max(ceil(total CPU / worker CPU), ceil(total RAM / worker RAM))`, with a separate oversized-Pod check. Exact placement, system workload overhead, affinity, failure headroom and real utilization require further planning. Limits and actual usage may exceed requests. The terminating-Pod row is one planning scenario, not a universal upper bound for repeated overlapping rollouts.

All listed scenarios fit the aggregate capacity of one hypothetical worker, but the assumed minimum is two, so the illustrative worker charge is **2 × $0.10 × 730 = $146/month**. It excludes control-plane fees, disks/backups, network, load balancers and other services. Scaling replicas increases cost when it consumes billable capacity or causes additional nodes; it is not automatically a per-Pod charge.

## 9. Inspection and verification

```bash
./scripts/k8s/kubectl.sh -n sis4 get pods,hpa -o wide
./scripts/k8s/kubectl.sh -n sis4 top pods
./scripts/k8s/kubectl.sh -n sis4 describe hpa shortener
./scripts/k8s/kubectl.sh -n sis4 get events --sort-by=.lastTimestamp

# Offline checks, without Docker:
uv run --frozen ruff check .
uv run --frozen python -m pytest tests/test_domain.py tests/test_retries.py tests/test_sis4.py -q
uv run --frozen python -m scripts.k8s.validate
```

For strict schemas, install kubeconform v0.7.0 and pass `--kubeconform /path/to/kubeconform` to the validator. Evidence under `docs/evidence` distinguishes declarations, calculations and live observations. Historical SIS 2 performance data and SIS 3 records are retained as history; they do not establish SIS 4 runtime behavior or 5000 RPS capacity.

To intentionally remove this lab **and its local PostgreSQL volume**, use `./scripts/k8s/down.sh --delete-lab-data`.
