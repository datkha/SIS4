"""Reserve more CPU than two workers can place; no node autoscaler is installed."""

import json
import math

from scripts.highload.runtime import NS, get, kubectl, record, reset_base, save_report, wait_for


def cpu_millis(quantity):
    return int(quantity[:-1]) if quantity.endswith("m") else int(float(quantity) * 1000)


def main():
    report = {"result": "running", "node_autoscaler_installed": False}
    try:
        reset_base()
        nodes = kubectl("get", "nodes", "-l", "sis4-role=worker", "-o", "json", as_json=True)[
            "items"
        ]
        assert len(nodes) == 2, "This bounded placement experiment expects the two kind workers"
        request_cpu = math.ceil(
            min(cpu_millis(n["status"]["allocatable"]["cpu"]) for n in nodes) * 0.70
        )
        workload = {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": "capacity-lab", "namespace": NS},
            "spec": {
                "replicas": 3,
                "selector": {"matchLabels": {"app": "capacity-lab"}},
                "template": {
                    "metadata": {"labels": {"app": "capacity-lab"}},
                    "spec": {
                        "automountServiceAccountToken": False,
                        "nodeSelector": {"sis4-role": "worker"},
                        "containers": [
                            {
                                "name": "idle",
                                "image": "sis4-shortener:1.0.0",
                                "imagePullPolicy": "IfNotPresent",
                                "command": ["python", "-c", "import time; time.sleep(600)"],
                                "resources": {
                                    "requests": {"cpu": f"{request_cpu}m", "memory": "32Mi"},
                                    "limits": {"cpu": f"{request_cpu}m", "memory": "32Mi"},
                                },
                            }
                        ],
                    },
                },
            },
        }
        kubectl("apply", "-f", "-", stdin=json.dumps(workload))

        def pending():
            pods = get("pods", selector="app=capacity-lab")["items"]
            return [
                p
                for p in pods
                if any(
                    c["type"] == "PodScheduled"
                    and c["status"] == "False"
                    and c.get("reason") == "Unschedulable"
                    for c in p["status"].get("conditions", [])
                )
            ]

        observed = wait_for(pending, "an unschedulable Pod", seconds=90)
        record(
            report,
            "pending_due_to_placement_capacity",
            {
                "cpu_request_per_pod_m": request_cpu,
                "replicas": 3,
                "workers": len(nodes),
                "conditions": [p["status"]["conditions"] for p in observed],
            },
        )
        report["explanation"] = (
            "A suitably configured node autoscaler could add an eligible worker; "
            "this kind lab does not provision one"
        )
        report["result"] = "pass"
    except Exception as exc:
        report.update(result="fail", error=str(exc))
        raise
    finally:
        save_report("pending-capacity", report)
        kubectl("-n", NS, "delete", "deployment", "capacity-lab", "--ignore-not-found")


if __name__ == "__main__":
    main()
