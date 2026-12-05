# Kubernetes orchestration concepts

This lab uses an existing Python URL shortener to show how Kubernetes turns a declared application specification into running containers. The key distinction is between application data in PostgreSQL and orchestration state managed by Kubernetes.

## Why orchestration is required at scale

An image packages an application. A runtime starts its containers. With many replicas and machines, an operator must also choose placement, replace failures, coordinate updates and keep network destinations discoverable. Kubernetes automates these recurring tasks using API objects and controllers. A cluster still requires enough resources and appropriately designed storage. [Kubernetes overview](https://kubernetes.io/docs/concepts/overview/).

## Cluster components

| Component | Responsibility in this lab |
|---|---|
| Control plane | Components coordinating cluster-wide state and decisions |
| API server | Receives authenticated requests, validates API objects and exposes cluster state |
| etcd | Stores Kubernetes objects and control-plane state; it does not replace PostgreSQL |
| Controller manager | Runs controllers, including Deployment and ReplicaSet reconciliation |
| Scheduler | Assigns newly created, unbound Pods to nodes that satisfy constraints and requests |
| kubelet | Node agent coordinating assigned Pods with the container runtime and reporting status |
| containerd | Runtime used inside kind nodes to execute containers |
| CoreDNS | Resolves Kubernetes Service names for in-cluster clients |
| kube-proxy | Maintains Service forwarding rules in the default kind setup |

Components coordinate through the API. The scheduler chooses a node; it does not itself start the Python process. [Component definitions](https://kubernetes.io/docs/concepts/overview/components/).

## Pods Deployments and ReplicaSets

A Pod is a scheduling unit containing one or more closely related containers sharing networking and available volumes. The API Pods each contain one application container, which runs both HTTP and gRPC. PostgreSQL and Redis are separate workloads because they have independent lifecycle and storage needs. [Pods](https://kubernetes.io/docs/concepts/workloads/pods/).

The ownership chain is **Deployment → ReplicaSet → Pods**. The Deployment manages rollout and replica specifications. Its ReplicaSet maintains matching Pods. A changed Pod template produces another ReplicaSet; a deleted Pod is replaced by a new object with a different UID. A plain, unmanaged Pod has no ReplicaSet maintaining a replacement count. [Deployments](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/), [ReplicaSets](https://kubernetes.io/docs/concepts/workloads/controllers/replicaset/).

## Service Ingress and discovery

A Service selects backends by labels and provides a stable internal name and, for a normal ClusterIP Service, virtual IP. EndpointSlices track backend addresses and readiness. Services do not create application replicas. Existing connections and client behavior affect traffic distribution; equal per-request distribution is not guaranteed by every Service implementation. [Services](https://kubernetes.io/docs/concepts/services-networking/service/).

Ingress describes HTTP routing to Services. A controller implements those rules. The lab installs Traefik and an IngressClass, then routes `/` from local port 8080. Merely creating an Ingress object without its controller would not provide this route. Ingress is included because the assignment names it; its API is frozen, while Gateway API supports newer networking designs. [Ingress](https://kubernetes.io/docs/concepts/services-networking/ingress/).

Inside the `sis3` namespace, the application can resolve `postgres` and `redis`. Their full names are `postgres.sis3.svc.cluster.local` and `redis.sis3.svc.cluster.local`. CoreDNS enables discovery so configuration need not hard-code changing Pod IPs. DNS resolves addresses; it is not the HTTP router or a business-logic component. [Service DNS](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/).

## Declarative model and reconciliation

`spec` describes desired state, such as `replicas: 3`; `status` reports observations. Submitting YAML updates API objects. Controllers repeatedly compare desired and observed state and take steps to reduce the difference. Reconciliation is asynchronous rather than an instantaneous command that makes every component ready at once. [Controllers](https://kubernetes.io/docs/concepts/architecture/controller/).

For Pod deletion: the API records deletion → the ReplicaSet controller creates a replacement → the scheduler binds an available node → its kubelet starts containers through the runtime → readiness enables normal routing. This sequence demonstrates several cooperating loops. Stopping `kubectl` does not stop those controllers. Editing a YAML file without applying it does not change the API.

## Limits of this demonstration

The kind nodes share one physical computer. Three API Pods are application replicas, not three independent database copies. One control plane, one primary database and local storage do not form a production HA deployment. The persistence check only tests database Pod replacement on the existing PVC. The rollout changes configuration, not application binary version. Readiness deliberately depends on PostgreSQL, so a database outage can remove every API backend from normal routing.
