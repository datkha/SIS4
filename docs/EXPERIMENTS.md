# SIS4 experiment guide

Run from the repository root. Start with `uv sync --frozen` and `./scripts/k8s/up.sh`. The setup must finish before live experiments can work. All Kubernetes commands use the project kubeconfig and `kind-sis4`. Do not run experiments concurrently.

Recorded local observations are listed in [VERIFICATION.md](VERIFICATION.md). Re-running an experiment replaces its current JSON report, including with a failure result if a check fails. Expected behavior is not a substitute for reading the actual report.

| Command | What is changed and checked | Report in `docs/evidence/` |
|---|---|---|
| `./scripts/highload/demo.sh --scenario qos` | Applies three resource profiles; waits for Pods and checks actual `status.qosClass` | `qos.json` |
| `./scripts/highload/demo.sh --scenario shutdown` | Opens a 7-second fixture against one Pod; deletes it, observes readiness 503 and checks that the original response completes | `graceful-shutdown.json` |
| `./scripts/highload/demo.sh --scenario releases` | Rolling replacement; prepare/switch/rollback blue-green; weighted canary, promotion and rollback | `releases.json` |
| `./scripts/highload/demo.sh --scenario cpu` | Three trials per limit, 200 requests per trial, concurrency 8; raw latency samples and cgroup deltas | `cpu-throttling.json` |
| `./scripts/highload/demo.sh --scenario hpa` | Installs metrics-server, loads the API for 120 seconds, observes metrics and additional Ready replicas | `hpa.json` |
| `./scripts/highload/demo.sh --scenario capacity` | Three idle reservations each requesting 70% of one worker's CPU; at least one Pod cannot fit on two workers | `pending-capacity.json` |
| `./scripts/highload/demo.sh --scenario backup` | Dumps live PostgreSQL, restores a separate DB, verifies a fixture and drops that temporary DB | `database-backup.json` |

`--scenario all` runs them sequentially and stops on the first failure. CPU trials can take several minutes on a throttled laptop. Individual reports retain failure status and observations when a scenario fails. A pass means that the script's stated checks passed; it does not establish production reliability.

## CPU experiment interpretation

`ENABLE_LAB_ENDPOINTS` defaults to false in application settings. The isolated Kubernetes lab explicitly enables it. `/api/v1/lab/work` and `/slow` require the same API key as authenticated operations. Work iterations are fixed by configuration, not supplied by the caller. PBKDF2 runs in a worker thread so the event loop can answer probes.

The experiment compares 100m and 1000m CPU limits while keeping the target node, work, request size, concurrency, request CPU and memory settings constant. The target is a separate `cpu-lab` Pod, addressed directly by its Pod IP to isolate CPU latency from Service readiness withdrawal. Warning events, including probe failures, are recorded separately. This bypass is only for the experiment and does not demonstrate normal Service availability. The load generator uses another API Pod, preferably on another kind worker. Both workers still share one physical computer, so CPU contention and laptop state affect results.

For each trial the report includes:

- `p50_ms`, `p95_ms`, `p99_ms`: nearest-rank percentiles of successful client-observed calls, including connection/network/client work.
- `achieved_success_rps`: successes divided by elapsed wall time.
- `errors`: HTTP errors and transport exceptions, recorded separately from successful-call percentiles.
- `cgroup_delta.nr_throttled / nr_periods`: fraction of observed quota periods that involved throttling, not percentage of requests delayed.
- `throttled_usec`: cgroup throttled time normalized to microseconds; it is not application request latency and must not be interpreted as a simple wall-time percentage.
- `latencies_ms`: raw successful samples. `median_trial_p99_ms` summarizes trial p99 values; it is not the p99 of a merged sample.

This is a small closed-loop experiment: each worker sends its next request after the previous one finishes. It is useful for comparing these configurations, but does not prove an open-loop traffic SLO. With 200 requests, the tail estimate is noisy. Repeat with a larger request count if making a performance claim:

```bash
uv run --frozen python -m scripts.highload.cpu --requests 1000 --trials 3
```

Do not invent an improvement factor if the result is noisy or higher limits do not help. Check cgroup data, errors and node contention first. These results cannot be relabeled as URL-redirect benchmark results.

## Release observations

`/api/v1/instance` reports an image build marker, Pod, node and a separate configuration revision. The v1/v2 images differ in their baked marker only. The release script checks routing at stable stages. It does not continuously sample every request during a transition, and does not prove zero downtime.

Blue-green preparation retains three existing stable v1 Pods as blue and starts three green v2 Pods. The Service selector changes only after green is Ready. Canary uses explicit 90/10 weights in Traefik, independently of the 3:1 replica ratio. Promotion reloads routing by a controller rollout in this single-Traefik teaching setup; a short interruption is possible. The script waits for the old controller Pod to finish and routing to respond before sampling the distribution. Database schemas must stay compatible across both fleets.

## HPA and Pending Pods

HPA needs metrics-server and nonzero CPU requests. A `<unknown>` target is a metrics problem, not evidence of autoscaling. Inspect `describe hpa`, Pod metrics, events, desired replicas and Ready replicas. Desired replicas alone do not prove additional capacity became available. Scale-down is delayed to reduce oscillation; the demonstration records scale-up and then resets the base profile.

The load generator executes inside an API Pod and therefore contributes to its CPU measurement. This is sufficient to exercise the resource-metrics control loop, but not an isolated service-capacity benchmark. In production use a separate load-generator workload and monitor actual traffic/SLOs.

The capacity scenario intentionally creates a scheduler problem through CPU requests while its containers sleep. No cloud node autoscaler is installed. Do not say that kind automatically added a node. Explain how a provider-backed autoscaler could add an eligible worker, subject to limits and Pod constraints.

## Shutdown and data

The shutdown scenario uses Pod port-forward on local port 18084 to observe the selected Pod even after it leaves normal Service routing. A 7-second fixture starts before deletion. preStop marks draining and waits 5 seconds; Uvicorn then receives SIGTERM and can wait up to 8 seconds for current HTTP work. After the first readiness 503, the client stops opening probe connections: a connection refused after listener shutdown can terminate kubectl's entire multiplexed forwarding tunnel and falsely interrupt the existing request. Readiness 503 plus a completed response verifies that specific sequence. It does not simulate a power failure.

The backup scenario never restores over the source database. Its measured duration covers this small logical restore check, not the recovery time for a large production database. `.local/backup.dump` stays local and is excluded from Git and the submission archive. Keeping a backup only on the same laptop is not a disaster recovery strategy.

## If something fails

```bash
./scripts/k8s/inspect.sh
./scripts/k8s/kubectl.sh -n sis4 logs deploy/shortener --tail=100
./scripts/k8s/kubectl.sh -n sis4 describe pods
./scripts/k8s/kubectl.sh -n sis4 get events --sort-by=.lastTimestamp
```

Read the failing report and fix the cause before re-running the same scenario. If Docker Engine is unavailable, no Kubernetes runtime result can be claimed. The setup reports that condition before creating resources. No automatic factory reset or deletion of other projects is performed.
