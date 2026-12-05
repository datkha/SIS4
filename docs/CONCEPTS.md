# SIS4 concept map

The current [README](../README.md) explains the implementation and links official documentation. The [Russian defense guide](DEFENSE_RU.md) gives examples and likely questions.

| Concept | Relationship to the application |
|---|---|
| Request vs limit | Requested capacity drives scheduling; CPU quota and memory limits constrain running containers differently. |
| QoS | The complete set of container resource declarations determines BestEffort, Burstable or Guaranteed in this lab. |
| CPU throttling vs p99 | Quota waits can increase tail latency; compare fixed work with cgroup counters and actual samples. |
| Startup / readiness / liveness | Startup gates checks; readiness controls routing eligibility; liveness can cause a restart. |
| Graceful shutdown | Stop advertising readiness, allow routing propagation, finish bounded in-flight work, then close resources. |
| HPA vs node autoscaler | One changes Pod replicas; the other changes infrastructure capacity through a provider. |
| Rolling / blue-green / canary | Gradual replacement / full fleet switch / partial traffic exposure. Each needs capacity and rollback planning. |
| StatefulSet vs database replication | Stable identity and storage association do not implement the database's replication protocol. |
| PVC vs backup | Working persistent storage does not replace a recoverable independent copy. |
| Capacity vs cost | Requests affect packing; billable nodes, minimum fleet size and release headroom affect cost. |

The local cluster shares one physical machine and contains a single PostgreSQL primary and one Traefik controller. It is a teaching environment, not evidence of machine-level high availability. Read [VERIFICATION.md](VERIFICATION.md) for observed checks and unverified scenarios.
