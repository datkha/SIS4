#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"
cd "$SIS4_ROOT"
command -v kubectl >/dev/null
command -v docker >/dev/null
python3 - <<'PY'
import subprocess
try:
    subprocess.run(["docker", "info"], capture_output=True, check=True, timeout=10)
except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
    raise SystemExit("Docker Engine is not ready. Open Docker Desktop, wait for Engine running, then retry.")
PY
if [[ ! -x "$SIS4_KIND" ]]; then
  python3 scripts/k8s/install_kind.py
fi
mkdir -p .local
if ! "$SIS4_KIND" get clusters | grep -qx sis4; then
  "$SIS4_KIND" create cluster --name sis4 --config k8s/kind.yaml \
    --kubeconfig "$SIS4_CONFIG" --wait 180s
else
  "$SIS4_KIND" export kubeconfig --name sis4 --kubeconfig "$SIS4_CONFIG"
fi
docker build --build-arg BUILD_VERSION=v1 -t sis4-shortener:1.0.0 .
docker build --build-arg BUILD_VERSION=v2 -t sis4-shortener:1.1.0 .
"$SIS4_KIND" load docker-image sis4-shortener:1.0.0 sis4-shortener:1.1.0 --name sis4
kc apply -k .
kc -n sis4 rollout status statefulset/postgres --timeout=240s
kc -n sis4 rollout status deployment/redis --timeout=180s
# The local image tag is reused; restart Pods after loading a rebuilt image.
kc -n sis4 rollout restart deployment/shortener
kc -n sis4 rollout status deployment/shortener --timeout=300s
kc -n sis4 rollout status deployment/traefik --timeout=180s
kc apply --dry-run=server -k . >/dev/null
python3 - <<'PY'
import time
import urllib.request
for attempt in range(45):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8084/health/ready", timeout=3) as response:
            if response.status == 200:
                print("SIS 4 is ready: http://127.0.0.1:8084/docs")
                break
    except (OSError, TimeoutError):
        pass
    time.sleep(2)
else:
    raise SystemExit("Ingress is not ready. Run scripts/k8s/inspect.sh for diagnostics.")
PY
printf '%s\n' 'Run ./scripts/highload/demo.sh --scenario qos for SIS4.'
