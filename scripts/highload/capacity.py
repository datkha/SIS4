"""Request-based teaching model; input prices are assumptions, not vendor quotes."""

import argparse
import json
import math
import subprocess
from decimal import Decimal

import yaml

from scripts.highload.runtime import ROOT


def cpu_millis(quantity):
    text = str(quantity)
    return Decimal(text[:-1]) if text.endswith("m") else Decimal(text) * 1000


def memory_mib(quantity):
    text = str(quantity)
    for suffix, factor in [("Gi", 1024), ("Mi", 1), ("Ki", Decimal(1) / 1024)]:
        if text.endswith(suffix):
            return Decimal(text[: -len(suffix)]) * factor
    return Decimal(text) / (1024 * 1024)


def qos(containers):
    resources = [c.get("resources") or {} for c in containers]
    if not any(r.get("requests") or r.get("limits") for r in resources):
        return "BestEffort"
    if all(
        all(
            r.get("requests", {}).get(key) is not None
            and r.get("limits", {}).get(key) is not None
            and converter(r["requests"][key]) == converter(r["limits"][key])
            and converter(r["requests"][key]) > 0
            for key, converter in [("cpu", cpu_millis), ("memory", memory_mib)]
        )
        for r in resources
    ):
        return "Guaranteed"
    return "Burstable"


def node_lower_bound(rows, node_cpu_m, node_memory_mib):
    if any(
        r["pod_cpu_m"] > node_cpu_m or r["pod_memory_mib"] > node_memory_mib
        for r in rows
        if r["replicas"]
    ):
        return None
    cpu = sum(r["pod_cpu_m"] * r["replicas"] for r in rows)
    memory = sum(r["pod_memory_mib"] * r["replicas"] for r in rows)
    return max(math.ceil(cpu / node_cpu_m), math.ceil(memory / node_memory_mib), 1)


def render(path):
    return list(
        yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", str(path)], text=True))
    )


def workload_rows(objects, hpa_max=False):
    autoscalers = {
        o["spec"]["scaleTargetRef"]["name"]: o["spec"]
        for o in objects
        if o["kind"] == "HorizontalPodAutoscaler"
    }
    rows = []
    for obj in objects:
        if obj["kind"] not in {"Deployment", "StatefulSet"}:
            continue
        name = obj["metadata"]["name"]
        containers = obj["spec"]["template"]["spec"]["containers"]
        count = obj["spec"].get("replicas", 1)
        if name in autoscalers:
            count = autoscalers[name]["maxReplicas" if hpa_max else "minReplicas"]
        rows.append(
            {
                "name": name,
                "replicas": count,
                "qos": qos(containers),
                "pod_cpu_m": float(
                    sum(
                        cpu_millis((c.get("resources") or {}).get("requests", {}).get("cpu", "0"))
                        for c in containers
                    )
                ),
                "pod_memory_mib": float(
                    sum(
                        memory_mib(
                            (c.get("resources") or {}).get("requests", {}).get("memory", "0")
                        )
                        for c in containers
                    )
                ),
            }
        )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--node-cpu", type=float, default=2, help="Assumed allocatable worker CPU cores"
    )
    parser.add_argument("--node-memory-mib", type=float, default=2048)
    parser.add_argument("--minimum-workers", type=int, default=2)
    parser.add_argument(
        "--node-price-per-hour", type=float, default=0, help="User-supplied illustrative price"
    )
    parser.add_argument("--hours", type=float, default=730)
    args = parser.parse_args()
    if (
        min(args.node_cpu, args.node_memory_mib, args.minimum_workers, args.hours) <= 0
        or args.node_price_per_hour < 0
    ):
        parser.error("Use positive capacity/hours and nonnegative price")
    scenarios = {}
    for name, profile, maximum in [
        ("base", "base", False),
        ("rolling_active_surge", "base", False),
        ("rolling_with_terminating", "base", False),
        ("blue_green", "blue-green", False),
        ("canary", "canary-10", False),
        ("hpa_min", "hpa", False),
        ("hpa_max", "hpa", True),
    ]:
        folder = ROOT if profile == "base" else ROOT / "k8s/overlays" / profile
        rows = workload_rows(render(folder), maximum)
        if name == "rolling_active_surge":
            next(r for r in rows if r["name"] == "shortener")["replicas"] += 1
        if name == "rolling_with_terminating":
            next(r for r in rows if r["name"] == "shortener")["replicas"] *= 2
        if profile == "hpa":
            rows += workload_rows(render(ROOT / "k8s/platform/metrics-server"))
        lower_bound = node_lower_bound(rows, args.node_cpu * 1000, args.node_memory_mib)
        workers = max(lower_bound, args.minimum_workers) if lower_bound is not None else None
        scenarios[name] = {
            "workloads": rows,
            "requested_cpu_m": sum(r["pod_cpu_m"] * r["replicas"] for r in rows),
            "requested_memory_mib": sum(r["pod_memory_mib"] * r["replicas"] for r in rows),
            "node_count_lower_bound": lower_bound,
            "modeled_workers": workers,
            "modeled_worker_cost": workers * args.node_price_per_hour * args.hours
            if workers
            else None,
        }
    result = {
        "assumptions": vars(args),
        "scenarios": scenarios,
        "scope": (
            "Aggregate request lower bound, not exact bin packing or production capacity; "
            "excludes control plane, storage, network and provider fees"
        ),
    }
    output = ROOT / "docs/evidence/capacity-model.json"
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
