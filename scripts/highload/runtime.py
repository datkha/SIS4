"""Helpers restricted to the local SIS4 teaching cluster."""

import http.client
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
NS = "sis4"
KEY = os.getenv("API_KEY", "local-demo-key")
BASE = urlsplit(os.getenv("SIS4_URL", "http://127.0.0.1:8084"))
KUBE = ["kubectl", "--kubeconfig", str(ROOT / ".local/kubeconfig"), "--context", "kind-sis4"]


def kubectl(*args, as_json=False, stdin=None, timeout=300):
    binary = isinstance(stdin, bytes)
    long_call = any(item in args for item in ["rollout", "delete", "exec", "wait"])
    request_timeout = f"{max(240, timeout)}s" if long_call else "20s"
    result = subprocess.run(
        [*KUBE, f"--request-timeout={request_timeout}", *args],
        input=stdin,
        capture_output=True,
        text=not binary,
        check=True,
        timeout=timeout,
    ).stdout
    if binary:
        return result
    return json.loads(result) if as_json else result.strip()


def get(kind, name=None, selector=None):
    args = ["-n", NS, "get", kind]
    if name:
        args.append(name)
    if selector:
        args += ["-l", selector]
    return kubectl(*args, "-o", "json", as_json=True)


def ready_pods(selector="app=shortener,track=stable"):
    return [
        p
        for p in get("pods", selector=selector)["items"]
        if not p["metadata"].get("deletionTimestamp")
        and any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in p["status"].get("conditions", [])
        )
    ]


def wait_for(check, description, seconds=180):
    deadline = time.monotonic() + seconds
    last_error = None
    while time.monotonic() < deadline:
        try:
            value = check()
            if value:
                return value
        except (subprocess.CalledProcessError, OSError, AssertionError, KeyError) as exc:
            last_error = str(exc)
        time.sleep(1)
    raise AssertionError(f"Timed out waiting for {description}; last error: {last_error}")


def rollout(name="shortener", replicas=3):
    kubectl("-n", NS, "rollout", "status", f"deployment/{name}", "--timeout=240s")
    if replicas is not None:
        wait_for(
            lambda: get("deployment", name)["status"].get("readyReplicas", 0) == replicas,
            f"{replicas} ready replicas of {name}",
        )


def apply_profile(name="base"):
    path = ROOT if name == "base" else ROOT / "k8s/overlays" / name
    print(f"Applying {name}", flush=True)
    kubectl("apply", "-k", str(path))


def reset_base():
    kubectl("-n", NS, "delete", "hpa", "shortener", "--ignore-not-found")
    apply_profile("base")
    rollout()
    rollout("traefik", 1)
    kubectl(
        "-n",
        NS,
        "delete",
        "deployment",
        "shortener-blue",
        "shortener-green",
        "shortener-canary",
        "cpu-lab",
        "capacity-lab",
        "--ignore-not-found",
    )
    kubectl(
        "-n",
        NS,
        "delete",
        "service",
        "shortener-stable",
        "shortener-canary",
        "cpu-lab",
        "--ignore-not-found",
    )


def request(path, method="GET", body=None, port=None, timeout=12, key=None, idempotency_key=None):
    conn = http.client.HTTPConnection(BASE.hostname, port or BASE.port or 80, timeout=timeout)
    headers = {"Authorization": f"Bearer {key or KEY}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = conn.getresponse()
        data = response.read()
        try:
            payload = json.loads(data) if data else None
        except json.JSONDecodeError:
            # Ingress errors can be plain text; preserve their status and body.
            payload = {"raw": data.decode(errors="replace")[:512]}
        return response.status, payload
    finally:
        conn.close()


def build_distribution(count=100):
    counts = {}
    for _ in range(count):
        status, data = request("/api/v1/instance")
        assert status == 200, (status, data)
        build = data["build"]
        counts[build] = counts.get(build, 0) + 1
    return counts


def run_load(url, requests=200, concurrency=8, duration=0, include_samples=False, client_pod=None):
    client_pod = client_pod or ready_pods()[0]["metadata"]["name"]
    args = [
        "-n",
        NS,
        "exec",
        "-i",
        client_pod,
        "--",
        "python",
        "-",
        "--url",
        url,
        "--requests",
        str(requests),
        "--concurrency",
        str(concurrency),
        "--duration",
        str(duration),
    ]
    if include_samples:
        args.append("--include-samples")
    source = (ROOT / "scripts/highload/load.py").read_text()
    return json.loads(kubectl(*args, stdin=source, timeout=max(120, duration + 60)))


def save_report(name, report):
    report["finished_at"] = datetime.now(UTC).isoformat()
    target = ROOT / "docs/evidence" / f"{name}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(f"Evidence: {target}", flush=True)


def record(report, name, observed):
    report.setdefault("checks", []).append({"check": name, "observed": observed, "result": "pass"})
    print(f"PASS {name}: {json.dumps(observed, ensure_ascii=False)}", flush=True)
