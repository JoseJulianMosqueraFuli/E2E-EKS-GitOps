# AGENTS.md

Guide for AI agents (and human collaborators) working on this repository.

This is the shared entry point for agent instructions. `CLAUDE.md` imports this file with
`@AGENTS.md` and must remain a single-line import. Maintain shared instructions here and in
`.agents/rules/` so every agent follows the same guidance.
Kiro reads this file directly. Copilot's `.github/copilot-instructions.md` links here.

## Project overview

End-to-end MLOps platform on Amazon EKS: Terraform infra → EKS cluster → GitOps (ArgoCD + Flux) → MLflow / Kubeflow / KServe / Monitoring. The ML platform code lives in `ml-platform/`.

## Repository layout

| Path | Purpose |
|------|---------|
| `infra/modules/` | Reusable Terraform modules (vpc, eks, s3, ecr, glue, workload-identity, ecr-publisher) |
| `infra/environments/{dev,staging,prod}/` | Per-environment Terraform roots |
| `infra/environments/account/` | Account baseline applied once per account (CloudTrail, GuardDuty, Access Analyzer, Budgets, S3 public access block) |
| `k8s/mlops-stack/` | Operational K8s overlays (MLflow, KServe, monitoring, argo-workflows, feast) |
| `k8s/security/` | Istio mTLS, Gatekeeper/OPA policies |
| `gitops/applications/apps/<app>/base/` | **GitOps source of truth** — ArgoCD apps (base + overlays) |
| `gitops/applications/projects/` | ArgoCD AppProjects + ApplicationSet |
| `gitops/charts/` | Helm charts (mlflow, kserve, kubeflow-pipelines, monitoring-stack) |
| `gitops/infrastructure/` | Flux-managed cluster infra (addons, controllers, networking, security) |
| `gitops/platform/` | AWS account/region for the overlays (`aws.env` is gitignored; `aws.env.example` is committed) |
| `gitops/scripts/` & `gitops/tests/` | GitOps automation + Hypothesis property tests |
| `ml-platform/src/` | Python ML code (models, data, pipelines, cli, monitoring, features) |
| `ml-platform/tests/` | Unit + integration tests (pytest) |
| `products/` | Declarative ML products, reference requests and independent acceptance tests |
| `ml-platform/feature_repo/` | Feast feature repo (local backend) |
| `ml-platform/Dockerfile`, `Dockerfile.mlflow-server` | `mlops-platform` image (pipeline steps) and MLflow server image |
| `ci-cd/future/` | Inactive GitLab CI, CircleCI and Jenkins configurations (not run; see its README) |
| `scripts/` | Top-level automation (`setup-mlops-stack.sh`, `bootstrap-terraform-backend.sh`) |
| `scripts/e2e/` | kind smoke and bootstrap rehearsal (CI only) |
| `scripts/factory/` | Issue and patch validation, agent adapters, read-only evidence and workflow policy |
| `.github/workflows/` | Only active CI/CD. Includes `ci.yml`, `ml-platform-image.yml`, both kind workflows, `terraform-plan.yml`, `publish-ecr.yml`, `environment-promotion.yml`, `factory-build.yml` and `factory-review.yml` |
| `docs/` | Project documentation (`docs/README.md` is the hub) |
| `docs/architecture/` | Platform architecture and implementation overview |
| `docs/project/` | Canonical backlog and CRITICAL/HIGH findings |
| `docs/reports/` | Historical validation reports |
| `docs/proposals/` | Proposed future work |

## Canonical sources of truth

- **Backlog & priorities**: `docs/project/backlog.md` (canonical), `docs/project/critical.md` (CRITICAL/HIGH details).
- **Architecture overview**: [`docs/architecture/implementation.md`](docs/architecture/implementation.md).
- **Historical validation report**: [`docs/reports/validation-report.md`](docs/reports/validation-report.md) is a snapshot; current status belongs in the backlog.
- **Resilience and recovery proposal**: [`docs/proposals/resilience-recovery.md`](docs/proposals/resilience-recovery.md).
- **GitOps manifests**: `gitops/applications/apps/<app>/base/` is canonical. `k8s/mlops-stack/<app>/kustomization.yaml` should point to it (ref-bound, not duplicated; argo-workflows and mlflow point to the `dev` overlay so the AWS placeholders are resolved).
- **Documentation hub**: `docs/README.md`.
- [Software factory](docs/software-factory.md) documents the issue contract, agent permissions and human approvals. Run `make test-products` for the [maintenance model](products/README.md). Factory agents must never merge, apply infrastructure, use `EXECUTE=1` or send customer messages.
- **Image tags**: pin to semantic versions or SHAs. Gatekeeper declares a no-`:latest` constraint for production namespaces; it is enforced only after the controller is installed (#79).

## Documentation placement

Keep only `README.md`, `README.es.md`, `SECURITY.md`, `AGENTS.md`, and `CLAUDE.md` at the repository root.
Place architecture, project tracking, reports, and proposals in their corresponding `docs/` directories
and register them in `docs/README.md`. Component-specific documentation stays next to its code.
When moving a document, update its links and references, including this file and `.agents/rules/`.

Keep the public READMEs brief and aligned in English and Spanish: purpose, current status, how to start,
and links. Put commands, configuration, component details, and contribution instructions in linked guides.
Before shortening a README, move its substantive content into the linked guide and verify that every
topic remains covered. The expanded guides are `docs/platform-guide.md` and `docs/platform-guide.es.md`;
keep their scope aligned. Simplifying the public overview must not discard the detailed explanation.
Prioritize GitHub Actions for validation and E2E checks; running a local cluster is not a prerequisite.

## Common commands

```bash
# Infra
make backend-preview ENV=dev
make init ENV=dev && make plan ENV=dev && make apply ENV=dev
make test-terraform-plan ENV=dev          # no AWS creds needed
make test                                 # Terratest (needs AWS, costs $$)

# MLOps stack
make mlops-core ENV=dev                   # MLflow + Monitoring
make mlops-full ENV=dev                   # + Kubeflow + KServe
make mlops-status

# Dev test window on AWS (dry-run unless EXECUTE=1; scripts/aws-window.sh)
make window-foundation                    # KMS, S3, ECR, publisher only (cluster_enabled=false)
make window-up EXECUTE=1                  # cluster + aws.env/flux.env from outputs + GitOps bootstrap
make window-down EXECUTE=1                # apps and PVCs, then cluster_enabled=false, log group, leftovers
make window-report                        # billable leftovers (read-only)

# Python ML platform (uses Poetry). Extras: validation, monitoring, features; dev = all + tooling
cd ml-platform && poetry install -E dev
poetry run python -m src.cli create-sample data/sample.csv --n-samples 1000
poetry run python -m src.cli train data/sample.csv
poetry run python -m src.cli step --help   # split / train / evaluate / register (what Argo runs)
poetry run pytest tests/ -v

# AWS account/region for the GitOps overlays
make platform-config                     # creates gitops/platform/aws.env from the example
make validate-platform-config            # fails if AWS_ACCOUNT_ID/AWS_REGION placeholders are unresolved

# GitOps Python tooling & tests (uses Poetry)
cd gitops && poetry install --with test,dev
poetry run pytest tests/ -v

# End-to-end smoke test: runs only in GitHub Actions (.github/workflows/e2e-kind.yml),
# which builds the images, creates kind and runs scripts/e2e/kind-smoke.sh. Not meant for local machines.
# e2e-kind-bootstrap.yml rehearses the dev Flux layers and ArgoCD applications (scripts/e2e/kind-bootstrap.sh).

# Validation (lint/format/typecheck/k8s/tf)
make validate-all
make validate-python                     # flake8 + black --check + isort --check
make dev-lint                            # + mypy (currently aborts on numpy 2 stubs, #98)
make dev-format                          # black + isort (writes)
```

## Agent rules (always apply)

Before any change, read the shared [engineering](.agents/rules/engineering.md),
[architecture](.agents/rules/architecture.md), [security](.agents/rules/security.md), and
[ML architecture](.agents/rules/ml-architecture.md) rules. Then consult the
[rule index](.agents/README.md#rules) and read the rules matching the files and domains involved.
These references replace per-tool rule files. MCP servers are read-only by policy.

## Conventions

- **Python**: `black` (line-length 100), `isort` (profile=black), `flake8`, `mypy`. pytest config in `pyproject.toml`.
- **Terraform**: `terraform fmt -recursive`. Roots declare an unconfigured S3 backend; local validation uses `init -backend=false`. See `docs/architecture/platform-runtime-config.md` for activation.
- **Kubernetes**: prefer `kustomize build ... | kubectl --dry-run=client apply -f -` for validation.
- **Commits**: follow the existing conventional-commits style (e.g., `feat(chaos):`, `docs(readme):`, `fix(...)`). Keep messages concise.
- **Comments**: do NOT add comments unless explicitly requested.
- **Do not commit secrets**. `.secrets.baseline` + `detect-secrets` pre-commit hook are enforced.

## Sensitive areas — be careful

- **CI failures**: GitHub Actions is the only active CI. Its test/lint steps fail the pipeline (HIGH-013 fixed in `c50a12f`). Don't reintroduce `|| true`, `continue-on-error` or soft-fail options on them, nor on the Trivy security gates; scanner exceptions go in `.trivyignore.yaml` with a justification. Don't update `ci-cd/future/` alongside GitHub changes; reactivating a provider follows its README.
- **Terraform state**: backend configuration is supplied through ignored `backend.hcl` files. Run the bootstrap explicitly with an AWS account; do not initialize or migrate state during validation.
- **Argo Workflows** (`k8s/mlops-stack/argo-workflows/`): already hardened (TLS + `--auth-mode=client` + emissary executor; SSO pending an OIDC provider). Don't reintroduce `docker.sock` mounts or `containerRuntimeExecutor: docker`.
- **Gatekeeper**: the `no-latest-tag` constraint is declared for production namespaces, but no manifest installs the Gatekeeper controller yet (#79). Pin image tags regardless.
- **Flux / ArgoCD ownership**: one layer per resource, including Namespaces and NetworkPolicies. Today Flux and ArgoCD both declare the `mlflow`, `kubeflow`, `kserve` and `monitoring` Namespaces and policies in `mlflow` (#90).
- **AWS account / region**: never write them literally in manifests or docs. Use the `AWS_ACCOUNT_ID` / `AWS_REGION` placeholders and resolve them with Kustomize `replacements` from `gitops/platform/` (see its README). `gitops/platform/aws.env` is gitignored.
- **Images**: pipeline steps and model serving run on the single `mlops-platform` image (`ml-platform/Dockerfile`); add a `step` subcommand instead of a new image. Deployments move the `@champion` alias; do not reintroduce per-model image builds. CI builds only `linux/amd64` (EKS nodes are x86).
- **AWS costs**: `make test`, `make apply` and `make window-* EXECUTE=1` hit real AWS. Prefer `test-terraform-plan` for CI/local validation. Dev keeps a persistent foundation between windows; tear down the cluster with `make window-down`, not `terraform destroy`.

## Known open work (see `docs/project/critical.md` / `docs/project/backlog.md`)

- CRIT-004: ArgoCD `mlops-core` AppProject is restricted in current manifests (verified 2026-10-20); effective permissions in EKS still need verification.
- HIGH-006 / HIGH-007 are corrected in code: monitoring and pipeline images are versioned; CI image builds and the full KServe path still need verification (#52/#53).
- HIGH-001: Terraform S3 backend activation. Preview with `make backend-preview ENV=dev`. The [activation procedure](docs/architecture/platform-runtime-config.md#terraform-state) is for the AWS operator.
- HIGH-003 (reopened): the restricted `eks_nodes` security group is not attached to the nodes; attaching it needs a node egress decision. The `vpc-cni` add-on sets `enableNetworkPolicy` (since `b2f76b5`), so NetworkPolicies apply from the first deployment; enforcement still needs an EKS test (#59).
- First-deploy blockers from the static audit of 2026-11-11 (#84–#91): dev Flux and ArgoCD follow a `develop` branch that does not exist on origin; the ArgoCD Ingress keeps unresolved `${...}` values; no cluster registration; `ServiceMonitor`/`PrometheusRule` without Prometheus Operator; an S3 bucket policy that denies uploads without the SSE header; `mlflow` NetworkPolicies that block the predictor; and a `publish-ecr.yml` that cannot run twice against immutable tags. The `gp3` StorageClass (#87) and the dev application scope (#99) are corrected in code since 2026-11-12.
- Before the first AWS deployment: apply/configure the implemented ArgoCD renderer (#48), IRSA roles (#50), unique buckets (#51), ECR OIDC publisher (#55) and controller bootstrap (#61). Other app AWS contracts remain open (#49). Chaos and backup pass in kind CI (#54/#62, `991bcd3`); the serving E2E (#52) needs a green run, then EKS data probes (#63) and zone recovery (#64). Promotion of the same ECR digest is tracked in #65.
- Many MEDIUM/LOW items in `docs/project/backlog.md` (Istio mTLS gaps, Gatekeeper coverage, Helm chart hardening, ML platform debt).

## When adding a new MLOps app

1. Create base manifests under `gitops/applications/apps/<app>/base/`.
2. Add per-env overlays under `gitops/applications/apps/<app>/overlays/{dev,staging,prod}/`.
3. Register the app in the ApplicationSet (`gitops/applications/projects/mlops-applicationset.yaml`).
4. If the app has an ArgoCD AppProject, restrict `sourceRepos`, `destinations`, and resource whitelists (don't repeat CRIT-004).
5. Run `make validate-kubernetes`: it renders every application the ApplicationSet generates, so there is no list to update.
6. If it needs the AWS account or region, use the placeholders + `replacements` (see `gitops/platform/README.md`) and add the app to `validate-platform-config`.
7. Update `docs/project/backlog.md` / `docs/project/critical.md` if security-relevant.

## Misc env files

- `.pre-commit-config.yaml` — pre-commit hooks (detect-secrets, etc.). Run `make dev-setup` once.
- `.secrets.baseline` — baseline for detect-secrets.
- `Makefile` — single entry point for most operations.
- `.agents/` — source of truth for AI agent rules (`rules/`) and MCP servers (`mcp/servers.json`). See `.agents/README.md`.
- `CLAUDE.md`, `.github/copilot-instructions.md`, `.kiro/settings/mcp.json`, `.vscode/mcp.json`, `.mcp.json` — **generated** by `make agents-sync`; do not edit by hand. Shared rules stay in `.agents/`; per-tool rule copies are not generated.

*Last updated: 2026-11-12*
