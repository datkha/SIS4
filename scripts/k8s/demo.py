"""Verify SIS 4 behavior and record only observations from this actual run."""

import argparse
import http.client
import json
import os
import re
import subprocess
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
KUBE = [
    "kubectl",
    "--kubeconfig",
    str(ROOT / ".local/kubeconfig"),
    "--context",
    "kind-sis4",
]
KEY = os.getenv("API_KEY", "local-demo-key")
BASE = urlsplit(os.getenv("SIS4_URL", "http://127.0.0.1:8084"))
OBSERVATIONS = []


def kubectl(*args, as_json=False):
    request_timeout = "300s" if "rollout" in args or "delete" in args else "20s"
    result = subprocess.run(
        [*KUBE, f"--request-timeout={request_timeout}", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=330,
    ).stdout.strip()
    return json.loads(result) if as_json else result


def request(method, path, body=None, idempotency_key=None):
    headers = {"Authorization": f"Bearer {KEY}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    connection = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=5)
    try:
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        raw = response.read()
        return response.status, dict(response.getheaders()), json.loads(raw) if raw else None
    finally:
        connection.close()


def record(name, details):
    OBSERVATIONS.append({"check": name, "result": "pass", "observed": details})
    print(f"PASS {name}: {json.dumps(details, ensure_ascii=False)}", flush=True)


def pods(app="shortener"):
    return kubectl("-n", "sis4", "get", "pods", "-l", f"app={app}", "-o", "json", as_json=True)[
        "items"
    ]


def ready_pods(count, excluded_uids=(), app="shortener"):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        current = [p for p in pods(app) if not p["metadata"].get("deletionTimestamp")]
        healthy = [
            p
            for p in current
            if p["metadata"]["uid"] not in excluded_uids
            and any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in p["status"].get("conditions", [])
            )
        ]
        if len(current) == count and len(healthy) == count:
            return healthy
        time.sleep(1)
    raise AssertionError(f"Expected {count} Ready {app} Pods within 180 seconds")


def instances():
    found = Counter()
    revisions = set()
    for _ in range(15):
        status, _, data = request("GET", "/api/v1/instance")
        assert status == 200, (status, data)
        found[data["pod"]] += 1
        revisions.add(data["revision"])
    return dict(found), sorted(revisions)


def check_dns_and_grpc(code, target):
    program = """
import json, socket, grpc
from shortener.generated import shortener_pb2 as pb, shortener_pb2_grpc as rpc
names = [
    'postgres.sis4.svc.cluster.local',
    'redis.sis4.svc.cluster.local',
    'shortener.sis4.svc.cluster.local',
]
print(json.dumps({name: socket.gethostbyname(name) for name in names}))
with grpc.insecure_channel('shortener.sis4.svc.cluster.local:50051') as channel:
    result = rpc.ShortenerStub(channel).ResolveLink(pb.ResolveLinkRequest(code=CODE), timeout=3)
    assert result.url == TARGET, result
    print('gRPC service discovery returned ' + result.url)
""".replace("CODE", repr(code)).replace("TARGET", repr(target))
    output = kubectl("-n", "sis4", "exec", "deploy/shortener", "--", "python", "-c", program)
    record("in_cluster_dns_and_grpc", output.splitlines())


def check_basic_behavior():
    ready_pods(3)
    status, _, data = request("GET", "/health/ready")
    assert status == 200, (status, data)
    record("ingress_to_application", {"status": status})
    target = "https://example.com/sis4/" + str(uuid4())
    key = str(uuid4())
    status, _, created = request("POST", "/api/v1/links", {"url": target}, key)
    assert status == 201, (status, created)
    for _ in range(3):
        status, _, repeated = request("POST", "/api/v1/links", {"url": target}, key)
        assert status == 201 and repeated["code"] == created["code"], (status, repeated)
    status, _, _ = request("POST", "/api/v1/links", {"url": target + "-changed"}, key)
    assert status == 409, status
    record("idempotency_and_conflict", {"code": created["code"], "conflict_status": status})
    status, headers, _ = request("GET", "/" + created["code"])
    location = next(value for name, value in headers.items() if name.lower() == "location")
    assert status == 302 and location == target, (status, headers)
    record("browser_redirect", {"status": status, "location": location})
    distribution, _ = instances()
    assert len(distribution) >= 2, distribution
    record("requests_reached_multiple_pods", distribution)
    check_dns_and_grpc(created["code"], target)
    return created["code"], target


def check_pod_replacement(code):
    before = ready_pods(3)
    service_ip = kubectl("-n", "sis4", "get", "svc", "shortener", "-o", "json", as_json=True)[
        "spec"
    ]["clusterIP"]
    removed = before[0]["metadata"]
    print(f"Deleting {removed['name']} to demonstrate reconciliation", flush=True)
    kubectl("-n", "sis4", "delete", "pod", removed["name"], "--wait=false")
    after = ready_pods(3, excluded_uids={removed["uid"]})
    new = [
        p["metadata"]["name"]
        for p in after
        if p["metadata"]["uid"] not in {p["metadata"]["uid"] for p in before}
    ]
    assert new, "No replacement Pod was observed"
    ip_after = kubectl("-n", "sis4", "get", "svc", "shortener", "-o", "json", as_json=True)["spec"][
        "clusterIP"
    ]
    assert ip_after == service_ip
    status, _, data = request("GET", "/api/v1/links/" + code)
    assert status == 200, (status, data)
    record(
        "pod_replacement_and_stable_service",
        {"deleted": removed["name"], "replacement": new, "service_ip": service_ip},
    )


def check_declarative_scale_and_rollout():
    try:
        kubectl("apply", "-k", str(ROOT / "k8s/overlays/scale-5"))
        ready_pods(5)
        record("declarative_scale", {"ready_replicas": 5})
        kubectl("apply", "-k", str(ROOT / "k8s/overlays/rollout-v2"))
        kubectl("-n", "sis4", "rollout", "status", "deployment/shortener", "--timeout=240s")
        current = ready_pods(3)
        assert all(p["metadata"]["annotations"]["sis4/revision"] == "v2" for p in current)
        distribution, revisions = instances()
        assert revisions == ["v2"], revisions
        sets = kubectl("-n", "sis4", "get", "rs", "-l", "app=shortener", "-o", "json", as_json=True)
        assert len(sets["items"]) >= 2, "A second ReplicaSet was not observed"
        record(
            "configuration_rollout",
            {"replica_sets": len(sets["items"]), "revision": revisions, "pods": distribution},
        )
    finally:
        kubectl("apply", "-k", str(ROOT))
        kubectl("-n", "sis4", "rollout", "status", "deployment/shortener", "--timeout=240s")
        ready_pods(3)


def check_postgres_persistence(code, target):
    pvc = kubectl("-n", "sis4", "get", "pvc", "data-postgres-0", "-o", "json", as_json=True)
    previous = pods("postgres")[0]["metadata"]["uid"]
    kubectl("-n", "sis4", "delete", "pod", "postgres-0", "--wait=true")
    ready_pods(1, excluded_uids={previous}, app="postgres")
    ready_pods(3)
    # Query SQL directly so a cached HTTP response cannot hide data loss.
    assert re.fullmatch(r"[A-Za-z0-9]{8}", code), "Unexpected code returned by the API"
    sql = f"SELECT target_url FROM links WHERE code='{code}';"
    stored = kubectl(
        "-n",
        "sis4",
        "exec",
        "postgres-0",
        "--",
        "psql",
        "-U",
        "shortener",
        "-d",
        "shortener",
        "-Atc",
        sql,
    )
    assert stored == target, stored
    after = kubectl("-n", "sis4", "get", "pvc", "data-postgres-0", "-o", "json", as_json=True)
    assert after["metadata"]["uid"] == pvc["metadata"]["uid"]
    record(
        "postgres_pod_replacement_kept_data",
        {"pvc": pvc["metadata"]["name"], "same_pvc_uid": True, "code": code},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--full",
        action="store_true",
        help="Also check scale, rollout and PostgreSQL Pod replacement",
    )
    parser.add_argument("--output", default="docs/evidence/kubernetes.json")
    args = parser.parse_args()
    report = {
        "started_at": datetime.now(UTC).isoformat(),
        "full": args.full,
        "checks": OBSERVATIONS,
    }
    try:
        kubectl("apply", "--dry-run=server", "-k", str(ROOT))
        record("server_side_manifest_validation", {"result": "accepted"})
        code, target = check_basic_behavior()
        check_pod_replacement(code)
        if args.full:
            check_declarative_scale_and_rollout()
            check_postgres_persistence(code, target)
        report["result"] = "pass"
    except Exception as exc:
        report.update(result="fail", error=str(exc))
        raise
    finally:
        report["finished_at"] = datetime.now(UTC).isoformat()
        destination = ROOT / args.output
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        print(f"Evidence: {destination}", flush=True)


if __name__ == "__main__":
    main()
