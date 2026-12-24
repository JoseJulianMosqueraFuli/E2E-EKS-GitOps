# Documentation

[English overview](../README.md) · [Resumen en español](../README.es.md)

Choose a route below. Guides contain the implementation details; the
[backlog](project/backlog.md) is the source of truth for current priorities and deployment readiness.
Guides are available in English or Spanish, depending on the topic.

## Start here

1. **Validate the repository:** use [GitHub Actions](contributing.md#validate-through-github-actions).
   Keep `run_aws_tests` disabled for credential-free CI. The E2E workflow creates its own kind cluster.
2. **Try the ML workflow locally:** follow the [Spanish quick start](quick-start-guide.md).
   It covers sample data, training, evaluation, registration and predictions without AWS or Kubernetes.
3. **Prepare an AWS installation:** read the [deployment blockers](project/backlog.md),
   [initial plan guide](terraform-ci.md), then [GitOps setup](../gitops/SETUP.md).
   A successful render or plan does not establish deployment readiness.

| Goal | Guide |
|---|---|
| Read the complete explanation, setup and command reference | [Full platform guide](platform-guide.md) · [Guía completa en español](platform-guide.es.md) |
| Validate Terraform and run initial AWS plans in GitHub Actions | [Terraform CI](terraform-ci.md) |
| Understand the platform and repository layout | [Architecture](architecture/implementation.md) |
| Contribute a change and choose the right checks | [Contributing](contributing.md) |
| Explore the ML code locally (optional) | [ML setup and step reference](../ml-platform/README.md) · [Local walkthrough](quick-start-guide.md) |
| Detect pump leakage and verify the deployed model | [Maintenance example and product contract](../products/README.md) |
| Rehearse a maintenance issue, prepare a draft PR and measure delivery | [Software factory](software-factory.md) · [First work order](../products/pump-leak/factory-issue.md) |

## Find the source of truth

| Question | Canonical source |
|---|---|
| What is implemented, tested or still blocked? | [Backlog](project/backlog.md); [critical/high details](project/critical.md) |
| Where should a change go? | [Architecture and ownership](architecture/implementation.md#44-gitops-architecture) · [Repository layout](../AGENTS.md#repository-layout) |
| Which environment name should I use? | [Environment mapping](architecture/implementation.md#environments): Terraform uses `prod`; application overlays use `production` |
| Which commands and CI triggers actually run? | [Makefile](../Makefile) · [GitHub workflows](../.github/workflows/) |
| How does configuration reach AWS workloads? | [Runtime contract](architecture/platform-runtime-config.md) · [AWS placeholders and rendering](../gitops/platform/README.md) |

## Build and operate

| Topic | Guides and implementation |
|---|---|
| ML models, pipelines, and CLI | [ML platform guide](ml-platform-guide.md) |
| Training orchestration | [Argo Workflows](../k8s/mlops-stack/argo-workflows/README.md) |
| Data validation, training, backup, Chaos and serving tests in CI | [Workflow](../.github/workflows/e2e-kind.yml) · [Smoke test script](../scripts/e2e/kind-smoke.sh) |
| Known failures and their fixes | [Troubleshooting](troubleshooting.md) |
| GitOps | [Overview](../gitops/README.md) · [Installation](../gitops/SETUP.md) |
| Application and infrastructure configuration | [Applications](../gitops/applications/README.md) · [Infrastructure](../gitops/infrastructure/README.md) · [Helm charts](../gitops/charts/README.md) |
| Experiment tracking, serving and features | [MLflow](../k8s/mlops-stack/mlflow/README.md) · [KServe](../k8s/mlops-stack/kserve/README.md) · [Feast](../k8s/mlops-stack/feast/README.md) |
| AWS account, roles, bootstrap and recovery | [Platform configuration](../gitops/platform/README.md) · [Runtime contract](architecture/platform-runtime-config.md) |
| Monitoring and drift detection | [Monitoring guide](model-monitoring-guide.md) |
| Security | [Hardening guide](security-best-practices.md) · [Vulnerability reporting](../SECURITY.md) |
| AWS costs | [Cost estimates](cost-estimation.md) |
| Optional GPU workloads | [GPU Operator](../gitops/applications/apps/gpu-operator/README.md) |
| Chaos experiments | [Litmus setup](../gitops/applications/apps/chaos/README.md) · [Experiments](../gitops/applications/apps/chaos/experiments/README.md) |

## Development reference

- [GitOps Python tooling and Poetry](../gitops/POETRY_GUIDE.md)
- [GitOps test suite](../gitops/tests/README.md)
- [Make commands](../Makefile) and [CI workflows](../.github/workflows/) (GitHub Actions only; [inactive providers](../ci-cd/future/README.md))
- [Agent instructions](../AGENTS.md), [agent configuration](../.agents/README.md), and [canonical rules shared by all agents](../.agents/rules/)

## Architecture diagrams

[Basic flows in Mermaid](architecture/flows.md): architecture, training, model rollout,
inference and CI/CD, based on the current implementation.

[Editable diagram](architecture.drawio) and previews:
[AWS](diagrams/architecture-01.svg) · [EKS](diagrams/architecture-02.svg) ·
[ML flow](diagrams/architecture-03.svg) · [GitOps](diagrams/architecture-04.svg) · [Python](diagrams/architecture-05.svg).

## Project status

- [Backlog](project/backlog.md): canonical record of completed and pending work.
- [Critical and high findings](project/critical.md): detailed issues tracked in the backlog.

## Proposals and historical reports

These provide design context and past findings. They do not establish current deployment readiness.

| Document | Purpose |
|---|---|
| [Enterprise recommendations](proposals/enterprise-recommendations.md) | Production readiness recommendations |
| [Phase 2 guide](proposals/phase-2.md) | Implementation roadmap |
| [Chaos engineering](proposals/chaos-engineering.md) | Design and rollout plan |
| [Resilience and recovery](proposals/resilience-recovery.md) | Proposed recovery experiments |
| [Validation report](reports/validation-report.md) | Historical validation snapshot |
| [Repository audit](reports/repository-audit.md) | Historical audit snapshot |
| [GitOps foundation](reports/gitops-foundation.md) | Consolidated implementation milestones |
| [Implementation history](reports/implementation-history.md) | Past corrections, CI runs and local validation |

## Maintaining these docs

Keep the public READMEs brief and aligned in English and Spanish; link to detailed guides here.
Preserve their technical explanations in the full platform guides before shortening the public overview.
Update each topic in its existing guide instead of duplicating it. Register new documents in this index.
Store architecture, project tracking, reports, and proposals in their matching subdirectories.
Component documentation stays beside its code. See [documentation placement](../AGENTS.md#documentation-placement).
