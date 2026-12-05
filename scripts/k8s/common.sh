#!/usr/bin/env bash
set -euo pipefail
SIS4_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SIS4_CONFIG="$SIS4_ROOT/.local/kubeconfig"
SIS4_KIND="${KIND_BIN:-$SIS4_ROOT/.local/bin/kind}"
kc() {
  kubectl --kubeconfig "$SIS4_CONFIG" --context kind-sis4 "$@"
}
