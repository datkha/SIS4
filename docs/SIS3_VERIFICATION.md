# SIS 3 verification record

Prepared on 28 November 2026. The project contains Kubernetes manifests and executable demonstration scripts. The checks below distinguish offline validation from actual cluster behavior.

## Completed checks

| Check | Observed result |
|---|---|
| `kubectl kustomize` for base, scale-5 and rollout-v2 | All three variants rendered |
| kubeconform v0.7.0, strict Kubernetes 1.34.3 schemas | 60 valid resources, 0 invalid, 0 errors, 0 skipped across three variants |
| Cross-object validation | Workload selectors, Service target ports, generated ConfigMap/Secret references, Ingress backend/class, StatefulSet headless Service and PVC template passed |
| Expected declarations | Base 3/v1, scale overlay 5/v1, rollout overlay 3/v2 |
| Database initialization source | `sql/001_schema.sql` and `k8s/base/schema.sql` identical |
| `uv run --frozen pytest tests/test_domain.py tests/test_retries.py -q` | 15 passed |
| `uv run --frozen ruff check src scripts tests` | Passed |
| `uv run --frozen ruff format --check src scripts tests` | Passed |
| `bash -n` on shell scripts | Parsed successfully |
| kind v0.31.0 and kubeconform downloads | SHA-256 checksums verified against official release checksum files |

Offline manifest results are saved in [evidence/manifests.json](evidence/manifests.json). They validate declarations and references, not image execution, cluster admission, scheduling or live routing.

## Runtime blocker

Docker Engine did not answer readiness checks. Its local Unix socket returned connection refused. Opening Docker Desktop did not restore the engine. A standard `docker desktop restart --timeout 45` failed to stop its existing processes with `context deadline exceeded`.

No force termination, factory reset or deletion of existing Docker data was performed. No SIS 3 cluster was created. A live image build, server-side dry-run, Pod replacement, ingress routing, scale/rollout and PVC persistence are therefore **not verified in this run**. The historical SIS 2 test and performance records are separate and must not be presented as SIS 3 cluster evidence.

## Finish runtime verification

After Docker Desktop reports a running engine:

```bash
./scripts/k8s/up.sh
./scripts/k8s/demo.sh --full
```

Only a successful execution of these commands provides the live observations. `demo.py` writes `docs/evidence/kubernetes.json` with each completed check and a final pass/fail result. It restores the base three-replica configuration after the scale/rollout exercise.

The full run checks database Pod replacement on the existing PVC, not worker-node loss or backup recovery. It changes a Pod-template configuration annotation to exercise rolling update, not a new application binary. It does not certify zero request loss, production HA or the SIS 1 RPS and latency targets.
