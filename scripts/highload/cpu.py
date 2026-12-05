"""Compare two CPU limits with fixed synthetic work and real cgroup counters."""

import argparse
import json
import statistics

from scripts.highload.runtime import (
    NS,
    apply_profile,
    get,
    kubectl,
    ready_pods,
    record,
    reset_base,
    rollout,
    run_load,
    save_report,
)

CGROUP_PROGRAM = """
import json
from pathlib import Path
for path, unit in [('/sys/fs/cgroup/cpu.stat', 1),
                   ('/sys/fs/cgroup/cpu/cpu.stat', 0.001),
                   ('/sys/fs/cgroup/cpu,cpuacct/cpu.stat', 0.001)]:
    if Path(path).exists():
        data = dict(line.split() for line in Path(path).read_text().splitlines())
        values = {k: int(v) for k, v in data.items()}
        if 'throttled_time' in values:
            values['throttled_usec'] = values['throttled_time'] / 1000
        print(json.dumps({'path': path, 'values': values}))
        break
else:
    raise RuntimeError('No CPU cgroup stats exposed; cannot claim measured throttling')
"""


def stats(pod):
    return json.loads(kubectl("-n", NS, "exec", pod, "--", "python", "-c", CGROUP_PROGRAM))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    if args.requests < 1 or not 1 <= args.trials <= 10:
        parser.error("Use positive requests and 1..10 trials")
    report = {
        "result": "running",
        "experiment": "fixed PBKDF2 fixture, not URL-redirect throughput",
        "profiles": [],
    }
    try:
        reset_base()
        first_node = None
        for profile in ["cpu-low", "cpu-high"]:
            apply_profile(profile)
            if first_node:
                kubectl(
                    "-n",
                    NS,
                    "patch",
                    "deployment",
                    "cpu-lab",
                    "--type=merge",
                    "-p",
                    json.dumps(
                        {
                            "spec": {
                                "template": {
                                    "spec": {"nodeSelector": {"kubernetes.io/hostname": first_node}}
                                }
                            }
                        }
                    ),
                )
            rollout("cpu-lab", 1)
            pod = ready_pods("app=cpu-lab")[0]
            pod_name = pod["metadata"]["name"]
            first_node = pod["spec"]["nodeName"]
            candidates = ready_pods()
            client = next(
                (p for p in candidates if p["spec"]["nodeName"] != first_node), candidates[0]
            )
            # Isolate CPU latency from Service endpoint withdrawal under pressure.
            # Readiness failures remain important and are recorded separately below.
            url = f"http://{pod['status']['podIP']}:8000/api/v1/lab/work"
            result = {
                "profile": profile,
                "pod_uid": pod["metadata"]["uid"],
                "node": first_node,
                "qos": pod["status"].get("qosClass"),
                "resources": pod["spec"]["containers"][0]["resources"],
                "target_url": url,
                "target_scope": "direct Pod IP; bypasses Service readiness for CPU isolation",
                "trials": [],
            }
            report["profiles"].append(result)
            run_load(url, requests=20, client_pod=client["metadata"]["name"])
            trials = result["trials"]
            for _ in range(args.trials):
                before = stats(pod_name)
                measured = run_load(
                    url,
                    requests=args.requests,
                    include_samples=True,
                    client_pod=client["metadata"]["name"],
                )
                after = stats(pod_name)
                current = get("pod", pod_name)
                assert current["metadata"]["uid"] == pod["metadata"]["uid"]
                assert (
                    current["status"]["containerStatuses"][0]["restartCount"]
                    == (pod["status"]["containerStatuses"][0]["restartCount"])
                ), "Container restarted during the CPU experiment"
                delta = {
                    name: after["values"].get(name, 0) - before["values"].get(name, 0)
                    for name in ["nr_periods", "nr_throttled", "throttled_usec"]
                }
                assert all(value >= 0 for value in delta.values()), (
                    "CPU counters reset during trial"
                )
                measured["cgroup_delta"] = delta
                measured["throttled_period_fraction"] = (
                    delta["nr_throttled"] / delta["nr_periods"] if delta["nr_periods"] else None
                )
                trials.append(measured)
                assert measured["successes"] and not measured["errors"], measured["errors"]
            resources = pod["spec"]["containers"][0]["resources"]
            result["median_trial_p99_ms"] = statistics.median(t["p99_ms"] for t in trials)
            events = kubectl(
                "-n",
                NS,
                "get",
                "events",
                "--field-selector",
                f"involvedObject.name={pod_name}",
                "-o",
                "json",
                as_json=True,
            )
            result["warning_events"] = [
                {"reason": event["reason"], "message": event["message"]}
                for event in events["items"]
                if event.get("type") == "Warning"
            ]
            record(
                report,
                profile,
                {"p99_ms": result["median_trial_p99_ms"], "cpu_limit": resources["limits"]["cpu"]},
            )
        report["result"] = "pass"
    except Exception as exc:
        report.update(result="fail", error=str(exc))
        raise
    finally:
        save_report("cpu-throttling", report)
        reset_base()


if __name__ == "__main__":
    main()
