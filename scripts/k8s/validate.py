"""Offline manifest schemas and cross-object invariants for every SIS4 profile."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

import yaml

from scripts.highload.capacity import qos

ROOT = Path(__file__).resolve().parents[2]


def verify_objects(objects, expected_namespace):
    inventory = {(obj["kind"], obj["metadata"]["name"]): obj for obj in objects}
    assert len(inventory) == len(objects), "Duplicate object names"
    cluster_kinds = {"Namespace", "ClusterRole", "ClusterRoleBinding", "IngressClass", "APIService"}
    for obj in objects:
        if obj["kind"] == "Namespace":
            assert obj["metadata"]["name"] == expected_namespace, "Incorrect Namespace name"
        elif obj["kind"] not in cluster_kinds:
            assert obj["metadata"].get("namespace") == expected_namespace, (
                "Incorrect resource namespace",
                obj["kind"],
                obj["metadata"]["name"],
            )
        for subject in obj.get("subjects", []):
            if subject["kind"] == "ServiceAccount":
                assert subject.get("namespace") == expected_namespace, "Incorrect RBAC namespace"
    workloads = [obj for obj in objects if obj["kind"] in {"Deployment", "StatefulSet"}]
    for workload in workloads:
        pod = workload["spec"]["template"]
        labels = pod["metadata"]["labels"]
        assert all(
            labels.get(k) == v for k, v in workload["spec"]["selector"]["matchLabels"].items()
        )
        for container in pod["spec"]["containers"]:
            for source in container.get("envFrom", []):
                kind = "ConfigMap" if "configMapRef" in source else "Secret"
                reference = source.get("configMapRef", source.get("secretRef"))["name"]
                assert (kind, reference) in inventory, (kind, reference)
            for env in container.get("env", []):
                secret = env.get("valueFrom", {}).get("secretKeyRef")
                if secret:
                    assert secret["key"] in inventory[("Secret", secret["name"])]["data"]
            if container.get("image", "").startswith("sis4-shortener:"):
                assert pod["spec"]["terminationGracePeriodSeconds"] >= 25
                assert pod["spec"]["securityContext"]["fsGroup"] == 10001
                assert container["lifecycle"]["preStop"]["exec"]["command"] == [
                    "python",
                    "-m",
                    "shortener.pre_stop",
                ]
                assert container["livenessProbe"]["httpGet"]["path"] == "/health/live"
                assert container["readinessProbe"]["httpGet"]["path"] == "/health/ready"
        for volume in pod["spec"].get("volumes", []):
            if "configMap" in volume:
                assert ("ConfigMap", volume["configMap"]["name"]) in inventory
    for service in [obj for obj in objects if obj["kind"] == "Service"]:
        selector = service["spec"].get("selector")
        if not selector:
            continue
        selected = [
            w
            for w in workloads
            if all(
                w["spec"]["template"]["metadata"]["labels"].get(k) == v for k, v in selector.items()
            )
        ]
        assert selected, service["metadata"]["name"]
        for port in service["spec"]["ports"]:
            target = port.get("targetPort", port["port"])
            for workload in selected:
                ports = [
                    p
                    for c in workload["spec"]["template"]["spec"]["containers"]
                    for p in c.get("ports", [])
                ]
                assert any(
                    p.get("name") == target
                    if isinstance(target, str)
                    else p["containerPort"] == target
                    for p in ports
                )
    for hpa in [obj for obj in objects if obj["kind"] == "HorizontalPodAutoscaler"]:
        target = inventory[("Deployment", hpa["spec"]["scaleTargetRef"]["name"])]
        assert "replicas" not in target["spec"], (
            "HPA owns replicas; do not pin them in this overlay"
        )
        assert all(
            c["resources"]["requests"].get("cpu")
            for c in target["spec"]["template"]["spec"]["containers"]
        )
    for ingress in [obj for obj in objects if obj["kind"] == "Ingress"]:
        assert ("IngressClass", ingress["spec"]["ingressClassName"]) in inventory
        service = ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]
        assert ("Service", service["name"]) in inventory
    return inventory


def validate_profile(name, folder, kubeconform):
    rendered = subprocess.check_output(["kubectl", "kustomize", str(folder)], text=True)
    objects = list(yaml.safe_load_all(rendered))
    expected_namespace = "kube-system" if name == "metrics-server" else "sis4"
    inventory = verify_objects(objects, expected_namespace)
    result = {"profile": name, "objects": len(objects), "references": "pass"}
    api = inventory.get(("Deployment", "shortener"))
    if api:
        result["api_qos_from_declaration"] = qos(api["spec"]["template"]["spec"]["containers"])
        expected = {"qos-guaranteed": "Guaranteed", "qos-best-effort": "BestEffort"}.get(
            name, "Burstable"
        )
        assert result["api_qos_from_declaration"] == expected, (name, result)
    if name in {"cpu-low", "cpu-high"}:
        c = inventory[("Deployment", "cpu-lab")]["spec"]["template"]["spec"]["containers"][0]
        assert qos([c]) == "Burstable", "Keep QoS constant while changing the CPU limit"
        assert c["resources"]["limits"]["cpu"] == ("100m" if name == "cpu-low" else "1000m")
    if name.startswith("canary"):
        cm = next(
            o for o in objects if o["kind"] == "ConfigMap" and "routing.yaml" in o.get("data", {})
        )
        routing = yaml.safe_load(cm["data"]["routing.yaml"])
        weights = {
            s["name"]: s["weight"]
            for s in routing["http"]["services"]["sis4-release"]["weighted"]["services"]
        }
        assert weights == ({"stable": 90, "canary": 10} if name == "canary-10" else {"canary": 100})
    if kubeconform:
        completed = subprocess.run(
            [
                kubeconform,
                "-strict",
                "-summary",
                "-output",
                "json",
                "-kubernetes-version",
                "1.34.3",
                "-",
            ],
            input=rendered,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        result["schema"] = json.loads(completed.stdout)["summary"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--kubeconform", help="Optional executable for strict Kubernetes schema validation"
    )
    args = parser.parse_args()
    assert (ROOT / "sql/001_schema.sql").read_bytes() == (ROOT / "k8s/base/schema.sql").read_bytes()
    source = json.loads((ROOT / "k8s/platform/metrics-server/SOURCE.json").read_text())
    assert (
        hashlib.sha256(
            (ROOT / "k8s/platform/metrics-server/upstream.yaml").read_bytes()
        ).hexdigest()
        == source["sha256"]
    )
    profiles = [("base", ROOT)] + [
        (p.name, p)
        for p in sorted((ROOT / "k8s/overlays").iterdir())
        if (p / "kustomization.yaml").exists()
    ]
    profiles.append(("metrics-server", ROOT / "k8s/platform/metrics-server"))
    report = {
        "result": "pass",
        "scope": "Offline declarations and schemas; not live Kubernetes evidence",
        "profiles": [validate_profile(name, path, args.kubeconform) for name, path in profiles],
    }
    target = ROOT / "docs/evidence/manifests.json"
    target.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
