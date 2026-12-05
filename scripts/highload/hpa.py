"""Check real CPU metrics and HPA growth while synthetic load is running."""

import argparse
import json
import subprocess
import time

from scripts.highload.runtime import (
    KUBE,
    NS,
    ROOT,
    apply_profile,
    get,
    kubectl,
    ready_pods,
    record,
    reset_base,
    save_report,
    wait_for,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=int, default=120)
    args = parser.parse_args()
    if not 60 <= args.duration <= 300:
        parser.error("Use a 60..300 second HPA observation window")
    report = {"result": "running", "history": []}
    process = None
    try:
        reset_base()
        kubectl("apply", "-k", str(ROOT / "k8s/platform/metrics-server"))
        kubectl(
            "-n", "kube-system", "rollout", "status", "deployment/metrics-server", "--timeout=180s"
        )
        wait_for(
            lambda: json.loads(kubectl("get", "--raw", "/apis/metrics.k8s.io/v1beta1/nodes"))[
                "items"
            ],
            "node CPU metrics",
            seconds=90,
        )
        apply_profile("hpa")
        initial = get("deployment", "shortener")["spec"].get("replicas", 1)
        # Initial target is the configured minimum, not the API default replicas=1.
        wait_for(
            lambda: get("deployment", "shortener")["status"].get("readyReplicas", 0) >= 3,
            "HPA minimum replicas",
            seconds=90,
        )
        initial = 3
        client = ready_pods()[0]["metadata"]["name"]
        source = (ROOT / "scripts/highload/load.py").read_text()
        process = subprocess.Popen(
            [
                *KUBE,
                "-n",
                NS,
                "exec",
                "-i",
                client,
                "--",
                "python",
                "-",
                "--url",
                "http://shortener.sis4.svc.cluster.local/api/v1/lab/work",
                "--concurrency",
                "24",
                "--duration",
                str(args.duration),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        process.stdin.write(source)
        process.stdin.close()
        process.stdin = None
        deadline = time.monotonic() + args.duration + 30
        while process.poll() is None and time.monotonic() < deadline:
            hpa = get("hpa", "shortener")
            deployment = get("deployment", "shortener")
            report["history"].append(
                {
                    "elapsed_s": args.duration + 30 - (deadline - time.monotonic()),
                    "desired": hpa.get("status", {}).get("desiredReplicas"),
                    "ready": deployment.get("status", {}).get("readyReplicas", 0),
                    "metrics": hpa.get("status", {}).get("currentMetrics", []),
                    "conditions": hpa.get("status", {}).get("conditions", []),
                }
            )
            time.sleep(5)
        stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == 0, stderr
        report["load"] = json.loads(stdout)
        assert any(row["metrics"] for row in report["history"]), "No real HPA metrics observed"
        maximum_ready = max(row["ready"] for row in report["history"])
        assert maximum_ready > initial, (
            "HPA did not produce additional Ready replicas in this window"
        )
        record(
            report,
            "hpa_scaled_on_real_metrics",
            {
                "initial": initial,
                "maximum_ready": maximum_ready,
                "max_replicas": 6,
                "load_errors": report["load"]["errors"],
            },
        )
        report["result"] = "pass"
    except Exception as exc:
        report.update(result="fail", error=str(exc))
        raise
    finally:
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        save_report("hpa", report)
        reset_base()


if __name__ == "__main__":
    main()
