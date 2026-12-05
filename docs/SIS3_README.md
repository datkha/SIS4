# SIS 3 Kubernetes and container orchestration I

**Syrym Datkha, group P1.** This lab moves my SIS 2 Python URL shortener from a single application container to a Kubernetes Deployment with three API replicas. It demonstrates desired state, Pod replacement, declarative scaling, a configuration rollout, Service discovery and HTTP Ingress.

The course topics are covered in [the concept guide](docs/CONCEPTS.md). [The Russian defense guide](docs/DEFENSE_RU.md) explains what to say and show. Check [the verification record](docs/VERIFICATION.md) before claiming that a scenario was actually run.

## Run the lab

Requirements: macOS or Linux, a working Docker Engine, Python 3 and `kubectl`. The setup script downloads a SHA-256-verified kind v0.31.0 binary into `.local/bin` when needed. It creates an isolated cluster named `sis3` and keeps its kubeconfig inside this project; commands do not switch the global Kubernetes context.

```bash
./scripts/k8s/up.sh
./scripts/k8s/demo.sh
```

Open **http://127.0.0.1:8080/docs**. The local Ingress listens on port 8080, so it can coexist with the old SIS 2 application on port 8000. No hosts-file change is needed. The first setup needs network access to obtain container images and can take several minutes.

The quick demo checks Ingress, repeated creation, a real 302, requests reaching multiple API Pods, internal DNS/gRPC and replacement of a deleted API Pod. It creates a test link and deletes one API Pod in this lab.

```bash
# Also exercise declarative 3 -> 5 scaling, a v2 configuration rollout,
# restoration to the base configuration and PostgreSQL Pod replacement.
./scripts/k8s/demo.sh --full
```

The full demo briefly interrupts PostgreSQL while testing persistence. It should run in the local teaching cluster, not against a production workload. Observations are written to `docs/evidence/kubernetes.json`, including failures if a check does not pass.

## What runs in the cluster

| Resource | Purpose |
|---|---|
| kind control-plane node and two workers | Local Kubernetes cluster; nodes are Docker containers on one computer |
| `Deployment/shortener`, 3 replicas | Python HTTP and gRPC application; Deployment manages ReplicaSets, which maintain Pods |
| `Service/shortener` | Stable internal address, HTTP port 80 and gRPC port 50051 |
| `Ingress/shortener` and Traefik | HTTP path `/` routes to the application; an Ingress object needs a running controller |
| `StatefulSet/postgres`, 1 replica | Primary application database with `data-postgres-0` PVC |
| `Deployment/redis`, 1 replica | Disposable cache; PostgreSQL holds the persistent link mappings |
| ConfigMaps and Secret | Configuration, initialization SQL and public local demonstration credentials |

Requests and limits are laboratory starting values, not measured production capacity. The Kubernetes scheduler uses requests when placing Pods. [Kubernetes resource management](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/) explains the distinction.

## Why orchestration is useful

At scale, manually tracking container placement, replacement, addresses and updates becomes difficult. The lab declares the number and shape of API Pods once. Controllers then restore that state after a Pod is removed, while networking objects give clients stable ways to find the application. This reduces repeated manual operations; it does not guarantee that the database is highly available or that the original SIS 1 performance targets are met. See [Kubernetes overview](https://kubernetes.io/docs/concepts/overview/) and [controllers](https://kubernetes.io/docs/concepts/architecture/controller/).

## Cluster control flow

```mermaid
flowchart TB
    YAML[Versioned YAML manifests] --> Apply[kubectl apply]
    subgraph CP[Control plane]
        API[kube apiserver]
        ETCD[(etcd cluster state)]
        CM[Controller manager]
        SCHED[Scheduler]
        API <--> ETCD
        CM <-->|observe and update API objects| API
        SCHED <-->|observe unassigned Pods and bind nodes| API
    end
    Apply --> API
    subgraph WORKER[Each worker node]
        KL[kubelet]
        RT[containerd runtime]
        POD[Application Pods]
        KL --> RT --> POD
    end
    API <-->|Pod specifications and status| KL
```

The API server is the entry point; etcd stores Kubernetes state, not the URL shortener's SQL rows. The scheduler assigns unbound Pods to suitable nodes. Each node's kubelet coordinates the runtime to run assigned containers and reports status through the API. [Kubernetes components](https://kubernetes.io/docs/concepts/overview/components/).

## Application networking

```mermaid
flowchart LR
    Browser[Browser localhost 8080] --> Port[Local kind port mapping]
    Port --> Edge[Traefik NodePort 30080]
    Rules[Ingress path rules] -. configures .-> Edge
    Service[shortener Service and ready EndpointSlices] -. discovers backends .-> Edge
    Edge --> A[API Pod A]
    Edge --> B[API Pod B]
    Edge --> C[API Pod C]
    A & B & C --> PG[postgres Service]
    A & B & C --> Cache[redis Service]
    PG --> DB[(PostgreSQL Pod and PVC)]
    Cache --> Redis[(Redis Pod)]
```

Traefik's default Kubernetes Ingress mode discovers the Service's ready endpoints and can route directly to Pod IPs; the diagram does not claim that every ingress request crosses the Service ClusterIP. In-cluster clients use `shortener.sis3.svc.cluster.local`, `postgres.sis3.svc.cluster.local` and `redis.sis3.svc.cluster.local`. CoreDNS resolves these Service names. [Service](https://kubernetes.io/docs/concepts/services-networking/service/), [DNS discovery](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/), [Traefik provider](https://doc.traefik.io/traefik/reference/install-configuration/providers/kubernetes/kubernetes-ingress/).

The Ingress exposes HTTP. gRPC remains an internal Service port for this exercise; it is checked from an application Pod. An HTTP Ingress is not automatically a generic TCP or gRPC gateway.

## Declarative state and reconciliation

The base manifest contains `spec.replicas: 3`. A Deployment manages a ReplicaSet; the ReplicaSet controller maintains the Pod count. Removing a Pod changes observed state, so a controller creates a replacement with a new UID. The scheduler places it, the kubelet starts it and readiness determines when it is a usable backend. The deleted Pod itself is not resurrected. [Deployments](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/), [ReplicaSets](https://kubernetes.io/docs/concepts/workloads/controllers/replicaset/).

```bash
./scripts/k8s/kubectl.sh -n sis3 get deploy,rs,pods -o wide
./scripts/k8s/kubectl.sh apply -k k8s/overlays/scale-5
./scripts/k8s/kubectl.sh -n sis3 rollout status deployment/shortener
./scripts/k8s/kubectl.sh apply -k .
```

The scale overlay changes desired replicas to five. Applying the base restores three. The rollout overlay changes the Pod template annotation `sis3/revision` to `v2`, causing a configuration rollout and another ReplicaSet; it does not pretend to deploy a new application binary. Kubernetes continues reconciling API objects after `kubectl` exits. A manually edited local YAML file has no effect until submitted to the API.

## Probes and state

- Startup probe allows initialization before liveness checks take effect.
- Readiness uses `/health/ready`, which checks PostgreSQL. A database outage therefore removes API Pods from normal Service/Ingress routing, including their cached-read paths. Redis is optional for readiness.
- Liveness uses `/health/live`, which does not test PostgreSQL, to avoid restarting every API process for a shared database outage.
- PostgreSQL's PVC survives ordinary Pod replacement. kind's local volume is tied to its node and cluster; this is not replicated storage, a backup or a node-failure guarantee.
- API processes keep independent approximate counter buffers. Shared PostgreSQL keys preserve creation idempotency across replicas. More API replicas do not make counters lossless.

[Probe behavior](https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/) and [persistent volumes](https://kubernetes.io/docs/concepts/storage/persistent-volumes/) describe these mechanisms.

## Files to show during defense

| File | What to explain |
|---|---|
| `k8s/base/api.yaml` | Replicas, selector, Pod template, rolling update, probes, requests and limits |
| `k8s/ingress/ingress.yaml` | Declarative HTTP routing rule referencing a Service |
| `k8s/ingress/traefik.yaml` | The controller that implements that rule, with scoped read permissions |
| `k8s/base/postgres.yaml` | Why the database uses a StatefulSet and PVC |
| `k8s/base/kustomization.yaml` | Generated configuration and demonstration credentials |
| `scripts/k8s/demo.py` | Checks actual observations and records evidence |
| `src/shortener/http_api.py` | Authenticated diagnostic endpoint reporting Pod, node and revision |

`k8s/base/schema.sql` mirrors `sql/001_schema.sql` so Kustomize can load the initialization file within its base directory. Keep both copies identical. Initialization scripts run on an empty PostgreSQL data directory; changing the SQL ConfigMap is not a database migration.

## Inspection and cleanup

```bash
./scripts/k8s/inspect.sh
./scripts/k8s/kubectl.sh -n sis3 logs deploy/shortener --tail=30
./scripts/k8s/kubectl.sh -n sis3 describe ingress shortener
```

To intentionally delete only this lab and its local database volume:

```bash
./scripts/k8s/down.sh --delete-lab-data
```

## Scope

This is a local orchestration exercise with one control plane, one PostgreSQL primary and one Ingress controller. It demonstrates multiple application replicas and recovery from individual Pod deletion; it does not provide regional or control-plane HA, database failover, TLS, HPA, production secrets management or a 5000 RPS capacity result. An Ingress is retained because it is explicitly part of the assignment; its API is frozen and newer Kubernetes networking designs may use Gateway API. [Ingress documentation](https://kubernetes.io/docs/concepts/services-networking/ingress/).

The inherited SIS 2 implementation and historical measurements remain under `docs/SIS2_README.md`, `docs/SIS2_VERIFICATION.md` and `docs/MEASUREMENTS.md`; those old results are not Kubernetes test results.
