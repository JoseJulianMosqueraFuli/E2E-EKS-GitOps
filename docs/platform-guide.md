# Full platform guide

Architecture, components, setup, command reference, delivery workflows, and operating estimates for the EKS MLOps platform.

[Brief overview](../README.md) · [Documentation index](README.md) · [Español](platform-guide.es.md)

The repository contains a reference implementation under active development. The
[backlog](project/backlog.md) records the evidence: training, evaluation, registration, PostgreSQL
backup/restore, and Chaos passed in kind; model serving still needs a successful rerun (#52).
The first full AWS deployment is pending, with known bootstrap blockers (#84–#91).

| Your goal | Start with | Result |
|---|---|---|
| Check a change | [GitHub Actions](#start-here-github-actions) | CI results without creating AWS infrastructure |
| Train a model locally | [Python development](#option-a-python-development-optional-no-local-cluster) | Local data, model artifacts and predictions |
| Prepare an AWS environment | [AWS deployment preparation](#option-b-aws-deployment-preparation) | Reviewed configuration and an explicit deployment plan |

## Table of Contents

- [What is this?](#what-is-this)
- [What you get](#what-you-get)
- [Prerequisites](#prerequisites)
- [Key Dependencies](#key-dependencies)
- [Quick Start](#quick-start)
- [Project Structure](#project-structure)
- [Usage](#usage)
- [Documentation](#documentation)
- [Deployment Time & Cost Estimates](#deployment-time--cost-estimates)
- [Resilience and Chaos Engineering](#resilience-and-chaos-engineering)
- [Contributing](#contributing)
- [License](#license)

## What is this?

The platform connects the following stages of the ML lifecycle on Kubernetes:

```
┌──────────────────────────────────────────────────────────────────────┐
│                         Your ML Workflow                             │
├──────────────────────────────────────────────────────────────────────┤
│                                                                      │
│   Train Model ──► Register in MLflow ──► Deploy to KServe ──► Monitor│
│        │                  │                    │                │    │
│        ▼                  ▼                    ▼                ▼    │
│   ┌─────────┐      ┌───────────┐       ┌───────────┐    ┌─────────┐  │
│   │  Argo   │      │  MLflow   │       │  KServe   │    │ Grafana │  │
│   │Workflows│      │  Registry │       │  Serving  │    │Evidently│  │
│   └─────────┘      └───────────┘       └───────────┘    └─────────┘  │
│                                                                      │
├──────────────────────────────────────────────────────────────────────┤
│                    Amazon EKS (Terraform)                            │
│         VPC │ EKS │ S3 │ ECR │ Glue │ KMS │ IAM                      │
└──────────────────────────────────────────────────────────────────────┘
```

## What you get

| Component                | Purpose                                              |
| ------------------------ | ---------------------------------------------------- |
| **Terraform modules**    | VPC, EKS, S3, ECR, Glue, workload IAM and ECR publishing roles |
| **ML Platform**          | Ready-to-use models, training pipelines, CLI         |
| **`mlops-platform` image** | One container image for every pipeline step (`step split/train/evaluate/register`) and for the model server (`step serve`) |
| **Argo Workflows v4**    | Training pipeline with a promotion gate against the `@champion` model |
| **MLflow 3.18.0**        | Track experiments, model registry with aliases (own server image with PostgreSQL + S3 drivers) |
| **Kubeflow Pipelines**   | Optional pipeline UI/SDK (KFP 2.17.2)                |
| **KServe 0.21**          | Serve the `@champion` model declared in Git (Standard mode, no Knative); deployments roll out the alias and roll back on failure |
| **Prometheus + Grafana** | Metrics, dashboards, and cost monitoring             |
| **Evidently**            | Detect data drift automatically                      |
| **Optional NVIDIA GPU**  | GPU node groups + GPU Operator for CUDA workloads    |
| **Istio mTLS**           | mTLS policies; remaining coverage gaps are tracked in the backlog         |
| **Gatekeeper/OPA**       | Admission policies declared; controller installation is pending (#79) |
| **Multi-environment**    | Dev, staging, prod configs                           |
| **CI/CD**                | GitHub Actions; inactive GitLab, CircleCI, and Jenkins configs in `ci-cd/future/` |
| **E2E test**             | Training, registry, PostgreSQL backup/restore, Litmus Chaos and serving checks on kind, in GitHub Actions only; see the status above |
| **AI agent rules**       | Shared instructions in `AGENTS.md` and `.agents/`; minimal entry points for each tool |

The intended ownership is Terraform → AWS resources, Flux → cluster infrastructure, and
ArgoCD → applications. Application bases and environment overlays are the source of truth.
Duplicate EBS CSI ownership (#67), Namespaces and NetworkPolicies (#90) still need correction;
the layer boundaries describe the intended design, not proof that every resource already follows it.

## Prerequisites

| Task | Requirements |
|---|---|
| Inspect the project and run CI | GitHub access; tools are installed on the hosted runner |
| Generate an initial AWS plan | GitHub environment, AWS OIDC planning role, `AWS_PLAN_ROLE_ARN`, and `AWS_REGION`; see [Terraform CI](terraform-ci.md) |
| Work on Python code (optional) | Git, Python 3.11–3.14, and Poetry; install the component's dependencies |
| Operate an existing AWS environment | AWS CLI v2, an authorized AWS session, Terraform, kubectl, Kustomize, Helm, and Make on the execution host |
| Run infrastructure integration tests | Go matching the test modules and CI, plus AWS access; Terratest creates real resources |

Use the versions pinned in [CI](../.github/workflows/ci.yml), the Dockerfiles and lockfiles when
reproducing a check. The S3 backend procedure requires Terraform 1.11 or later for `use_lockfile`,
as declared in the environment roots. GitHub Actions uses OIDC; operator commands
need an authorized AWS CLI profile/session and network access to the EKS API.

## Key Dependencies

| Package            | Version  | Notes                                                    |
| ------------------ | -------- | -------------------------------------------------------- |
| MLflow             | 3.18.0   | Same version in the client (`poetry.lock`) and the server image |
| scikit-learn       | >= 1.4.2   | Model training (preprocessing + model saved as one pipeline) |
| pandas / pyarrow   | 2.x / >= 14 | CSV and Parquet, local paths or `s3://`               |
| Great Expectations | 1.x      | Optional extra `validation`                              |
| Evidently          | 0.7.x    | Optional extra `monitoring`                              |
| Feast              | 0.67.x   | Optional extra `features`                                |
| Argo Workflows     | v4.0.13  | Pipeline orchestration                                   |
| Kubeflow Pipelines | 2.17.2   | Optional                                                 |

These versions describe the committed configuration; the lockfile records exact Python resolutions.

> Full dependency list and extras in [`ml-platform/pyproject.toml`](../ml-platform/pyproject.toml). `poetry install -E dev` installs
> everything needed for the test suite; the container image installs only the core dependencies.

## Quick Start

### Start here: GitHub Actions

1. Open a pull request against a branch covered by [CI Pipeline](../.github/workflows/ci.yml).
   Its Terraform job checks dev, staging, prod and account without AWS credentials.
2. Run **Actions → E2E (kind) → Run workflow** to exercise training, evaluation, registration,
   backup/restore, Chaos and serving. Images and the temporary cluster run on the hosted runner.
   Inspect the job results and retained evidence; the existence of a check does not establish a pass.
3. When AWS planning is needed, follow [Terraform CI setup](terraform-ci.md) to configure the OIDC
   role and GitHub environment. Run **Terraform Initial Plan** from `main`, selecting `dev` first.
   It reads AWS discovery data and plans from empty temporary state; it does not deploy resources
   or compare an existing deployment with its remote state.

Image and E2E workflows have path filters. Documentation changes may not start them automatically;
use their manual trigger when an integration run is required. No local Kubernetes cluster is needed.

### Option A: Python development (optional, no local cluster)

With Git, a supported Python interpreter and Poetry installed:

```bash
git clone https://github.com/JoseJulianMosqueraFuli/E2E-EKS-GitOps.git
cd E2E-EKS-GitOps/ml-platform
poetry install -E dev
poetry run python -m src.cli --help
```

Follow the [local quick start](quick-start-guide.md) for sample data, local MLflow configuration,
step training, evaluation, registration and predictions using the complete pipeline stored in MLflow. It identifies
expected outputs so you can check the result without an AWS account. The
[ML component README](../ml-platform/README.md) explains dependency extras and container stages.

### Option B: AWS deployment preparation

The repository is not yet a verified one-command deployment. Resolve the blockers in the
[backlog](project/backlog.md) before the first apply; the [runtime contract](architecture/platform-runtime-config.md)
defines the sequence and the values exchanged between layers.

| Preparation | Reference / open work |
|---|---|
| Configure remote state, environment variables and capacity | HIGH-001, #92; [runtime contract](architecture/platform-runtime-config.md#bootstrap-sequence) |
| Review add-on compatibility, EBS CSI ownership and node egress | #66/#67, HIGH-003 |
| Supply account/region, IRSA roles, buckets and database/gateway secrets | #48–#51; [platform configuration](../gitops/platform/README.md) |
| Publish dev images to ECR through OIDC | #55/#91. Verify a first publication and [retry with immutable tags](architecture/platform-runtime-config.md#retrying-a-dev-ecr-publication) in dev. |
| Resolve branch, Ingress, cluster registration, storage, CRD, S3 and policy blockers | #84–#90; [GitOps setup](../gitops/SETUP.md) |

Account and region belong in the ignored `gitops/platform/aws.env`, generated from Terraform outputs;
Flux runtime values belong in the ignored `gitops/platform/flux.env`. Keep credentials and state out
of Git. One ArgoCD installation currently supplies one account/region to its applications.

Run `make backend-preview ENV=dev` to review the S3 backend offline.
The [activation procedure](architecture/platform-runtime-config.md#terraform-state) requires an
approved AWS session and the expected `AWS_ACCOUNT_ID` and `AWS_REGION`. The operator creates the
state bucket and reviews the generated `backend.hcl` before initializing a new deployment.

```bash
bash scripts/bootstrap-terraform-backend.sh dev "$AWS_REGION" --execute
make init ENV=dev
make plan ENV=dev
```

Check that Terraform's `aws_region` matches the intended region. Review any existing state and its
migration separately. Follow the [dev OIDC setup](architecture/platform-runtime-config.md#prepare-ecr-publication-through-oidc)
before publishing images. After an approved
apply, configure kubeconfig for the deployed cluster and follow the GitOps bootstrap sequence.
Install each application through its chosen owner; the convenience `mlops-*` targets below are not a
replacement for controller bootstrap or a reason to apply the same resource twice.

#### Dev test window

Dev runs in short windows. The foundation (KMS, S3, ECR and the publisher role) is created once and kept;
the cluster, the VPC and the Glue catalog are created and removed in each window through the `cluster_enabled`
variable ([decision](architecture/platform-runtime-config.md#decision-persistent-dev-foundation-2026-11-12)).
Run `make test-dev-window` to test ECR retries, Flux readiness and the window commands offline.
Use `make window-foundation window-up window-down EXECUTE=0` for a preview. The separate
`window-report` target always queries Terraform and AWS. Only the operator runs the live commands below.

```bash
make window-foundation EXECUTE=1   # once, before publishing the image
make window-up EXECUTE=1           # cluster, aws.env/flux.env from outputs and GitOps bootstrap
make window-down EXECUTE=1         # apps and PVCs, cluster and VPC, log group and leftover report
make window-report                 # read-only: what is still billing
```

Each phase is logged with a UTC timestamp, so the window can be measured. Use `make window-down`, not
`terraform destroy`: the latter also removes the foundation and needs the versioned buckets and ECR
repositories emptied first.

## Project Structure

Canonical application manifests live in `gitops/applications/apps/<app>/base/`, with environment
overlays under `overlays/{dev,staging,production}/`. Terraform uses `infra/environments/{dev,staging,prod}/`.
The [architecture reference](architecture/implementation.md) explains ownership across Terraform, Flux, and ArgoCD.

```
.
├── infra/                    # Terraform infrastructure
│   ├── modules/              # Reusable infrastructure and workload identity modules
│   └── environments/         # Account baseline + dev, staging, prod
├── k8s/                      # Kubernetes manifests (operational overlays)
│   ├── mlops-stack/          # MLflow, KServe, monitoring overlays
│   └── security/             # Istio mTLS, Gatekeeper policies
├── gitops/                   # GitOps source of truth (ArgoCD + Flux)
│   ├── applications/         # ArgoCD applications
│   │   ├── apps/             # mlflow, kubeflow, kserve, monitoring, gpu-operator
│   │   ├── environments/     # Environment configuration
│   │   └── projects/         # ArgoCD projects + ApplicationSet
│   ├── charts/               # Helm charts (mlflow, kserve, kubeflow-pipelines, monitoring-stack)
│   ├── infrastructure/       # Flux-managed cluster infrastructure
│   │   ├── addons/           # EKS addons (ALB, EBS CSI, Autoscaler)
│   │   ├── clusters/         # Per-cluster bootstrap configs
│   │   ├── controllers/      # Flux + ArgoCD controllers
│   │   ├── networking/       # Ingress, Istio, Network Policies
│   │   ├── security/         # RBAC, IRSA, Pod Security
│   │   └── sources/          # Git and Helm repository sources
│   ├── platform/             # AWS/Flux runtime configuration templates
│   ├── scripts/              # Automation (install, promote, validate)
│   └── tests/                # Property-based tests (Hypothesis)
├── ml-platform/              # ML code and pipelines
│   ├── src/                  # Models, data processing, CLI (incl. `step` commands)
│   ├── tests/                # Unit and integration tests
│   ├── Dockerfile            # `mlops-platform` image (builder / test / runtime stages)
│   ├── Dockerfile.mlflow-server  # MLflow server with PostgreSQL + S3 drivers
│   └── pyproject.toml        # Python packaging with optional extras
├── ci-cd/future/             # Inactive GitLab CI, CircleCI, and Jenkins configs
├── scripts/                  # Automation scripts
│   └── e2e/                  # kind smoke test (runs in GitHub Actions)
├── .github/workflows/        # CI, image build, E2E on kind, environment promotion
├── .agents/                  # AI agent rules and MCP servers (source of truth)
└── docs/                     # Documentation
    ├── architecture/         # Architecture overview
    ├── project/              # Backlog and critical findings
    ├── reports/              # Historical reports
    └── proposals/            # Proposed future work
```

## Usage

### Infrastructure

Run Make targets from the repository root. `ENV` defaults to `dev`; specify it explicitly for operations.

| Command                | Description            |
| ---------------------- | ---------------------- |
| `make validate-terraform ENV=dev` | Initialize without the backend and validate; no AWS credentials required |
| `make test-terraform-plan ENV=dev` | Compatibility alias for validation; does not generate a plan |
| `make backend-preview ENV=dev` | Preview the backend offline |
| `make init ENV=dev`    | Initialize Terraform with the reviewed `backend.hcl` |
| `make plan ENV=dev`    | Preview changes        |
| `make apply ENV=dev`   | Apply changes          |
| `make destroy ENV=dev` | Destroy infrastructure |

### MLOps Stack

These convenience targets call [setup-mlops-stack.sh](../scripts/setup-mlops-stack.sh) against the current
kubeconfig context. Installation mixes direct manifest application and Helm; it does not perform the
complete GitOps bootstrap. Some paths and waits use fixed dev or unprefixed names. Selecting `ENV`
does not select every application overlay, so inspect the script before using it for another environment.

| Command                | Description                 |
| ---------------------- | --------------------------- |
| `make mlops-core`      | Install MLflow + Monitoring |
| `make mlops-full`      | Install MLflow + Kubeflow + Monitoring |
| `make mlops-install MLOPS_TOOLS=mlflow,kubeflow,kserve,monitoring` | Select tools explicitly, including KServe |
| `make mlops-status`    | Check status                |
| `make mlops-uninstall` | Delete the mlflow, kubeflow, kserve and monitoring namespaces and their contents |

### ML Platform CLI

Run from `ml-platform/` in the Poetry environment. The
[quick start](quick-start-guide.md) uses `step` commands and registry-based predictions.
The separate `validate` command additionally needs the `validation` extra.

The `step` commands are the interface used by Argo tasks in the shared `mlops-platform` image:

| Command | Input / result |
|---|---|
| `step validate-data` | Validate raw data and write the validated dataset |
| `step split` | Split CSV/Parquet into train/test datasets; write output paths |
| `step train` | Fit preprocessing and model together; write `model-uri.txt` and `run-id.txt` |
| `step evaluate` | Evaluate held-out data; write `model-approved.txt` and evaluation metrics |
| `step register` | Register an approved candidate and move `@champion`; write version files |
| `step serve` | Load the registered alias and expose `/ping` and `/invocations` |

```bash
poetry run python -m src.cli step --help
poetry run python -m src.cli step train --help
poetry run python -m src.cli step evaluate --help
```

Set `MLFLOW_TRACKING_URI` to the intended tracking backend before running pipeline steps. Inputs and
outputs can be local paths or `s3://` URIs; S3 requires the corresponding endpoint and workload identity.
Evaluation requires both `--min-score` and improvement over `@champion` according to `--min-improvement`.
The Argo template registers only approved candidates. Calling `step register` alone does not enforce
that gate. Serving loads the alias at startup; the deployment template rolls out the predictor,
checks its reported version and predictions, and restores the previous alias on failure.
See [pipeline step outputs](../ml-platform/README.md#pipeline-steps-srccli-step) and the
[KServe guide](../k8s/mlops-stack/kserve/README.md).

### CI workflows

| Workflow                       | What it does                                                          |
| ------------------------------ | --------------------------------------------------------------------- |
| [ci.yml](../.github/workflows/ci.yml)                       | Terraform validation for dev/staging/prod/account, Kubernetes, Python and Helm + security scan |
| [terraform-plan.yml](../.github/workflows/terraform-plan.yml)           | Manual initial AWS plans through read-only OIDC; no apply |
| [ml-platform-image.yml](../.github/workflows/ml-platform-image.yml)        | Tests inside the image; publishes `mlops-platform` to GHCR (amd64, `sha-` tags) |
| [e2e-kind.yml](../.github/workflows/e2e-kind.yml) | Builds images and runs training, backup/restore, Chaos and serving on kind |
| [publish-ecr.yml](../.github/workflows/publish-ecr.yml) | Manual dev publication to ECR using OIDC; writes images to AWS |
| [environment-promotion.yml](../.github/workflows/environment-promotion.yml) | Validates source/target and opens a branch promotion PR; same-digest ECR promotion remains #65 |

See [Terraform CI setup](terraform-ci.md) for OIDC, workflow permissions, billing references, and the
limitations of empty-state plans. The Terraform plan runs entirely on GitHub Actions.

### Access Services

For a healthy cluster installed with the canonical **dev overlays**, verify the context and services,
then run each port-forward in a separate terminal:

```bash
kubectl config current-context
kubectl -n mlflow get services
kubectl -n monitoring get services
kubectl -n mlflow port-forward svc/dev-mlflow-server 5000:5000
kubectl -n monitoring port-forward svc/dev-grafana 3000:3000
```

MLflow is at `http://localhost:5000`; Grafana is at `http://localhost:3000`. Use the Grafana credentials
configured through the secret integration. Other overlays and Helm releases can use different names:
discover the deployed Service first. The Make port-forward shortcuts use unprefixed names and therefore
do not match these dev overlays. Kubeflow access depends on the selected installation; consult its
[component guide](../k8s/mlops-stack/kubeflow-README.md) and the actual deployed Services.

## Documentation

> **📚 Full index: [Documentation Hub](README.md)** — the single entry point that catalogs every document and names the canonical source per topic. Quick links below.

| Document                                                              | Description                            |
| --------------------------------------------------------------------- | -------------------------------------- |
| [Quick Start Guide](quick-start-guide.md)                        | Step-by-step setup                     |
| [ML Platform Guide](ml-platform-guide.md)                        | ML platform details                    |
| [Model Monitoring](model-monitoring-guide.md)                    | Drift detection setup                  |
| [Security](security-best-practices.md)                           | Security guidelines (mTLS, Gatekeeper) |
| [GPU Operator Setup](../gitops/applications/apps/gpu-operator/README.md) | Optional NVIDIA GPU on EKS             |

## Deployment Time & Cost Estimates

The [planned dev test](project/backlog.md#prueba-en-aws-planificada--2026-11-15) records the latest
repository budget assumptions and a three-hour deployment-to-cleanup window. These are dated planning
figures, not a completed AWS run or a current quote. The broader [cost guide](cost-estimation.md) covers
multiple environments and optional GPU capacity.

Recalculate for `AWS_REGION`, node capacity, availability zones and execution time before allocating
budget. Include EKS, EC2, EBS, NAT, interface endpoints, load balancers, public IPv4, logs, image scanning
and data transfer. The default dev node size is not evidence that the full stack fits; review the
capacity requirements in the backlog.

Allocate time for Terraform creation, controller reconciliation, image pulls, training/serving checks,
and cleanup. A successful Terraform apply alone does not establish application readiness. Before a
disposable test, decide which data must be preserved, when cleanup starts, and how to verify resources
that outlive `terraform destroy`, such as state or externally created log groups (#94).

## Resilience and Chaos Engineering

Litmus provides pod deletion, resource stress, node drain, and zone-eviction experiments.
The first validation target is MLflow in dev: check readiness, start an availability probe, inject a
pod deletion, check the result and recovery, and log a new MLflow run.

The zone workflow simulates pod eviction through taints; it does not reproduce loss of AWS networking
or storage. Network partition is stopped until isolation is demonstrated (#59). Effective permissions
and recovery after aborts still need verification on EKS (#60).

See the [Chaos runbook](../gitops/applications/apps/chaos/README.md) for prerequisites, commands,
pass/fail criteria, cleanup, and the [adoption plan](proposals/chaos-engineering.md) for later phases.

## Contributing

Follow the [contribution guide](contributing.md) and use GitHub Actions for the applicable checks.
The optional development commands below preserve the full setup reference. `make test` is Terratest:
it uses real AWS and is only for an explicitly planned infrastructure test, not an ordinary contribution check.

### How to Contribute

1. Fork the repository
2. Create your branch: `git checkout -b feature/my-feature`
3. Make your changes
4. Review the GitHub Actions checks; optionally run `make validate-all` on the development host
5. Commit: `git commit -m 'feat(ml): add model support'`
6. Push: `git push origin feature/my-feature`
7. Open a Pull Request

### Development Setup

```bash
# Clone your fork
git clone https://github.com/YOUR_USERNAME/E2E-EKS-GitOps.git
cd E2E-EKS-GitOps

# Install dev dependencies with Poetry
cd ml-platform
pip install poetry
poetry install -E dev

# Run tests
poetry run pytest tests/ -v
```

### Code Style

- Terraform: Use `terraform fmt`
- Python: Black (100 columns), isort, flake8 and mypy; see [contributing](contributing.md) for checks and known limitations
- Kubernetes: Use `kubectl apply --dry-run=client`

### Reporting Issues

- Use GitHub Issues
- Include steps to reproduce
- Add relevant logs or screenshots

## License

This project is licensed under the MIT License - see [LICENSE](../LICENSE) for details.

---

Built by [Jose Julian Mosquera](https://github.com/JoseJulianMosqueraFuli)

_Last reviewed against the repository: 2026-11-12_
