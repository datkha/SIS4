"""Observe a request completing across preStop/SIGTERM in a live API Pod."""

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from scripts.highload.runtime import (
    KUBE,
    NS,
    kubectl,
    ready_pods,
    record,
    request,
    reset_base,
    rollout,
    save_report,
    wait_for,
)


def main():
    report = {"result": "running"}
    forward = None
    try:
        reset_base()
        pod = ready_pods()[0]
        name = pod["metadata"]["name"]
        forward = subprocess.Popen(
            [*KUBE, "-n", NS, "port-forward", "pod/" + name, "18084:8000"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def accessible():
            try:
                return request("/health/live", port=18084)[0] == 200
            except OSError:
                return False

        wait_for(accessible, "port-forward", seconds=20)
        token = str(uuid4())
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(request, f"/api/v1/lab/slow?seconds=7&token={token}", port=18084)
            wait_for(
                lambda: (
                    f"lab_slow_started token={token}"
                    in kubectl("-n", NS, "logs", name, "--tail=100")
                ),
                "request start log",
                seconds=10,
            )
            before = time.monotonic()
            kubectl("-n", NS, "delete", "pod", name, "--wait=false")
            observed_unready = False
            # The 7s fixture spans the 5s preStop delay and the following SIGTERM.
            while not running.done():
                if not observed_unready:
                    try:
                        status, _ = request("/health/ready", port=18084, timeout=1)
                        observed_unready = status == 503
                    except OSError:
                        pass
                # Once 503 is observed, preserve only the existing slow connection.
                # A new connection after SIGTERM can make kubectl port-forward exit
                # on connection-refused and tear down all its multiplexed streams.
                time.sleep(0.2)
            status, data = running.result()
            assert status == 200 and data["token"] == token, (status, data)
            assert observed_unready, "Did not observe readiness withdrawing before termination"
            record(
                report,
                "inflight_http_completed",
                {
                    "status": status,
                    "seconds_since_deletion": time.monotonic() - before,
                    "readiness_503_seen": observed_unready,
                    "pod": name,
                },
            )
        rollout()
        assert all(p["metadata"]["uid"] != pod["metadata"]["uid"] for p in ready_pods())
        record(report, "replacement_ready", {"ready_pods": len(ready_pods())})
        report["result"] = "pass"
    except Exception as exc:
        report.update(result="fail", error=str(exc))
        raise
    finally:
        if forward:
            forward.terminate()
            try:
                forward.wait(timeout=5)
            except subprocess.TimeoutExpired:
                forward.kill()
                forward.wait()
        save_report("graceful-shutdown", report)


if __name__ == "__main__":
    main()
