# Contributing

[← Documentation index](README.md)

Start with the [backlog](project/backlog.md) and the [architecture overview](architecture/implementation.md).
The shared [engineering conventions](../AGENTS.md) describe repository boundaries and sensitive areas.

## Submit a change

1. Fork the repository and create a branch for one change. Select an existing base branch; `develop` is configured in GitOps but was missing in the recorded audit (#84).
2. Update the canonical source and its guide. Application manifests belong in `gitops/applications/apps/<app>/base/` and overlays; operational `k8s/` entry points reference them. Keep the English and Spanish READMEs and platform guides aligned.
3. Open a pull request describing the problem, the change, and how you verified it.
4. Review the applicable GitHub Actions results and address failures. Include reproduction steps and relevant logs when reporting a bug.

Use conventional commit messages, such as `docs(readme): simplify project overview` or
`fix(terraform): correct module input`.
Report vulnerabilities through [SECURITY.md](../SECURITY.md).

## Validate through GitHub Actions

A local Kubernetes cluster is not required to contribute.
For a manual **CI Pipeline** run, leave `run_aws_tests` disabled unless deliberately running
Terratest against AWS. It is disabled by default.

| Change | Validation |
|---|---|
| Terraform | [CI Pipeline](../.github/workflows/ci.yml) checks formatting and validates dev, staging, prod, and account without AWS credentials. |
| Initial AWS plan | [Terraform CI guide](terraform-ci.md) explains OIDC setup and the manual plan workflow. |
| Kubernetes, Helm, or Python | [CI Pipeline](../.github/workflows/ci.yml) renders application overlays, checks AppProject permissions, runs GitOps/ML tests, lints/renders Helm charts and scans security findings. |
| ML platform image | [Image workflow](../.github/workflows/ml-platform-image.yml) tests the image and publishes to GHCR on non-PR runs. |
| Training and serving integration | [E2E workflow](../.github/workflows/e2e-kind.yml) builds the images and tests training, backup/restore, Chaos and KServe rollout/rollback on a temporary kind cluster. |
| Documentation | Check relative links, command accuracy, and English/Spanish consistency. |

Image and E2E workflows have path filters; see their definitions for triggers. Repository maintainers
can also start the E2E workflow manually from **Actions → E2E (kind) → Run workflow**.
Initial plans use empty state and do not deploy resources. AWS deployment and Terratest are separate
operations: `make apply`, `make destroy`, and `make test` access real AWS resources.
Use the workflow result for the commit under review; earlier green runs and historical reports do not
validate a new change. [Troubleshooting](troubleshooting.md) explains where E2E evidence is retained.

## Optional local development

Use the guide for the component you are changing:

- [ML platform setup](../ml-platform/README.md) and [ML development guide](ml-platform-guide.md).
- [GitOps Python setup](../gitops/POETRY_GUIDE.md) and [test suite](../gitops/tests/README.md).
- [Makefile](../Makefile) for formatting and validation targets.

Python uses Black, isort, flake8, and mypy. Terraform uses `terraform fmt`.
Dependency versions live in each component's `pyproject.toml`, lockfiles, and Terraform declarations.
Keep credentials, state files, and local AWS configuration out of Git.

### Choose a local check

Run commands from the repository root unless the command changes directory. Install only the tools
for the component you are editing; use the workflow definitions for the versions exercised in CI.

| Change | Command | Prerequisites and scope |
|---|---|---|
| Terraform | `make terraform-fmt-check` then `make validate-terraform ENV=dev` | Terraform; downloads providers, disables backend initialization, needs no AWS credentials. Repeat for affected roots, including `account` when relevant. |
| ML Python | `make validate-python` then `cd ml-platform && poetry run pytest tests/ -v` | Supported Python and `poetry install -E dev` in `ml-platform/`. |
| Application overlays | `make platform-config` then `cd gitops && poetry run python scripts/validate_applications.py` | Kustomize and GitOps Poetry dependencies. Renders every ApplicationSet combination and checks project permissions without a cluster. |
| AWS placeholder replacements | `make validate-platform-config` | Kustomize; checks the migrated applications. The example config is sufficient for static validation, not AWS deployment. |
| GitOps tooling | `cd gitops && poetry run pytest tests/ -m "not integration" -q` | `poetry install --with test,dev` in `gitops/`; see the [test guide](../gitops/tests/README.md). |
| Shared agent configuration | `make agents-check` | Python; run `make agents-sync` only when regeneration is needed. |
| Documentation | `git diff --check` plus review of relative links, anchors and examples | Verify commands against source and record whether examples were executed or checked statically. |

`make test-terraform-plan` is a compatibility alias for validation; it does not create a Terraform
plan. `make validate-all` validates only the selected Terraform `ENV` and also requires both Python
and Kubernetes tooling. `make dev-lint` currently has a recorded mypy/NumPy stub issue (#98).

## Documentation changes

Keep the root READMEs short. Put detailed instructions in the relevant guide, link new documents from
the [documentation index](README.md), and update relative links when moving files.
Track current work in the [backlog](project/backlog.md); historical reports remain snapshots.
State the working directory, prerequisites and expected result for each walkthrough. Label examples
that mutate AWS or a cluster, and distinguish declared configuration from runtime evidence.
Use `prod` for Terraform and `production` for application overlays; see the
[environment mapping](architecture/implementation.md#environments).
