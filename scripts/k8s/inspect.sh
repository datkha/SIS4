#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/common.sh"
kc get nodes -o wide
kc -n kube-system get pods
kc -n sis4 get deploy,rs,pods,svc,ingress,pvc -o wide
kc -n sis4 get endpointslices -l kubernetes.io/service-name=shortener
kc -n sis4 get events --sort-by=.metadata.creationTimestamp
