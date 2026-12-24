# Platform configuration and recovery contract

[Documentation index](../README.md) · [Current backlog](../project/backlog.md)

## Decision (2026-10-20)

Terraform owns AWS resources; Flux owns cluster infrastructure; ArgoCD owns applications. An ignored
`gitops/platform/aws.env` cannot be read from an ordinary ArgoCD checkout. Committing account values
would duplicate configuration, and patching a generated ConfigMap would still require its missing env file.
The selected solution is the `platform-kustomize` Config Management Plugin, with a separate temporary
volume and the same pinned ArgoCD image as the repository server.

The installer creates `argocd/platform-aws-config` from a validated local `aws.env`. The plugin injects
that configuration into its temporary checkout and runs Kustomize. It rejects missing or dummy account
values. ApplicationSet selects the plugin explicitly. Local and kind checks continue to use the example
configuration. One ArgoCD installation currently supplies one AWS account and region to its applications;
separate accounts/regions need a scoped configuration extension before being registered there.

This follows the [ArgoCD sidecar plugin model](https://argo-cd.readthedocs.io/en/release-2.9/operator-manual/config-management-plugins/).

## Decision: S3 traffic inside the VPC (2026-11-08)

**Context.** In production MLflow stores artifacts in S3 and signs download URLs for
`s3.<region>.amazonaws.com`; predictors and pipeline steps download through those URLs. The VPC only had
the S3 gateway endpoint, which routes S3's public addresses. NetworkPolicies select destinations by IP,
cannot reference the gateway prefix list, and the MLflow policy only allows `10.0.0.0/8:443`.

**Options.** Allow 443 to any public address from MLflow and predictors; list S3's published IP ranges,
which change and cannot be rendered per region; or add an S3 interface endpoint whose private DNS answers
for in-VPC clients.

**Decision.** `enable_s3_interface_endpoint` creates the interface endpoint with
`private_dns_only_for_inbound_resolver_endpoint = false`, so regional S3 names resolve to endpoint
addresses inside the VPC for all workloads. It is on in all three environments. Dev enabled it in
`b2f76b5` (2026-11-08), in the same change that turned on NetworkPolicy enforcement; there MLflow still
uses the in-cluster gateway, but the backup job, whose egress allows only `10.0.0.0/8:443`, reaches the
backups bucket through the endpoint. The gateway endpoint stays.

**Consequences.** S3 traffic in every environment is billed per AZ-hour and per GB processed
([AWS PrivateLink pricing](https://aws.amazon.com/privatelink/pricing/)); the gateway endpoint is free.
The interface endpoint does not support TLS 1.3, so clients negotiate TLS 1.2. The production predictor
NetworkPolicy allows 443 to the same block as MLflow. The `vpc-cni` add-on sets `enableNetworkPolicy`, so
these rules apply from the first deployment; enforcement still needs an EKS test (backlog #59).

## Decision: persistent dev foundation (2026-11-12)

**Context.** Dev runs only in short test windows (at most 3 hours from apply to teardown). The ECR
repositories, the KMS key, the buckets and the GitHub publisher lived in the same root as the VPC and the
cluster, so every window had to publish the images again after `apply` and empty versioned buckets and
ECR before `destroy`.

**Options.** A separate Terraform root for the foundation, which must be wired into the backend
bootstrap, `terraform-plan.yml`, Dependabot and the structure tests; or an on/off variable in the
existing dev root.

**Decision.** `cluster_enabled` in `infra/environments/dev` (default `true`) creates the `vpc`, `eks` and
`workload_identity` modules and the Glue catalog, whose crawlers run on a daily schedule and would bill
between windows. With `false` only KMS, S3, ECR and the ECR publisher remain.
`scripts/aws-window.sh` drives the cycle: `foundation` before the first window, `up` and `down` around
each window, and `report` for billable leftovers. Without `--execute` (`EXECUTE=1` in `make`),
the three lifecycle commands only print the steps. The explicit report always performs live reads.
Staging and prod keep their single root because they are long-lived by design.

**Consequences.** Images are published once, before a window, and `down` does not touch buckets or ECR.
Between windows the state, the KMS key, the buckets and ECR stay in the account; that monthly cost
has not been priced yet. `terraform destroy` still removes everything, so the buckets and repositories
must be emptied first, including object versions and delete markers. The clusters created in each window
reuse the same KMS key.

## AWS resources

- Data and backup bucket names include the environment, account and region. Outputs are the integration
  contract. Changing names on an existing deployment may replace buckets: review the real Terraform
  plan and migrate data before applying it.
- `workload-identity` creates separate roles for MLflow artifacts, Argo steps, PostgreSQL backups and
  MLflow secret retrieval. Trust policies match an exact namespace, service account and STS audience.
  Argo has no ECR permissions: deployments move the `@champion` alias instead of building images.
  `scripts/setup-mlops-stack.sh` creates no IAM roles; it stops if one of these is missing.
- The [ECR publisher](../../infra/modules/ecr-publisher/main.tf) trusts the configured GitHub
  repository, its environment and the `main` branch. Only dev publishes initial images. Promotion
  of the same digest to staging and prod is tracked in #65.

None of these resources are created by validation. Secrets Manager database/gateway values must also
exist before External Secrets can populate the Kubernetes Secrets.

### Prepare ECR publication through OIDC

1. In GitHub **Settings → Environments**, create `dev` and allow deployments only from the branch
   `main`. Keep this separate from [terraform-plan-dev](../terraform-ci.md). The planning role has
   no ECR permissions. Configure the environment before dispatching the publisher.
2. Verify that the [repository OIDC settings](https://api.github.com/repos/JoseJulianMosqueraFuli/E2E-EKS-GitOps/actions/oidc/customization/sub)
   use the prefix `repo:JoseJulianMosqueraFuli/E2E-EKS-GitOps`. The shared role checks
   `aud=sts.amazonaws.com`, `sub=repo:<owner>/<repository>:environment:<environment>` and
   [`ref=refs/heads/main`](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_iam-condition-keys.html)
   with exact matches. A [custom or immutable subject](https://docs.github.com/en/actions/reference/security/oidc)
   requires updating the trust policy before publishing.
3. During the approved AWS setup, check for the account's GitHub provider first. If it already
   exists, set `github_oidc_provider_arn` in the ignored Terraform variables before the first dev
   plan. It must belong to the same account and use `token.actions.githubusercontent.com` with
   audience `sts.amazonaws.com`. Otherwise dev creates it once. Staging and prod reuse it.
4. After the dev foundation exists, set the `dev` environment variables `AWS_ROLE_ARN` from
   `ecr_publisher_role_arn` and `AWS_REGION` from `platform_config.AWS_REGION`. The publisher can
   obtain an ECR token and pull or push images only in the trainer, MLflow server and monitoring
   repositories. Dispatch the [publisher](../../.github/workflows/publish-ecr.yml) from `main`
   with the version used by the overlays. Verify the first publication and the retry below.

### Retrying a dev ECR publication

The manual [publisher](../../.github/workflows/publish-ecr.yml) checks the version and
`sha-<commit>` tags in all three repositories. The [release script](../../gitops/scripts/publish_ecr.py)
uses `BatchGetImage` with the existing OIDC role. Only `ImageNotFound` counts as a missing tag.
An existing image is pulled by digest. Trainer and monitoring must match the Git revision.
The MLflow server can be shared across platform releases when its version and the fingerprint
of `Dockerfile.mlflow-server` and `src/pipelines/mlflow_bootstrap.py` match.

All three images pass through Trivy, including reused images. Before writing, the publisher checks
the resolved digests again. New images are pushed under their commit tag. The missing alias is
created from the [same manifest](https://docs.aws.amazon.com/AmazonECR/latest/userguide/image-retag.html)
with `PutImage`. Both tags must resolve to the same digest. The job logs that digest for each image.

If a publication stops partway through, retry the same Git commit and platform version. Publication
across repositories is not atomic. A completed retry writes nothing when all six tags match.
Conflicting tags or missing provenance labels stop publication. Use a new platform version for
trainer or monitoring changes. A changed MLflow build requires a new immutable server version
aligned with its lock and manifests. Bumping only the platform version cannot replace that image.

Run `make test-dev-window` at the repository root to exercise publication, window previews and
bootstrap checks offline. The tests simulate Docker, ECR, Terraform and kubectl. Real OIDC access
and registry behavior remain to be verified.

## Bootstrap sequence

After the cloud configuration is reviewed and applied by the operator:

1. Use Terraform `platform_config` output to populate `gitops/platform/aws.env`.
2. Run `gitops/scripts/install-gitops-controllers.sh install` with the intended `KUBE_CONTEXT`.
   It installs the complete pinned Flux distribution and waits for ArgoCD's application controller as a
   StatefulSet. ArgoCD requires real platform values before its repository server starts.
3. Copy `gitops/platform/flux.env.example` to the ignored `gitops/platform/flux.env`. Merge the Terraform
   `flux_runtime_config` output and review capacity defaults. No `REPLACE_` value may remain.
4. Run `FLUX_CONFIG_FILE=gitops/platform/flux.env ENVIRONMENT=dev gitops/scripts/install-gitops-controllers.sh reconcile`.
   Flux reads `platform-runtime-config` for addons, networking and security. Each resource tree has one
   owner; child Flux Kustomizations reconcile actual `gitops/infrastructure/...` paths.
5. With the images and secrets available, run
   `ENVIRONMENT=dev gitops/scripts/install-gitops-controllers.sh applications`.
   Dev waits for the four Flux layers and checks that `gp3` exists before enabling the five
   applications on the local cluster. Verify application health separately before starting a fault.

Preview the three lifecycle commands offline with
`make window-foundation window-up window-down EXECUTE=0`. The preview uses the default cluster
name and prints the cleanup and reporting steps. The separate `make window-report` target
queries Terraform and AWS even when `EXECUTE` is unset.

In dev, `make window-up EXECUTE=1` runs these steps: it applies with `cluster_enabled=true`, writes
`aws.env` and `flux.env` from the Terraform outputs (keeping capacity values from an existing
`flux.env`), then calls the installer with `install`, `reconcile` and `applications`. Each phase is logged
with a UTC timestamp. `make window-down EXECUTE=1` deletes the ArgoCD applications and every
PersistentVolumeClaim, waits until no EBS-backed PersistentVolume remains, applies
`cluster_enabled=false`, deletes the control plane log group (#94) and lists leftovers: the cluster,
every unattached EBS volume in the region, NAT gateways tagged `Environment=dev`,
unassociated Elastic IPs and the log group. The Kubernetes cleanup has one budget
(`WINDOW_CLEANUP_SECONDS`, 600 by default, half of it for the applications), and the claims are deleted
even when the application step fails. If the cluster does not answer, it skips the Kubernetes cleanup and
still tears down the cluster, so billing stops. `.github/workflows/e2e-kind-bootstrap.yml`
rehearses the Flux layers and the ArgoCD application generation on kind (backlog #101).

Dev follows `main` and excludes the optional ArgoCD Ingress. The bootstrap overlay selects
`https://kubernetes.default.svc`. The [kind rehearsal](https://github.com/JoseJulianMosqueraFuli/E2E-EKS-GitOps/actions/runs/50425607480)
checked layer readiness and application rendering. EKS access, S3 uploads and communication
under enforced NetworkPolicies still require a dev window.

### Terraform state

All four roots use a partial S3 backend. Run `make backend-preview ENV=dev` to inspect the settings
offline. Missing `AWS_ACCOUNT_ID` and `AWS_REGION` appear as placeholders. The preview writes no
files. Local validation uses `init -backend=false`.

For the first approved deployment, the operator exports the expected `AWS_ACCOUNT_ID` and
`AWS_REGION`, checks that Terraform's `aws_region` matches, and authenticates the AWS CLI.
Run `bash scripts/bootstrap-terraform-backend.sh dev "$AWS_REGION" --execute` with AWS CLI and
`jq` available. Replace `dev` with the intended root. The script checks the session account and
only attempts bucket creation after a 404. Review access errors, unexpected regions, explicit KMS
keys or differing policies before retrying. It preserves conflicting local configuration.

The bucket uses versioning, public access blocking and a TLS-only policy. The generated
`infra/environments/<env>/backend.hcl` restricts the account, selects the AWS managed S3 KMS key
and enables [S3 lock files](https://developer.hashicorp.com/terraform/language/backend/s3).
The Terraform operator needs read/write access to the state, list access to its prefix and
read/write/delete access to the `.tflock` object. The ECR publisher has no state permissions.

Review the ignored file before running `make init ENV=dev` for a new deployment. For existing state,
back it up and review migration separately before using `-migrate-state`. Neither the bootstrap nor
`make clean` deletes local state or backups. HIGH-001 remains open until remote initialization and
locking have been verified in the account.

## Backup and recovery

Each MLflow pod initializes its backend in an init container before starting HTTP workers. A
PostgreSQL session advisory lock serializes this work across replicas; closing the dedicated connection
releases the lock on success or failure. Only an empty database is initialized. An existing database
must already have the schema expected by MLflow 3.18.0, otherwise startup fails and requires the explicit
backup/migration procedure below. Initialization also creates the default experiment before replicas
can race to create it. The bootstrap uses the pinned MLflow version's schema helpers.

The server runs one HTTP worker per pod, with at least two replicas. MLflow's internal job execution
is disabled because Argo owns pipeline execution. Dev, staging and kind reserve and limit each server
to 1536 MiB; production reserves and limits 2 GiB. These are initial budgets, not load-test results.
Namespace quotas include room for the configured replicas, their rolling replacement, PostgreSQL and
the artifact gateway. HPA capacity still depends on available nodes and namespace quotas. Probe timeouts
are five seconds; the startup window remains five minutes. Raising the timeout does not handle OOMs.

The server image and locked client both use MLflow 3.18.0. Before upgrading an existing database,
take and verify a backup, then run `mlflow db upgrade` with the existing backend URI during a planned
maintenance window. No live database migration is performed by these repository changes. Follow the
[MLflow migration guide](https://mlflow.org/docs/latest/self-hosting/migration/).

New experiments use the MLflow artifact proxy. Existing experiments retain their stored artifact
locations; review their client access and migration separately. The server permits the rendered internal
Service names and localhost. Add any intended ingress hostname explicitly to
`MLFLOW_SERVER_ALLOWED_HOSTS` before exposing it; do not disable the security middleware.

The CronJob uses `mlops-platform` with PostgreSQL 15 client tools and boto3. The rendered host is the
actual `<env>-mlflow-postgresql` Service. The job runs without root, drops capabilities and uses a temporary
writable volume. Dumps have unique keys and SHA-256 metadata; restore verifies the downloaded content.

```bash
make backup-mlflow ENV=dev
make restore-mlflow ENV=dev BACKUP_KEY=mlflow-backups/<dump>.dump RESTORE_DATABASE=recovery_check
```

Create an empty recovery database first. Restore refuses the source database, connection-string targets,
nonempty databases and corrupt backups. It never switches the running MLflow backend automatically.
The custom backup prefix must remain inside the IAM-permitted `mlflow-backups/` path.

## Verification boundary

GitHub Actions kind tests validate data, train/register, enforce the promotion gate, restore PostgreSQL,
install Flux/Litmus, run pod deletion and stop a second workflow using Argo `Stop`. They retain logs,
workflows and Litmus results for 14 days. `Terminate` and a failed Argo controller can bypass exit handlers;
the runbook's manual recovery procedure still applies. Kind tests run only in GitHub Actions.
The job pins kind 0.33.0 and the Kubernetes 1.37.0 node digest from the
[official kind release](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0), matching the EKS
version in Terraform and satisfying the Flux controller and stable admission-policy API requirements.

Local checks cover manifests, policy configuration and failure behavior with doubles. A temporary
MLflow 3.17.1 HTTP server with SQLite and local artifact storage also passed the Chaos canary round trip
and allowed/denied hostname checks. Dependency installation from the corrected lock passed its
compatibility check. These checks do not prove
CNI enforcement, IAM access, EBS recovery, GPU rescheduling or EKS availability. The zone preflight rejects
PVC-backed target workloads and insufficient aggregate CPU/memory/GPU capacity; it does not solve
stateful HA or prove per-pod affinity/taint feasibility. PostgreSQL and the dev/staging artifact gateway
still need a cross-zone recovery strategy.
