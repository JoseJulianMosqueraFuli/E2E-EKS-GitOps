# Troubleshooting

[← Documentation index](README.md)

Start with the failing layer, then use the symptom tables below. The first table covers deployment
blockers identified by static inspection; later tables record failures observed during kind E2E work.
The [backlog](project/backlog.md) remains the source of truth for resolution and runtime verification.

## Where to look first

- **E2E artifacts:** the `chaos-kind-evidence` artifact of each `E2E (kind)` run keeps pods, events,
  workflows, Litmus resources and container logs. `serving-kind-evidence` retains serving diagnostics.
  Both have 14-day retention and are uploaded when files were produced; an early failure can leave
  no artifact. Start with the first failed workflow step and its log.
- **Smoke test output:** on failure, `scripts/e2e/kind-smoke.sh` prints a pod summary
  (`scripts/e2e/pod_summary.py`) with restarts, waiting reasons and termination reasons.
- **Chaos workflows:** `scripts/e2e/kind-chaos.sh` prints the failed nodes, pod status and the last log
  lines of each workflow pod when a workflow ends in an unexpected phase or times out.

## Before debugging a first AWS deployment

These are expected failure modes from the recorded audit, not new observations from EKS.
Do not rerun `apply` or change a live resource to work around them without fixing its canonical source.

| Symptom | Check in the repository | Tracked work |
|---|---|---|
| Flux cannot fetch dev, or ArgoCD cannot generate manifests | Git branch selected by the dev Flux source and ApplicationSet must exist on origin | #84 |
| ArgoCD controller installation or infrastructure sync fails at the Ingress | `${CERTIFICATE_ARN}` and `${DOMAIN_NAME}` remain unresolved in the controller manifests | #85 |
| ArgoCD cannot find a destination cluster, or generates unwanted environments/apps | Register the named cluster and scope the ApplicationSet before applying it | #86 |
| PostgreSQL, artifact gateway or monitoring PVCs remain `Pending` | `gp3` is referenced but not declared; EBS CSI also has duplicate owners | #67, #87 |
| Sync reports no match for `ServiceMonitor` or `PrometheusRule` | Those resources require Prometheus Operator CRDs, which the current bootstrap does not install | #88 |
| Pipeline or backup uploads return S3 `AccessDenied` | The bucket policy denies uploads without an SSE header even though default encryption is configured | #89 |
| Predictor cannot reach MLflow with NetworkPolicies enabled | Check policy ownership and whether selectors match actual server pod labels | #90 |
| Repeating ECR publication fails on an existing tag | The publishing workflow must handle immutable tags | #91 |
| Workflow cannot resolve the default MLflow hostname | Service names have environment prefixes; WorkflowTemplate defaults still use the unprefixed name | #97 |

Bootstrap prerequisites and commands are in [GitOps setup](../gitops/SETUP.md). For an existing
cluster, these read-only commands help locate the failing layer; inspect the context first:

```bash
kubectl config current-context
kubectl get gitrepositories,kustomizations -n flux-system
kubectl get applications -n argocd
kubectl get pods,svc,pvc -n mlflow
kubectl get inferenceservices,pods -n models
kubectl get storageclasses
kubectl get events -n mlflow --sort-by=.lastTimestamp
```

An unknown resource type indicates that its CRD may not be installed. Use the names returned by
`kubectl get` for subsequent `describe`, `logs` or port-forward commands: overlays can prefix Services
and Deployments with `dev-`, `staging-` or `prod-`. A successful Kustomize render cannot detect missing
controllers, provision storage or verify network connectivity.

## MLflow

| Symptom | Cause | Fix |
|---|---|---|
| Training ends without `model-uri.txt` / `run-id.txt`; MLflow returns 404 for `/api/2.0/mlflow/logged-models` | MLflow client 3.x talking to a 2.x server | Keep the client (`ml-platform/poetry.lock`) and the server (`ml-platform/Dockerfile.mlflow-server`) on the same version, currently 3.18.0. A GitOps test checks the parity |
| MLflow pods are `OOMKilled`, restart, and fail with table creation conflicts on first start | Two workers per pod, and several replicas creating the schema at the same time | One worker, 1536 MiB in dev/staging/kind and 2 GiB in prod. The `initialize-mlflow-database` init container serializes schema creation with a PostgreSQL lock (`37f5508`). Existing databases need an explicit migration |
| `evaluate-model-step` fails downloading the model; signed URLs point to `dev-mlflow-minio:9000` | The short Service name does not resolve from the `argo-workflows` namespace | Use the full name `<prefix>-mlflow-minio.mlflow.svc.cluster.local:9000` (`1159cc1`, `0626076`) |
| The S3 gateway image cannot be pulled (401 from Docker Hub and quay.io) | MinIO stopped publishing community images | Replaced by Versity Gateway `versity/versitygw:v1.8.0` (`8a07e34`). Resources keep the `mlflow-minio` names (backlog #57) |
| PostgreSQL does not start on kind | The image runs as UID 70, not 999 | `runAsUser: 70` and `fsGroup: 70` in the StatefulSet (`e45f7dd`) |

## Argo Workflows

| Symptom | Cause | Fix |
|---|---|---|
| `argo-server` in `CrashLoopBackOff` with `Error: issuer empty` | `--auth-mode=sso` without an `sso` block in the ConfigMap | `--auth-mode=client` (Kubernetes token + RBAC) until an OIDC provider exists (backlog #47) |
| Submitted workflows stay untouched by the controller | `instanceID` requires the `workflows.argoproj.io/controller-instanceid` label on every Workflow | `instanceID` removed; there is a single controller (backlog #45) |
| The controller does not start when `persistence` is configured | Workflow archiving requires PostgreSQL or MySQL | Archiving disabled until a database is provided (backlog #46) |
| Steps fail to start on the emissary executor | Without `command`, emissary looks up the entrypoint in the image registry, which fails for images loaded into kind | Explicit `command: [python, -m, src.cli]` in each step (`2ca2b2e`) |

## Model serving

| Symptom | Cause | Fix |
|---|---|---|
| The `default-model` predictor restarts and ArgoCD reports `model-serving` as degraded on a new cluster | The predictor resolves `@champion` at startup, and no model has been registered yet | Run the training pipeline. Once `@champion` exists, the next restart or deployment loads it |
| `model-deployment-template` fails at `reject-candidate` | `verify` rejected the new version (it never reported the expected version, returned `4xx`, or its predictions differ from the registry). `restore-champion` and `verify-rollback` show whether the previous version is serving again | Read the `verify` logs. The rollout annotation `mlops-platform/model-version` on the InferenceService shows the version rolled out last |

## Chaos and Litmus

| Symptom | Cause | Fix |
|---|---|---|
| Service `litmus-chaos-exporter` is rejected | Scrape configuration was stored under `metadata.labels`; `/metrics` is invalid as a label value | Moved to `metadata.annotations`; a regression test checks labels (`47b8228`) |
| Workflow scripts fail: kubectl tries `http://localhost:8080` | The script containers had no kubeconfig | `KUBECONFIG=/chaos/kubeconfig`, built from the ServiceAccount CA and `tokenFile` (`cb0d779`) |
| `prepare-canary` in `ImagePullBackOff` with a malformed `mlops-platform:0.1.0` reference | Account/region replacements reached WorkflowTemplate image fields that the Kustomize image transformer did not know | `images-config.yaml` declares the WorkflowTemplate image paths (`b89faa0`) |
| Cleanup check fails after `Stop` | Engines end in `stopped`, not `completed`, when the workflow is cancelled | The engine wait accepts both states and reports the actual one (`fada72f`) |

## Python and CI

| Symptom | Cause | Fix |
|---|---|---|
| Feast tests fail inside the Docker `test` stage with `FileNotFoundError` | `.dockerignore` excluded `feature_store.yaml` and `feature_definitions.py` | Both files are copied into the `test` stage (`104e203`) |
| `poetry install` in `gitops/` tries to install a package that does not exist | Poetry treated the tooling directory as a package | `package-mode = false` in `gitops/pyproject.toml` |
| Docker build reports Python 3.15 is not allowed (`>=3.11,<3.13`) | Dependabot PR #7 changes the base image to `python:3.15.0-slim-bookworm`; Poetry correctly rejects it | The images and ML CI use Python 3.14.11, with the project range extended to `<3.15`. Dependabot excludes Python images `>=3.15`: pandas 2.x and the PyArrow versions accepted by MLflow lack 3.15 wheels, and locked Great Expectations requires Python `<3.15`. Re-running the same PR commit will fail again |
