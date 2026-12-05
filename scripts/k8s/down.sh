#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"
if [[ "${1:-}" != "--delete-lab-data" ]]; then
  printf '%s\n' 'Deleting this kind cluster removes its local PostgreSQL volume.' \
    'To intentionally delete this lab and its data:' \
    './scripts/k8s/down.sh --delete-lab-data'
  exit 1
fi
"$SIS4_KIND" delete cluster --name sis4
