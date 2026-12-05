"""Run one SIS4 experiment or the full lab. Requires an initialized kind-sis4 cluster."""

import argparse
import subprocess
import sys

from scripts.highload.runtime import ROOT

SCENARIOS = {
    "qos": "qos.py",
    "shutdown": "shutdown.py",
    "releases": "releases.py",
    "cpu": "cpu.py",
    "hpa": "hpa.py",
    "capacity": "pending.py",
    "backup": "backup.py",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=[*SCENARIOS, "all"], default="qos")
    args = parser.parse_args()
    if not (ROOT / ".local/kubeconfig").is_file():
        parser.error("Run ./scripts/k8s/up.sh first; the local kubeconfig does not exist")
    selected = SCENARIOS if args.scenario == "all" else {args.scenario: SCENARIOS[args.scenario]}
    for name, module in selected.items():
        print(f"Starting SIS4 scenario: {name}", flush=True)
        subprocess.run(
            [sys.executable, "-m", f"scripts.highload.{module.removesuffix('.py')}"],
            cwd=ROOT,
            check=True,
        )


if __name__ == "__main__":
    main()
