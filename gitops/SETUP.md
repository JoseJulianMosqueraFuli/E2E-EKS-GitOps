# GitOps setup and verification

[GitOps overview](README.md) · [Documentation index](../docs/README.md) · [Runtime contract](../docs/architecture/platform-runtime-config.md)

This guide explains the controller bootstrap implemented in the repository and the checks required
before applications can run on EKS. The first complete AWS bootstrap is still pending. The
[backlog](../docs/project/backlog.md) records the deployment blockers and acceptance evidence.

All commands below start at the **repository root**. Local validation requires no cluster; the
installation and reconciliation commands change the selected cluster.

## Validate before deployment

Use the [GitOps test guide](tests/README.md) to reproduce the GitHub Actions checks. These render
manifests and check configuration; they do not install controllers or establish AWS readiness.
The [E2E workflow](../.github/workflows/e2e-kind.yml) creates its temporary kind cluster in CI.

The intended ownership is Terraform for AWS, Flux for cluster infrastructure, and ArgoCD for
applications. Application source lives in `gitops/applications/apps/<app>/base/` and its overlays.
Existing namespace, NetworkPolicy and EBS CSI ownership conflicts must be resolved before deployment
(backlog #67 and #90).

## Deployment gates

Resolve the applicable items in the backlog before running the bootstrap. A successful Kustomize build
alone cannot detect these runtime failures.

| Gate | What must be ready | Tracking |
|---|---|---|
| AWS foundation | Reviewed Terraform plan, active remote state, reachable EKS API, workload roles, secrets and published images | HIGH-001, HIGH-003, #48–#51, #55 |
| Controller compatibility | Compatible pinned add-ons and ArgoCD; one owner for EBS CSI | #66, #67, #76 |
| Git sources | Every configured branch exists; dev currently references `develop`, absent in the recorded audit | #84 |
| ArgoCD endpoint | Resolve or remove the Ingress containing `${CERTIFICATE_ARN}` and `${DOMAIN_NAME}` before installing controllers | #85 |
| Application scope | Register destination clusters and restrict the ApplicationSet to the intended environments and applications | #86 |
| Storage and APIs | Create `gp3`; install required APIs or remove unsupported `ServiceMonitor`/`PrometheusRule` resources | #87, #88 |
| Data access | Correct the S3 upload policy and MLflow NetworkPolicies; verify access with the CNI enforcing policies | #89, #90, #59 |
| Image publishing | Make repeated publication compatible with immutable ECR tags | #91 |

Gatekeeper manifests currently declare policies without installing the controller (#79). External
Secrets, Kubeflow and monitoring still have AWS configuration gaps (#49). These components must not be
treated as ready simply because their Application entries exist.

## Prerequisites and environment names

For bootstrap, install Git, Bash, Python 3, kubectl and the AWS CLI. Configure AWS access, a kubeconfig
for the intended EKS cluster, and network access to its API. The EKS endpoint is private by default.
Kustomize is needed for the local rendering checks; Poetry manages the GitOps Python dependencies.

| Terraform / Make `ENV` | GitOps overlay / Flux `ENVIRONMENT` | Configured Git branch | ArgoCD destination name |
|---|---|---|---|
| `dev` | `dev` | `develop` | `mlops-dev-cluster` |
| `staging` | `staging` | `staging` | `mlops-staging-cluster` |
| `prod` | `production` | `main` | `mlops-prod-cluster` |

These are the committed mappings, not evidence that the branches or destination registrations exist.
The installer accepts `prod` as an alias for `production`.

Review the current context before selecting it for every subsequent command:

```bash
kubectl config current-context
export KUBE_CONTEXT="$(kubectl config current-context)"
kubectl --context "$KUBE_CONTEXT" cluster-info
aws sts get-caller-identity
```

## 1. Prepare runtime configuration

The [platform configuration guide](platform/README.md) describes the two ignored environment files.
After Terraform has been applied, use its `platform_config` and `flux_runtime_config` outputs as the
source of AWS identifiers.

```bash
make platform-config
terraform -chdir=infra/environments/dev output -json platform_config
terraform -chdir=infra/environments/dev output -json flux_runtime_config
```

Set `AWS_ACCOUNT_ID` and `AWS_REGION` in `gitops/platform/aws.env`. Copy
`gitops/platform/flux.env.example` to `gitops/platform/flux.env` if the latter does not yet exist,
then fill in the Terraform outputs and review the capacity settings. Keep both files out of Git.
Validate the configuration locally:

```bash
python3 gitops/scripts/validate-aws-config.py gitops/platform/aws.env
python3 gitops/scripts/validate-flux-config.py gitops/platform/flux.env
make validate-platform-config
```

The first two commands reject dummy or unresolved runtime values. The Make target only checks
placeholder replacement in the Argo Workflows, MLflow and model-serving overlays; it does not verify
AWS permissions or the configuration of every application.

## 2. Install the controllers

Once the deployment gates are resolved:

```bash
ENVIRONMENT=dev gitops/scripts/install-gitops-controllers.sh install
```

The script installs the pinned Flux distribution, creates `argocd/platform-aws-config`, installs
ArgoCD and its `platform-kustomize` plugin, and waits for controller rollouts. It checks the ArgoCD
application controller as a StatefulSet. `AWS_CONFIG_FILE` can select a different local AWS env file.

Supported actions are `install`, `flux`, `argocd`, `reconcile` and `verify`. Installing the controllers
does not configure Flux reconciliation, register destination clusters, or create the ApplicationSet.
One ArgoCD installation currently supplies one AWS account and region to all applications through
`platform-aws-config`; multiple accounts or regions require an extension to that contract.

## 3. Start Flux reconciliation

```bash
FLUX_CONFIG_FILE=gitops/platform/flux.env ENVIRONMENT=dev \
  gitops/scripts/install-gitops-controllers.sh reconcile
```

This creates `flux-system/platform-runtime-config`, applies the selected environment's Flux source
and root Kustomization, and waits for their Ready conditions. Child Kustomizations then manage the
controllers, security, add-ons and networking. Check the children explicitly in the verification step.
`ENVIRONMENT` selects only the Flux tree; it does not filter ArgoCD's ApplicationSet.

## 4. Register destinations and enable applications

First resolve #86: the AppProject and ApplicationSet refer to named destinations such as
`mlops-dev-cluster`, but the installer does not register them. Choose and implement the cluster
registration and application scope before applying the ApplicationSet.

The committed ApplicationSet generates **11 applications across three environments**, with automated
sync. It includes MLflow, Kubeflow, KServe, model-serving, monitoring, Argo Workflows, Feast, External
Secrets, Gatekeeper, Istio and Chaos. GPU Operator is optional and is not in that list. Review
[`mlops-applicationset.yaml`](applications/projects/mlops-applicationset.yaml) as the source of truth.

After destination registration, branch selection, scope and dependencies are ready, apply the two
reviewed resources explicitly:

```bash
kubectl --context "$KUBE_CONTEXT" apply -f gitops/applications/projects/mlops-core.yaml
kubectl --context "$KUBE_CONTEXT" apply -f gitops/applications/projects/mlops-applicationset.yaml
```

The `projects/` directory also contains legacy Helm Applications pointing to an example repository
(#69); applying the whole directory would include them. Keep application changes in Git and allow
ArgoCD to reconcile the canonical overlays. The [charts](charts/README.md) are a separate implementation
with outstanding cleanup, not an additional installation step for the same applications.

## 5. Access ArgoCD

The committed [server patch](infrastructure/controllers/argocd/argocd-server-patch.yaml) runs ArgoCD
with `--insecure` and root path `/argocd`. For local access through the Kubernetes API:

```bash
kubectl --context "$KUBE_CONTEXT" -n argocd port-forward svc/argocd-server 8080:80
```

Open `http://localhost:8080/argocd/` and use the credentials configured for that installation.
The bootstrap script has no `password` action. An externally accessible endpoint requires the
reviewed TLS/Ingress configuration from #85; the local HTTP endpoint is not a production TLS setup.

## 6. Verify the result

Check controller rollouts, then the resources they reconcile:

```bash
gitops/scripts/install-gitops-controllers.sh verify
kubectl --context "$KUBE_CONTEXT" -n flux-system get gitrepositories
kubectl --context "$KUBE_CONTEXT" -n flux-system get kustomizations
kubectl --context "$KUBE_CONTEXT" get helmreleases -A
kubectl --context "$KUBE_CONTEXT" -n argocd get applicationsets
kubectl --context "$KUBE_CONTEXT" -n argocd get applications
kubectl --context "$KUBE_CONTEXT" get pvc -A
```

Expected evidence is Ready sources, Kustomizations and HelmReleases; the intended Applications
reporting Synced and Healthy; and required PVCs Bound. Running controller pods alone do not establish
application health. A new model-serving predictor also needs a registered `@champion` before it can
start serving; see [model serving troubleshooting](../docs/troubleshooting.md#model-serving).

Verify secret retrieval, S3/KMS permissions, training and inference separately using the
[runtime contract](../docs/architecture/platform-runtime-config.md). Record actual outcomes in the
backlog; manifest validation does not close the pending EKS checks.

## Troubleshooting

| Symptom | Inspect |
|---|---|
| Controller installation fails at the Ingress | Unresolved host/certificate values (#85) |
| Flux source is not Ready | Repository URL, selected branch and authentication (#84) |
| Add-ons do not reconcile | Child Kustomization conditions and `platform-runtime-config` |
| ArgoCD cannot render an overlay | `platform-aws-config` and the `platform-kustomize` repo-server sidecar (#48) |
| Destination cluster is unknown | ArgoCD registration and the exact destination name (#86) |
| Unknown `ServiceMonitor` / `PrometheusRule` kind | Missing Prometheus Operator APIs (#88) |
| PVC remains Pending | StorageClass `gp3` and EBS CSI ownership (#87, #67) |
| Predictor cannot download its model | MLflow policy selectors, allowed namespaces and S3 access (#90, #73) |

Read conditions and logs before changing configuration:

```bash
kubectl --context "$KUBE_CONTEXT" -n flux-system describe gitrepository flux-system
kubectl --context "$KUBE_CONTEXT" -n flux-system describe kustomization infrastructure-controllers
kubectl --context "$KUBE_CONTEXT" -n flux-system logs deployment/source-controller --tail=100
kubectl --context "$KUBE_CONTEXT" -n flux-system logs deployment/kustomize-controller --tail=100
kubectl --context "$KUBE_CONTEXT" -n argocd logs deployment/argocd-server --tail=100
kubectl --context "$KUBE_CONTEXT" -n argocd logs statefulset/argocd-application-controller --tail=100
```

Application-specific failures are covered in the [troubleshooting guide](../docs/troubleshooting.md).

## Maintenance and recovery

Update pinned controller manifests in `gitops/infrastructure/controllers/` through a reviewed Git
change, run the rendering checks, and verify reconciliation after rollout. Keep credentials outside
Git and review effective RBAC, NetworkPolicies and admission enforcement on the deployed cluster.
ExternalSecret resources require the External Secrets Operator and an accessible backing secret store.

Git preserves desired controller and application configuration. A YAML export of Applications or
Kustomizations is only a diagnostic snapshot; it does not back up database contents, artifacts,
runtime configuration or credentials. Follow the [backup and recovery contract](../docs/architecture/platform-runtime-config.md#backup-and-recovery)
for MLflow database backup, restore verification and schema migrations. Preserve artifact storage and
the configuration needed to rebuild the cluster as part of the recovery procedure.
