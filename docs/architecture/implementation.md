# E2E-EKS-GitOps: Implementation Overview

[← Documentation index](../README.md)

> **Project**: End-to-End MLOps Platform on Amazon EKS  
> **Author**: Jose Julian Mosquera  
> **License**: MIT  
> **Status**: Active development (Phase 2) — training, backup/restore and Chaos validated on kind in CI; serving on kind and first AWS deployment pending
> **Last updated**: 2026-11-12

---

## 1. Project Purpose

End-to-end MLOps platform that enables ML workflows from **training to production** with monitoring, running on **Amazon EKS** and managed via **GitOps** (ArgoCD + Flux v2).

**Core Workflow:**

```
Train Model → Register in MLflow → Deploy to KServe → Monitor with Evidently + Grafana
```

See the [basic Mermaid flows](flows.md) for architecture, training, model rollout, inference and CI/CD.

**Key Goals:**

- Reusable Terraform infrastructure modules (VPC, EKS, S3, ECR, Glue)
- Local ML platform for development (no cloud required)
- Full AWS deployment for staging/production
- Automated CI/CD with multi-environment promotion
- Security-first design (mTLS, OPA/Gatekeeper, IRSA)

---

## 2. Technology Stack

### Infrastructure & Cloud

| Component    | Technology              | Purpose                     |
| ------------ | ----------------------- | --------------------------- |
| Orchestrator | Amazon EKS 1.37 (minimum 1.35, AL2023 nodes) | Kubernetes cluster |
| IaC          | Terraform (>=1.11)       | Infrastructure provisioning |
| Network      | VPC + NAT Gateway + ALB | Networking & ingress        |
| Storage      | S3 + EBS CSI            | Data & model artifacts      |
| Registry     | ECR                     | Docker images               |
| Catalog      | AWS Glue                | Data catalog & crawlers     |
| Encryption   | AWS KMS                 | At-rest encryption          |

### MLOps Platform

| Component           | Technology                  | Purpose                        |
| ------------------- | --------------------------- | ------------------------------ |
| Experiment Tracking | MLflow 3.17.2 (client = server)         | Model registry (aliases) & experiments |
| Orchestration       | Argo Workflows v4.0.13                  | Training pipeline (split → train → evaluate → register) |
| Pipelines UI/SDK    | Kubeflow Pipelines 2.17.2 (optional)    | Notebook-style pipelines        |
| Model Serving       | KServe v0.21.0 (Standard mode)          | Serves `@champion` with `step serve` |
| Monitoring          | Prometheus + Grafana                    | Metrics & dashboards            |
| Drift Detection     | Evidently 0.7 (`monitoring` extra)      | Data drift detection            |
| Data Validation     | Great Expectations 1.x (`validation` extra) | Data quality validation     |
| ML Framework        | scikit-learn (>=1.4.2)                    | Model training                  |
| Container image     | `mlops-platform` (one image, all steps) | Runs every pipeline step        |

### GitOps & Security

| Component          | Technology                | Purpose                 |
| ------------------ | ------------------------- | ----------------------- |
| GitOps Controllers | Flux v2 + ArgoCD          | Declarative deployments |
| Service Mesh       | Istio                     | mTLS between services   |
| Policy Enforcement | Gatekeeper / OPA          | Pod Security Standards  |
| Secret Management  | External Secrets Operator | Secure secret injection |
| Notifications      | ArgoCD Notifications      | Slack alerts            |

### CI/CD

| Provider                       | Status                                                         |
| ------------------------------ | -------------------------------------------------------------- |
| GitHub Actions                 | ✅ Only active provider                                        |
| GitLab CI, CircleCI, Jenkins   | Inactive; kept in [`ci-cd/future/`](../../ci-cd/future/README.md) |

### Development

| Component       | Technology                 |
| --------------- | -------------------------- |
| Language        | Python (>=3.11,<3.15; ML CI uses 3.14)       |
| Package Manager | Poetry                     |
| CLI Framework   | Click                      |
| Testing         | pytest + Hypothesis        |
| Linting         | black, flake8, isort, mypy |
| Pre-commit      | detect-secrets             |

---

## 3. Repository Structure

```
E2E-EKS-GitOps/
├── infra/                          # Terraform infrastructure
│   ├── modules/                    # Reusable modules
│   │   ├── vpc/                    # VPC, subnets, NAT gateway
│   │   ├── eks/                    # EKS cluster, node groups, IRSA
│   │   ├── s3/                     # S3 buckets with lifecycle policies
│   │   ├── ecr/                    # ECR repositories with scanning
│   │   ├── glue/                   # Glue catalog, crawlers, data quality
│   │   ├── workload-identity/      # Workload IRSA roles
│   │   └── ecr-publisher/          # GitHub OIDC publisher role
│   └── environments/               # Per-environment configs
│       ├── dev/                    # Dev environment (S3 backend to configure)
│       ├── staging/                # Staging environment
│       ├── prod/                   # Production environment
│       └── account/                # Shared account security baseline
│
├── k8s/                            # Raw Kubernetes manifests
│   ├── mlops-stack/                # Operational overlays
│   │   ├── mlflow/                 # MLflow deployment (Kustomize)
│   │   ├── kserve/                 # KServe deployment
│   │   ├── monitoring/             # Prometheus + Grafana
│   │   ├── secrets/                # External Secrets configs
│   │   ├── argo-workflows/         # A/B testing workflows
│   │   ├── kubeflow-README.md      # Kubeflow setup guide (uses Helm chart)
│   │   └── seldon-README.md        # Seldon alternative reference
│   └── security/                   # Security overlays
│       ├── istio/                  # mTLS policies
│       └── gatekeeper/             # OPA constraints
│
├── gitops/                         # GitOps source of truth
│   ├── infrastructure/             # Flux-managed cluster infra
│   │   ├── addons/                 # EKS addons (ALB, EBS CSI, Autoscaler)
│   │   ├── clusters/               # Per-cluster bootstrap
│   │   ├── controllers/            # Flux + ArgoCD controllers
│   │   ├── networking/             # Ingress, Istio, Network Policies
│   │   ├── security/               # RBAC, IRSA, Pod Security
│   │   └── sources/                # Git and Helm repositories
│   ├── applications/               # ArgoCD-managed applications
│   │   ├── apps/                   # App bases (mlflow, kubeflow, kserve, monitoring, gpu-operator)
│   │   ├── environments/           # Environment configuration
│   │   └── projects/               # ArgoCD projects + ApplicationSet
│   ├── charts/                     # Helm charts
│   │   ├── mlflow/
│   │   ├── kserve/
│   │   ├── kubeflow-pipelines/
│   │   └── monitoring-stack/
│   ├── scripts/                    # Automation scripts
│   │   ├── install-gitops-controllers.sh
│   │   ├── package-helm-charts.sh  # Helm chart packaging
│   │   ├── promotion/              # Environment promotion (promote.py, notifications.py)
│   │   └── validation/             # Validation utilities
│   └── tests/                      # Property and regression tests
│
├── ml-platform/                    # ML code and pipelines
│   ├── src/                        # Source code
│   │   ├── cli.py                  # Click CLI entry point
│   │   ├── main.py                 # Application entry point
│   │   ├── data/                   # Data loader, validator, feature engineering
│   │   ├── models/                 # Base model, classification, regression
│   │   ├── pipelines/              # Training pipeline, inference pipeline
│   │   ├── monitoring/             # Drift detector, metrics exporter, monitoring service
│   │   └── utils/                  # Logging, config manager
│   ├── tests/                      # Unit tests (test_cli, test_data, test_models, test_integration)
│   ├── pyproject.toml              # Poetry + setuptools dependencies
│   └── Dockerfile.monitoring       # Monitoring service Docker image
│
├── ci-cd/
│   └── future/                     # Inactive GitLab CI, CircleCI and Jenkins configs
│
├── scripts/                        # Automation scripts
│   ├── bootstrap-terraform-backend.sh  # S3 state bucket with lock files
│   └── setup-mlops-stack.sh        # MLOps tools installer
│
├── docs/                           # Documentation
│   ├── README.md                   # Documentation hub
│   ├── architecture/               # Implementation overview
│   ├── project/                    # Backlog and critical findings
│   ├── reports/                    # Historical validation reports
│   ├── proposals/                  # Proposed future work
│   ├── quick-start-guide.md
│   ├── ml-platform-guide.md
│   ├── model-monitoring-guide.md
│   └── security-best-practices.md
│
├── .github/workflows/             # GitHub Actions (only active CI/CD)
│   ├── ci.yml                      # CI pipeline (Terraform, K8s, Python, Helm, Security)
│   ├── ml-platform-image.yml       # Build and test the platform images
│   ├── e2e-kind.yml                # Training, backup/restore and Chaos on kind
│   ├── terraform-plan.yml          # Manual initial AWS plan through OIDC
│   ├── publish-ecr.yml             # Manual image publication to ECR through OIDC
│   └── environment-promotion.yml   # Dev → Staging → Production promotion
│
├── Makefile                        # Main automation interface
├── README.md / README.es.md        # Main documentation
└── LICENSE                         # MIT License
```

---

## 4. Key Components

### 4.1 Infrastructure (Terraform)

**Modules** (reusable & tested with Go tests):

- **VPC**: Public/private subnets, NAT gateway, route tables
- **EKS**: Control plane, managed node groups, OIDC provider, IRSA roles
- **S3**: Raw data, curated data, model artifacts buckets with lifecycle policies (IA → Glacier)
- **ECR**: Trainer (`mlops-platform` image), inference, feature-transformer and mlflow-server repos with vulnerability scanning (tags immutable in all environments)
- **Glue**: Data catalogs, crawlers (scheduled daily), data quality rulesets

#### Environments

| Environment | Terraform root / Make `ENV` | Application overlay | Configured Git branch |
|---|---|---|---|
| Development | `infra/environments/dev` / `dev` | `dev` | `develop` |
| Staging | `infra/environments/staging` / `staging` | `staging` | `staging` |
| Production | `infra/environments/prod` / `prod` | `production` | `main` |
| Account baseline | `infra/environments/account` / `account` | Not an application environment | Not applicable |

All four roots declare an unconfigured S3 backend. Activation uses an ignored `backend.hcl`;
remote state is still pending (HIGH-001). The account baseline holds shared security services and
is applied separately from environment infrastructure. The configured `develop` branch was absent
in the recorded audit (#84); check branch availability before bootstrap.

Environment examples and defaults differ: staging/prod variable defaults still need sizing corrections
(#92). A directory named `prod` does not establish production readiness.
See the [runtime contract](platform-runtime-config.md) for backend activation and configuration.

**Key dev `main.tf` resources**:

- KMS key for encryption
- VPC module with configurable subnet counts
- EKS module with optional GPU node groups
- S3 buckets with lifecycle transitions
- ECR repos with scan-on-push
- Glue databases, crawlers, and data quality rules

### 4.2 ML Platform (Python)

**CLI Commands** (`poetry run python -m src.cli`, also exposed as `mlops-train`):

- `train <data_path>`: End-to-end training with MLflow tracking
- `inference <data_path>`: Single/batch inference with health checks
- `validate <data_path>`: Data validation with Great Expectations
- `create-sample <output_path>`: Generate synthetic data

The recommended local walkthrough uses the same `step` commands as Argo. The older `train`,
`inference`, and `validate` commands wrap separate Python classes; see their limitations in the
[ML guide](../ml-platform-guide.md) before using them.

**Training Pipeline** (Python classes):

1. Load data (CSV/Parquet/JSON from local or S3)
2. Validate data quality (Great Expectations suite)
3. Feature engineering (numeric/categorical preprocessing, feature selection)
4. Split data (train/val/test with stratification)
5. Train model (classification: RandomForest/XGBoost, regression: RandomForest)
6. Evaluate on test set
7. Save artifacts (model, feature pipeline, config) to MLflow

**Models**:

- `BaseModel`: Abstract class with MLflow integration, joblib serialization
- `ClassificationModel`: Binary/multiclass classification
- `RegressionModel`: Regression with cross-validation support

**Pipeline steps** (`python -m src.cli step ...`, `src/pipelines/steps.py`): what each Argo task runs.

| Step | Does | Argo outputs |
| ---- | ---- | ------------ |
| `split` | Train/test split of raw data before any fitting (no leakage) | `features-path`, `test-data-path` |
| `train` | Preprocessing + model as one sklearn `Pipeline`, logged to MLflow with signature | `model-uri`, `run-id` |
| `evaluate` | Held-out metrics; approves only if `>= min-score` and beats `@champion` by `min-improvement` | `model-approved`, `evaluation-metrics` |
| `register` | Registers the version and moves the `@champion` alias | `model-version` |

Data is read and written through URIs (local or `s3://`), so the same code runs locally, on kind with an S3-compatible
gateway (Versity Gateway) and on EKS with IRSA. ROC AUC is computed from probabilities (one-vs-rest for multiclass).

**Container image** (`ml-platform/Dockerfile`): `builder` installs only the core dependencies from
`poetry.lock`; `test` adds all extras and runs pytest; `runtime` is non-root (UID 8737) and works with a
read-only root filesystem. Optional dependencies are extras (`validation`, `monitoring`, `features`; `dev`
installs all of them plus tooling) and heavy modules are imported lazily.

**Data Layer**:

- `DataLoader`: CSV/Parquet/JSON loading, S3 integration, synthetic data generation
- `DataValidator`: Great Expectations suites, validation reports
- `FeatureEngineer`: Preprocessing pipelines, feature selection (k-best, RFE)

### 4.3 Kubernetes Stack

**Namespaces**:

- `mlflow`: MLflow tracking server + PostgreSQL + Versity Gateway (S3-compatible artifacts in kind, dev and staging; prod uses S3). The gateway resources keep their `mlflow-minio` names (backlog #57). Runs the project's own `mlflow-server` image (MLflow 3.17.2 + psycopg2 + boto3; the official image has neither driver); init containers derive hosts from the backend URI / S3 endpoint, so they work with any overlay prefix
- `kubeflow`: Kubeflow Pipelines API manifests in `gitops/applications/apps/kubeflow/`; this base does not include a UI Deployment
- `kserve`: KServe v0.21.0 in `Standard` mode, installed by Flux HelmReleases from `gitops/applications/apps/kserve/` after the cert-manager addon (`MLOPS_TOOLS=kserve make mlops-install` runs the same steps). Predictors run `step serve` from the `mlops-platform` image
- `models`: InferenceServices declared in Git (`gitops/applications/apps/model-serving/`, ArgoCD app `model-serving-<env>`). `model-deployment-template` rolls out the version behind `@champion`, verifies it and rolls back on failure; see the [KServe guide](../../k8s/mlops-stack/kserve/README.md#deploy-a-new-version)
- `monitoring`: Prometheus + Grafana + Alertmanager
- `ml-monitoring`: Evidently service and drift detection jobs from the monitoring application
- `argo-workflows`: Argo Workflows v4.0.13 (`--auth-mode=client`, emissary executor, CRDs applied server-side); training template on the `mlops-platform` image; per-environment step settings via optional `ml-step-env` ConfigMap / `ml-step-credentials` Secret
- `feast`: Feature store server with Redis online store
- `external-secrets`: External Secrets Operator for AWS Secrets Manager
- `istio-system`: Istio service mesh (mTLS policies in `gitops/applications/apps/istio/`)
- `gatekeeper-system`: namespace declared for Gatekeeper constraints; the controller installation is missing (#79)
- `argocd`: ArgoCD controllers, applications and Notifications

**Security**:

- Istio strict mTLS policies defined for inter-service communication and managed via ArgoCD (`gitops/applications/apps/istio/`)
- Gatekeeper constraints declared via ArgoCD (`gitops/applications/apps/gatekeeper/`); enforcement requires the missing controller (#79)
- Network Policies limiting inter-namespace traffic (`mlflow/network-policy.yaml`, `kserve/network-policy.yaml`, `model-serving/network-policy.yaml`)
- External Secrets Operator for AWS Secrets Manager integration (deployed via `gitops/applications/apps/external-secrets/`)
- IRSA roles for least-privilege pod access to AWS services

**IRSA Roles** (Terraform `workload-identity` module, one role per workload; trust and access are verified after the first apply, backlog #50):

- `mlops-{env}-mlflow`: MLflow artifact bucket
- `mlops-{env}-argo`: pipeline steps, through the `argo-workflow` service account
- `mlops-{env}-secrets`: External Secrets reads for MLflow
- `mlops-{env}-backup`: MLflow database backups
- Predictors have no IRSA role: they resolve `@champion` in the MLflow registry and download the model through the URLs MLflow signs for the artifact store

### 4.4 GitOps Architecture

**Flux v2** manages:

- Cluster infrastructure (addons, controllers)
- Networking (Istio, ingress)
- Security (RBAC, Pod Security Standards)
- Sources (Git repos, Helm repositories)

**ArgoCD** manages:

- MLOps applications (MLflow, Kubeflow, KServe, Monitoring, Argo Workflows, Feast)
- Security and platform applications (External Secrets, Gatekeeper, Istio)
- ApplicationSet for multi-environment deployments (single source of application generation)
- Projects with RBAC
- Notifications to Slack (`mlops-deployments`, `mlops-alerts` channels)

The ApplicationSet is the canonical way to generate applications: 11 apps across three environments.
This table describes intended ownership. EBS CSI is currently declared by both Terraform and Flux (#67);
Namespaces and MLflow NetworkPolicies also overlap between Flux and ArgoCD (#90). Resolve those conflicts
before the first deployment. Registering cluster destinations and limiting application scope remain open (#86).

**Platform configuration** (`gitops/platform/`): the AWS account and region are never written in manifests.
Overlays use the placeholders `AWS_ACCOUNT_ID` / `AWS_REGION` and resolve them with Kustomize `replacements`
from a `platform-config` ConfigMap generated from `gitops/platform/aws.env` (gitignored; `aws.env.example` is
committed; the ConfigMap is `local-config` and never deployed). Base manifests reference neutral image names
(`mlops-platform`, `mlflow-server`) that each overlay maps to ECR `mlops-<env>-<repo>`. Migrated: argo-workflows,
mlflow and model-serving. The `platform-kustomize` config-management plugin is implemented and reads
`platform-aws-config`; configure it for the installation and verify actual ArgoCD rendering/sync (#48).
Other application AWS contracts remain open (#49). See [platform configuration](../../gitops/platform/README.md).

**Environment Promotion**:

- Automated via GitHub Actions (`environment-promotion.yml`)
- `develop` branch → auto PR to `staging`
- `staging` branch → auto PR to `main` (production)
- Configure branch protection and review requirements before merging to production
- Promotion script: `gitops/scripts/promotion/promote.py`

### 4.5 Monitoring & Observability

The resources below are declared in Git. MLflow and monitoring currently reference Prometheus Operator
CRDs without installing that operator (#88), so their first sync is blocked until that contract is resolved.

**Metrics & Alerting**:

- Prometheus scraping cluster and application metrics
- Grafana dashboards (cost estimation, MLflow, KServe, model metrics, ML monitoring)
- Alertmanager configured with Slack integration (`gitops/applications/apps/monitoring/base/alertmanager-config.yaml`)
- PrometheusRule alerts for: MLflow down/high latency, PostgreSQL down/high connections, KServe high error rate, model drift detected
- ArgoCD Notifications Controller for sync events to Slack (`mlops-deployments`, `mlops-alerts` channels)
- Cost monitoring dashboard (Grafana-based estimates; real exporter pending — see Pending Items)

**Drift Detection** (`ml-platform/src/monitoring/`):

- `drift_detector.py`: Evidently-based data drift detection
- `model_monitor.py`: Model performance monitoring
- `monitoring_service.py`: HTTP service with `/health`, `/metrics`, `/drift/check` and `/monitoring/run`
- `metrics_exporter.py`: Prometheus metrics exporter
- `run_drift_check.py`: Standalone drift check script
- Kubernetes CronJob for scheduled drift checks (`gitops/applications/apps/monitoring/base/drift-cronjob.yaml`)
- Compares production data against reference dataset
- Containerized via `Dockerfile.monitoring`

**Health Checks**:

- All deployments have Kubernetes readiness/liveness probes
- Inference pipeline includes health check endpoint
- Monitoring service has HTTP health endpoint (`/health`)
- MLflow PostgreSQL has backup/restore CronJobs (`backup-cronjob.yaml`, `restore` via Makefile target)

### 4.6 Model comparison and rollout

The maintained path evaluates a candidate against `@champion` on held-out data, registers it only after
approval, and updates the existing InferenceService. The deployment workflow checks the served version
and prediction parity; failure restores the previous alias and verifies rollback.
See the [rollout diagram](flows.md#despliegue-y-rollback-del-modelo) and
[KServe guide](../../k8s/mlops-stack/kserve/README.md).

The A/B examples under `k8s/mlops-stack/argo-workflows/examples/` are legacy references that create their
own InferenceServices (#69). They are outside the maintained serving path and do not establish automated
traffic splitting, statistical promotion, or production validation.

---

## 5. CI/CD Pipelines

### GitHub Actions CI (`ci.yml`)

Triggered on push to `main`, `develop`, or `staging`, pull requests to `main` or `staging`, and
manual dispatch. Unlike image/E2E workflows, this workflow has no path filters.

| Job | Scope |
|---|---|
| `terraform-validate` | Format check, backend-free init and validate for dev, staging, prod and account; no AWS credentials |
| `terraform-test` | VPC/S3 Terratest; manual dispatch with `run_aws_tests: true` only; requires AWS and can create resources |
| `k8s-validate` | Render canonical overlays, check AppProject permissions and AWS replacements, run GitOps tests excluding integration |
| `ml-platform-test` | pytest, flake8 and Black using the ML Poetry environment |
| `security-scan` | SARIF report plus blocking Trivy vulnerability and infrastructure misconfiguration gates |
| `helm-lint` | Build chart dependencies, lint and render charts |
| `mlops-validate` | Syntax check of the stack setup script |

See the [contribution guide](../contributing.md) for matching local checks. Rendering does not prove
that required CRDs, storage classes or network permissions exist in a live cluster.

### ML Platform Image (`ml-platform-image.yml`)

- Runs the Dockerfile `test` stage (full pytest suite inside the image) on PRs touching `ml-platform/`
- On `main` / `ml-platform-v*` tags publishes the `runtime` stage to GHCR, `linux/amd64` only, `sha-` tags

### E2E on kind (`e2e-kind.yml`, GitHub Actions only)

- Builds `mlops-platform` and `mlflow-server`, creates kind, loads the images under their ECR names
- `scripts/e2e/kind-smoke.sh`: deploys Argo + MLflow (PostgreSQL, Versity Gateway), seeds data, runs the
  training template twice and asserts that the first model is registered as `@champion` and that a
  candidate that does not beat it is blocked
- `scripts/e2e/kind-backup.sh`: backs up PostgreSQL and restores it into a separate empty database
- `scripts/e2e/kind-chaos.sh`: installs Flux and Litmus, checks RBAC and admission denials, requires a
  `Pass` verdict for pod-delete, and verifies cleanup after stopping a second workflow
- Kind v0.33.0 with a Kubernetes 1.37.0 node, matching the EKS version
- `scripts/e2e/kind-serve.sh`: verifies the first served version, promotion and rejection with rollback;
  a green rerun is still pending in the [recorded status](../project/backlog.md) (#52)
- Retains `chaos-kind-evidence` and `serving-kind-evidence` artifacts for 14 days when produced

### Environment Promotion (`environment-promotion.yml`)

- Validates YAML syntax and GitOps checkpoints
- Runs property-based tests (Hypothesis)
- Creates or reuses a pull request between the validated source and target branches
- Production review is enforced through repository branch protection, which must be configured separately

---

## 6. Development Workflow

### Local Development (No Cloud)

Follow the [local quick start](../quick-start-guide.md) for a complete sample-data → training →
evaluation → registry → prediction walkthrough. Use the [step reference](../../ml-platform/README.md)
for the CLI contract and [ML guide](../ml-platform-guide.md) for configuration and Python APIs.
No local cluster is required. CI runs the integration cluster on a GitHub Actions runner.

### AWS Deployment

Begin with the [backlog](../project/backlog.md) and [initial Terraform plan](../terraform-ci.md).
The [runtime contract](platform-runtime-config.md) defines state, IAM, image publishing, secrets,
backup and recovery. The [GitOps setup guide](../../gitops/SETUP.md) explains bootstrap order,
prerequisites and diagnostics. These steps require resolving the documented first-deployment blockers;
they are not an already validated AWS installation procedure.

`make quickstart-dev` invokes Terraform apply and installs workloads. The `mlops-install`,
`mlops-core`, `mlops-full` and `mlops-uninstall` targets write to the current cluster. Use them only as deliberate deployment operations after reviewing the target context
and configuration; they are not local validation commands.

---

## 7. Testing Strategy

### Infrastructure Tests

- **Go tests** (Terratest): VPC, EKS, S3, ECR, Glue modules
- **Terraform validation**: `make test-terraform-plan` is an alias for backend-free init/validate; it does not produce a plan. The manual initial-plan workflow uses AWS discovery reads

### ML Platform Tests

- **Unit tests**: Data loading, model training, feature engineering
- **ML integration tests**: Python pipeline tests in `ml-platform/tests/`; the cluster integration flow lives in the E2E workflow
- **Property-based tests**: Hypothesis for GitOps controller health

- **Container tests**: the Dockerfile `test` stage runs the whole suite in the production image environment; `tests/test_steps.py` also passes with core dependencies only

### End-to-end (kind)

- `e2e-kind.yml`: Argo Workflows + MLflow + training pipeline with promotion gate, on every PR touching the ML path

### GitOps Tests

- Controller health & replica readiness
- Repository structure conventions
- MLflow ArgoCD deployment consistency
- Promotion pipeline correctness
- Infrastructure reconciliation
- Application deployment consistency across environments

### Security Tests

- Trivy vulnerability scanning (SARIF output)
- `detect-secrets` pre-commit hook
- `.secrets.baseline` for secret auditing

---

## 8. Configuration Management

### Terraform Variables (`infra/environments/<env>/terraform.tfvars.example`)

- `aws_region`, `vpc_cidr`
- `node_group_instance_types`, `node_group_desired/max/min_size`
- `enable_gpu_node_group`, `gpu_node_group_*`
- `kubernetes_version`

### ML Platform Config

The Argo `step` commands use CLI options and MLflow/AWS environment variables. The separate
`ConfigManager` and `TrainingPipeline` APIs use different YAML schemas; they are not interchangeable.
See the [ML configuration guide](../ml-platform-guide.md#configuración) and the
[local walkthrough](../quick-start-guide.md) for the supported entry point and concrete examples.

### Platform Configuration (`gitops/platform/aws.env`)

- `AWS_ACCOUNT_ID`, `AWS_REGION`; created from `aws.env.example` with `make platform-config`, checked with
  `make validate-platform-config`. See `gitops/platform/README.md`.

### Makefile Variables

- `ENV`: dev/staging/prod
- `CI_PROVIDER`: github (other providers are inactive in `ci-cd/future/`)
- `MLOPS_TOOLS`: comma-separated list (mlflow,kubeflow,kserve,monitoring)
- `REGION`: declared in the Makefile but not passed to Terraform; set `aws_region` in environment variables/configuration and keep GitOps `AWS_REGION` aligned

---

## 9. Security Implementation

| Layer | Declared controls | Remaining verification or blocker |
|---|---|---|
| Encryption at rest | KMS, S3 default encryption, EKS secrets encryption | S3 upload policy rejects clients without an SSE header (#89) |
| Encryption in transit | Argo Workflows TLS, Istio policies | Mesh coverage and effective mTLS remain incomplete |
| Secrets | External Secrets Operator and AWS Secrets Manager references | Configure secrets and verify workload identity (#49/#50) |
| Admission | Gatekeeper constraints | Controller installation missing (#79) |
| Network | Private EKS endpoint, CNI network policy support, namespace policies | Node egress SG attachment (HIGH-003), ownership/selectors (#90), EKS enforcement (#59) |
| Access | Restricted ArgoCD AppProject and workload IRSA roles | Effective permissions in EKS (CRIT-004, #50) |
| Supply chain | Pinned images, ECR scanning, detect-secrets and blocking Trivy CI gates | Shared registry scanning ownership (#93), action SHA pinning |

These are code and manifest properties, not a statement of verified production security. The current
[critical/high findings](../project/critical.md) and [backlog](../project/backlog.md) supersede historical
audit conclusions. CI lint/test and Trivy gates fail the pipeline; the old soft-failure finding
HIGH-013 is corrected. Prior findings and remediation evidence remain in
[implementation history](../reports/implementation-history.md) and the
[repository audit](../reports/repository-audit.md).

---

## 10. Documentation Index

The [documentation hub](../README.md) groups setup, operation, development, proposals and reports.

## 11. Known Limitations & Pending Items

The [backlog](../project/backlog.md) is the canonical status and priority list.
[Critical and high findings](../project/critical.md) contain the security details;
[implementation history](../reports/implementation-history.md) preserves past validation evidence.
Implemented manifests do not establish that the first AWS deployment is validated.

## 12. Key Architectural Decisions

1. **Local-first development**: The `ml-platform/` works entirely locally with Poetry, no AWS required for ML experimentation.
2. **Modular Terraform**: Each AWS service has its own module with Go tests, enabling reuse across projects.
3. **Dual GitOps controllers**: Flux manages infrastructure (cluster-level), ArgoCD manages applications (app-level) — separation of concerns.
4. **Kustomize + Helm**: Raw K8s manifests use Kustomize for overlays; packaged apps use Helm charts in `gitops/charts/`.
5. **skops for registered models**: pipeline steps log models to MLflow with `skops` and trust only scikit-learn's tree type, so loading a model does not execute arbitrary pickled code. The local `train` command still writes `joblib` files.
6. **Poetry for Python**: Dependency management uses Poetry (with pip fallback support via `pyproject.toml` setuptools backend).
7. **Single CI provider**: only GitHub Actions is maintained and validated. GitLab CI, CircleCI, and Jenkins configurations are inactive in `ci-cd/future/` ([decision record](../../ci-cd/future/README.md)).
8. **One image for all pipeline steps and serving**: steps and the model server share dependencies and code; one image avoids version skew between training, evaluation and inference and keeps CI to one build (`linux/amd64`, EKS nodes are x86).
9. **Preprocessing travels with the model**: training logs a single sklearn `Pipeline`, so serving receives raw features and there is no training/serving skew.
10. **Promotion through the registry**: the `@champion` alias is the contract between training and serving; a candidate must beat it on the same held-out data. Git declares what is served, the alias decides which version, and a rollback moves the alias back.
11. **No account/region in manifests**: placeholders + Kustomize `replacements` from `gitops/platform/aws.env` (gitignored).

---

_Checked against repository code and recorded status on 2026-11-12. This documentation review did not run an AWS deployment or a new E2E workflow._
