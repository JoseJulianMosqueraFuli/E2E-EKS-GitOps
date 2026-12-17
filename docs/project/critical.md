# Critical Issues Report - E2E-EKS-GitOps

[← Documentation index](../README.md)

**Report Date**: 2026-06-06
**Last Updated**: 2026-11-11
**Project**: E2E MLOps Platform on Amazon EKS
**Reviewer**: OpenCode AI
**Status**: OPEN - Requires immediate action before production deployment

---

## Executive Summary

This document lists all **CRITICAL** and **HIGH** severity findings identified during the comprehensive project review. These issues **must be resolved** before deploying to production or any environment handling sensitive data.

| Severity | Count | Status |
|----------|-------|--------|
| CRITICAL | 4 | 4 corrected in code/manifests; CRIT-004 effective permissions still require EKS verification |
| HIGH | 14 | 11 corrected in code, 2 Open (HIGH-001; HIGH-003 reopened 2026-11-08), 1 mitigated in manifests (HIGH-014; EKS verification pending) |

---

## CRITICAL Issues

### CRIT-001: Argo Workflows Server - TLS Disabled

- **File**: `k8s/mlops-stack/argo-workflows/server-deployment.yaml`
- **Line**: ~30
- **Issue**: The server starts with `--secure=false`, disabling TLS encryption.
- **Impact**: All traffic to the Argo Workflows server is unencrypted. Credentials, workflow definitions, and artifacts are transmitted in plaintext.
- **CVSS Estimate**: 7.5 (High)
- **Fix**:
  ```yaml
  args:
    - server
    - --secure=true
  ```
- **Owner**: Infrastructure / Platform Team

---

### CRIT-002: Argo Workflows Server - Basic Authentication

- **File**: `k8s/mlops-stack/argo-workflows/server-deployment.yaml`
- **Line**: ~31
- **Issue**: Uses `--auth-mode=server` (basic/local auth) instead of SSO/OAuth.
- **Impact**: Weak authentication mechanism. No MFA, no integration with corporate identity providers. Brute-force risk.
- **CVSS Estimate**: 7.0 (High)
- **Fix**:
  ```yaml
  args:
    - server
    - --auth-mode=sso  # or sso+client
  ```
- **References**: [Argo Workflows SSO Setup](https://argoproj.github.io/argo-workflows/argo-server-sso/)
- **Owner**: Security / Platform Team
- **Status (2026-10-10)**: `--auth-mode=sso` was set without an `sso` block in the ConfigMap, so argo-server crashed with `Error: issuer empty` (verified on kind). Switched to `--auth-mode=client` (Kubernetes bearer token + RBAC, no anonymous access). Move to `sso+client` once an OIDC provider (Dex/Cognito) is configured.

---

### CRIT-003: Argo Workflows - Deprecated Docker Executor & Docker Socket Mount

- **Files**:
  - `k8s/mlops-stack/argo-workflows/configmap.yaml` (line ~41)
  - `k8s/mlops-stack/argo-workflows/workflow-templates/model-deployment-template.yaml` (line ~103)
- **Issue**:
  1. `containerRuntimeExecutor: docker` is deprecated since Argo v3.1.
  2. Workflow template mounts `/var/run/docker.sock` via `hostPath`.
- **Impact**: Container escape vulnerability. Any workflow pod can access the host's Docker daemon, effectively gaining root access to the node.
- **CVSS Estimate**: 9.8 (Critical)
- **Fix**:
  1. In `configmap.yaml`:
     ```yaml
     containerRuntimeExecutor: emissary
     ```
  2. Remove all `hostPath` mounts of `/var/run/docker.sock` from workflow templates.
  3. Use Kaniko or BuildKit for image builds if needed.
- **Owner**: Infrastructure / DevSecOps Team
- **Status (2026-11-07)**: no workflow template builds images any more. Deployment rolls out the `@champion` alias on the `mlops-platform` image; a test checks that no WorkflowTemplate runs BuildKit, privileged containers or `hostPath` volumes.

---

### CRIT-004: ArgoCD AppProject Excessively Permissive

- **File**: `gitops/applications/projects/mlops-core.yaml`
- **Status (2026-10-20)**: Corrected in the current manifests. The project restricts the source repository, enumerates cluster/namespace destinations, and lists permitted resource types. The remaining kind wildcard is scoped to `constraints.gatekeeper.sh`, not all API groups. The validation recorded on 2026-10-20 covered the 30 application overlays present at that time. Effective permissions in EKS remain unverified.
- **Inventory update (2026-11-09)**: The ApplicationSet now declares 11 applications across three environments (33 app/environment combinations), including `model-serving`. This is a manifest count, not a new validation result. Gatekeeper controller installation is missing (backlog #79); declared constraints alone do not establish admission enforcement.
- **Original issue**: The `mlops-core` AppProject allowed:
  - `sourceRepos: "*"` (any Git repository)
  - `destinations: namespace: "*"` (any namespace)
  - `clusterResourceWhitelist: group: "*", kind: "*"` (any cluster-scoped resource)
  - `namespaceResourceWhitelist: group: "*", kind: "*"` (any namespace-scoped resource)
- **Impact**: If ArgoCD is compromised, an attacker can deploy any workload to any namespace, including privileged pods, new cluster roles, or modify existing infrastructure.
- **CVSS Estimate**: 9.1 (Critical)
- **Fix**: Restrict to specific repositories, namespaces, and resource types:
  ```yaml
  spec:
    sourceRepos:
      - "https://github.com/your-org/E2E-EKS-GitOps"
    destinations:
      - namespace: "mlflow"
        server: "https://kubernetes.default.svc"
      - namespace: "kserve"
        server: "https://kubernetes.default.svc"
      # ... etc
    clusterResourceWhitelist:
      - group: ""
        kind: "Namespace"
      - group: "rbac.authorization.k8s.io"
        kind: "ClusterRole"
      - group: "rbac.authorization.k8s.io"
        kind: "ClusterRoleBinding"
  ```
- **Owner**: GitOps / Security Team

---

## HIGH Issues

### HIGH-001: Backend Local Terraform (All Environments)

- **Files**: `infra/environments/*/main.tf`
- **Issue**: The environment roots, including `account`, declare an unconfigured S3 backend (`backend "s3" {}`); no remote state exists yet.
- **Impact**: Risk of state file loss, no state locking, no collaboration safety.
- **Fix** (requires the AWS account):
  1. Authenticate the AWS CLI.
  2. Run `./scripts/bootstrap-terraform-backend.sh <env> "$AWS_REGION"`. It creates the state bucket and writes the ignored `infra/environments/<env>/backend.hcl`.
  3. Review `backend.hcl`, then run `terraform -chdir=infra/environments/<env> init -backend-config=backend.hcl`.
  4. Add `-migrate-state` only when local state already exists and the migration was reviewed.
- **Status**: Procedure implemented (state locking with `use_lockfile`); pending its first run against the account. Updated 2026-11-11: the earlier steps referred to a commented backend block that no longer exists.
- **Owner**: Infrastructure Team

---

### HIGH-002: Kubernetes Version 1.28 (Near End of Support) — FIXED

- **File**: `infra/modules/eks/variables.tf`
- **Issue**: Default Kubernetes version was `1.28` (EOL November 2024).
- **Impact**: No security patches after EOL, potential compatibility issues with newer addons.
- **Fix**: Updated default to `1.32` across all environments and added validation to prevent regressions below 1.30.
- **Status**: ✅ Fixed 2026-06-09
- **Update 2026-11-07**: `1.32` left standard support on 2026-03-23, so a new cluster would have been billed for extended support. The default is now `1.37` in all environments (standard support until 2027-12-01). The previous regex still accepted 1.20–1.29; a numeric check now rejects versions below 1.35. `upgrade_policy` uses `STANDARD` support by default. Nodes moved from AL2 to AL2023 because EKS does not publish AL2 AMIs for 1.33 or later. Add-ons pending for this version are tracked in backlog #66 and #67.
- **Owner**: Infrastructure Team

---

### HIGH-003: Unrestricted Node Egress — REOPENED

- **File**: `infra/modules/vpc/main.tf` (`aws_security_group.eks_nodes`), `infra/modules/eks/main.tf`
- **Issue**: `node_egress_cidrs` defaulted to `["0.0.0.0/0"]` in dev/staging. The 2026-07-13 fix restricts
  the `eks_nodes` security group to `[var.vpc_cidr]`, but no node uses that group: the cluster `vpc_config`
  sets no `security_group_ids` and the managed node group has no launch template, so nodes receive the
  EKS-created cluster security group, which allows all outbound traffic.
- **Impact**: EKS nodes and pods can still initiate outbound connections to any IP on the internet.
- **Fix (pending decision)**: attach the restricted group through a launch template. Before that, decide how
  nodes reach GitHub, ghcr.io, quay.io and Docker Hub (NAT with an allow list, or ECR pull-through cache
  and mirrored charts), and allow the S3 gateway endpoint prefix list; ECR image layers are served from S3.
- **Status**: Reopened 2026-11-08 (the 2026-07-13 change has no effect)
- **Owner**: Network / Infrastructure Team

---

### HIGH-004: Hardcoded CIDR in Production Egress — FIXED

- **File**: `infra/environments/prod/main.tf`
- **Issue**: `node_egress_cidrs` hardcoded `"10.0.0.0/8"`.
- **Impact**: If VPC CIDR doesn't belong to `10.0.0.0/8`, the rule is inconsistent.
- **Fix**: Derive egress from `var.vpc_cidr` plus optional extra CIDRs from `var.node_egress_cidrs`.
- **Status**: ✅ Fixed 2026-07-13; the rule takes effect only once HIGH-003 attaches the group to the nodes
- **Owner**: Infrastructure Team

---

### HIGH-005: `latest` Image Tags in Feast Server

- **File**: `k8s/mlops-stack/feast/feast-server.yaml`
- **Issue**: Uses `feastdev/feature-server:latest`.
- **Impact**: Non-reproducible deployments, risk of breaking changes.
- **Fix**: Pin to a specific version (e.g., `feastdev/feature-server:0.40.1`).
- **Owner**: ML Platform Team

---

### HIGH-006: Unversioned Monitoring Images — CORRECTED IN CODE

- **Files**: `ml-platform/Dockerfile.monitoring`, `gitops/applications/apps/monitoring/base/`.
- **Fix (2026-10-20)**: monitoring builds from Poetry/lock with compatible Evidently dependencies; service
  and drift job use a versioned image mapped to the environment ECR repository. The drift module path and
  Service reference were corrected. The Helm values were already pinned.
- **Remaining validation**: first CI image build/publication and live service check (#53).

---

### HIGH-007: Unversioned or Missing Pipeline Images — CORRECTED IN CODE

- **Files**: `gitops/applications/apps/argo-workflows/base/workflow-templates/*.yaml`.
- **Fix (2026-10-20)**: validation, deployment verification and notification run on `mlops-platform:0.1.0`;
  KServe deployment uses an Argo resource template with namespace-scoped permissions. Data validation
  returns the actual curated dataset to training. Since 2026-11-07 no model image is built: the predictor
  runs `mlops-platform` and the deployment patches only `get`/`patch`-scoped InferenceServices.
- **Remaining validation**: full KServe serving path in EKS, and the separate KServe transformer examples (#52).

---

### HIGH-008: KServe HTTP Without HTTPS Redirect — FIXED

- **File**: `gitops/applications/apps/kserve/base/istio-config.yaml`
- **Issue**: Gateway exposes port 80 HTTP without automatic redirect to HTTPS.
- **Impact**: Users may accidentally use unencrypted channels.
- **Fix**: Add `tls.httpsRedirect: true` to the HTTP server in the Istio Gateway.
- **Status**: ✅ Fixed 2026-07-13
- **Update 2026-11-07**: The Gateway was removed with the move to KServe 0.21 in `Standard` mode. It routed to a Knative gateway that nothing installed. Predictors are now reachable only inside the cluster; external exposure with TLS is tracked in backlog #68.
- **Owner**: Platform Team

---

### HIGH-009: Grafana Data Loss (`emptyDir`) — FIXED

- **File**: `gitops/applications/apps/monitoring/base/grafana-deployment.yaml`
- **Issue**: Grafana uses `emptyDir` for `/var/lib/grafana`.
- **Impact**: All dashboards, users, and settings are lost on pod restart.
- **Fix**: Replace with a PVC.
- **Status**: ✅ Fixed 2026-06-08
- **Owner**: Platform Team

---

### HIGH-010: Prometheus Data Loss (Deployment vs StatefulSet) — FIXED

- **File**: `gitops/applications/apps/monitoring/base/prometheus-deployment.yaml`
- **Issue**: Uses a `Deployment` instead of `StatefulSet` for Prometheus.
- **Impact**: Time-series data is lost on pod restart or reschedule.
- **Fix**: Convert to `StatefulSet` with PVC.
- **Status**: ✅ Fixed 2026-06-08
- **Owner**: Platform Team

---

### HIGH-011: Python Import Errors — FIXED

- **Files**:
  - `ml-platform/src/main.py` line 210: `from utils.logging_config import ...` (missing `src.` prefix)
  - `ml-platform/src/main.py` line 298: `sys.exit(1)` without `import sys`
- **Impact**: Application crashes on startup or specific code paths.
- **Fix**: Correct imports.
- **Status**: ✅ Fixed 2026-06-08
- **Owner**: ML Platform Team

---

### HIGH-012: Missing Python Dependencies in pyproject.toml — FIXED

- **File**: `ml-platform/pyproject.toml`
- **Issue**: `fastapi` and `uvicorn` are imported in `src/monitoring/monitoring_service.py` but not declared in `[project.dependencies]`.
- **Impact**: Application fails to start when installed via Poetry/pip.
- **Fix**: Add `fastapi>=0.100` and `uvicorn[standard]>=0.23` to dependencies.
- **Status**: ✅ Fixed 2026-06-08
- **Owner**: ML Platform Team

---

## CI/CD Issues

### HIGH-013: Tests Hiding Failures with `|| true` — FIXED

- **Files**: `.github/workflows/ci.yml`. The GitLab CI and CircleCI configurations were moved to `ci-cd/future/` on 2026-11-07 and no longer run.
- **Issue**: Multiple test/lint steps used `|| true`, causing pipelines to pass even when tests failed.
- **Impact**: Broken code could be merged unnoticed.
- **Fix**: Commit `c50a12f` removed `|| true` from the test and lint commands of every provider.
- The [workflow integrity check](../../scripts/factory/check_gates.py) also rejects shell fallbacks that hide errors, nonblocking jobs or steps and unpaired nonblocking Trivy reports. Required checks and code owner enforcement remain pending in [#105](backlog.md#fábrica-de-software-y-mantenimiento).
- **Status**: ✅ Fixed 2026-10-01. Verified 2026-11-07: no `|| true`, `continue-on-error`, or soft-fail options remain on test/lint steps in `.github/workflows/`.
- **Owner**: DevOps Team

---

## Chaos Engineering Review

### HIGH-014: Litmus Helm Charts Grant Cluster-wide Secret Access

- **Files**: `gitops/applications/apps/chaos/base/litmus.yaml`, `rbac.yaml`.
- **Issue**: The pinned `kubernetes-chaos` chart installs an unused `k8s-chaos-admin` account with secret mutation permissions across namespaces. The `litmus-core` operator also receives cluster-wide secret reads. Reviewing only the repository's custom RBAC misses both grants.
- **Fix**: Helm post-renderers remove the catalog administrator account, role, and binding. The operator's ClusterRole no longer grants secret reads; its namespaced RoleBinding permits reads only in `litmus`.
- **Verification**: Rendered both pinned charts and applied their post-renderers offline. Regression coverage verifies the permission removal. Effective `kubectl auth can-i` checks and experiment execution on EKS are pending.
- **Remaining scope**: This limits direct secret API access, not the powers of privileged experiment pods. Separate fault accounts and target-namespace permissions are tracked as backlog #60. Network partition remains stopped under #59.
- **Status**: Mitigated in manifests (2026-10-17); live verification pending.
- **Owner**: Platform / Security.

---

## Action Plan

| Priority | Issue | Estimated Effort | Assignee | Status |
|----------|-------|-----------------|----------|--------|
| P0 | CRIT-003: Docker executor & socket | 4h | DevSecOps | ✅ Fixed 2026-06-07 |
| P0 | CRIT-004: ArgoCD AppProject | 2h | GitOps | Corrected in manifests; verified locally 2026-10-20; EKS verification pending |
| P0 | CRIT-001 & CRIT-002: Argo Workflows TLS/Auth | 4h | Platform | ✅ Fixed 2026-06-07 |
| P1 | HIGH-005 to HIGH-007: Pin all `latest` tags | 3h | ML Platform | Corrected in code; CI/runtime verification pending |
| P1 | HIGH-011 & HIGH-012: Python fixes | 1h | ML Platform | ✅ Fixed 2026-06-08 |
| P1 | HIGH-013: Remove `\|\| true` from CI | 1h | DevOps | ✅ Fixed in `c50a12f`; verified 2026-11-07 |
| P2 | HIGH-001: Terraform S3 backend (requires AWS account) | 2h | Infrastructure | Open (needs AWS) |
| P2 | HIGH-002: Upgrade Kubernetes | 4h | Infrastructure | ✅ Fixed 2026-06-09 |
| P0 | HIGH-003: Attach the restricted node security group | 1d (needs egress decision) | Infrastructure | Reopened 2026-11-08 |
| P2 | HIGH-004: Production egress no longer hardcoded | 30min | Infrastructure | ✅ Fixed 2026-07-13; effective with HIGH-003 |
| P2 | HIGH-008: KServe HTTPS redirect | 2h | Platform | ✅ Fixed 2026-07-13 |
| P2 | HIGH-009 & HIGH-010: Grafana/Prometheus persistence | 3h | Platform | ✅ Fixed 2026-06-08 |

---

## Verification Checklist

Before marking this report as resolved:

- [x] CRIT-001: Argo Workflows `--secure=true` (corregido 2026-06-07)
- [x] CRIT-002: Argo Workflows `--auth-mode=client` (2026-10-10; el `--auth-mode=sso` de 2026-06-07 no arrancaba sin bloque `sso`)
- [x] CRIT-003: No `docker.sock` mounts, executor = `emissary` (corregido 2026-06-07)
- [x] CRIT-004: AppProject restricted to specific repos/namespaces/resources (current manifests verified 2026-10-20; effective EKS permissions pending)
- [x] HIGH-009: Grafana `emptyDir` replaced with PVC (corregido 2026-06-08)
- [x] HIGH-010: Prometheus converted to StatefulSet with PVC (corregido 2026-06-08)
- [x] HIGH-005: Feast `latest` tag pinned to `0.40.1` (corregido 2026-06-26)
- [x] HIGH-006 to HIGH-007: No `:latest` in canonical monitoring or Argo workflow templates; runtime validation remains tracked in #52/#53
- [x] HIGH-011: `python -c "import src.main"` succeeds without errors (corregido 2026-06-08)
- [x] HIGH-012: `poetry install` succeeds and `src.monitoring.monitoring_service` imports correctly (corregido 2026-06-08)
- [ ] HIGH-013: CI pipeline fails when tests fail (intentionally inject a failing test to verify)

---

*This report was generated by OpenCode AI. Update this file as issues are resolved.*

> **MEDIUM and LOW severity items** (Istio mTLS, Gatekeeper coverage, Helm charts, Terraform hardening, ML platform debt, monitoring config, CI/CD polish, product roadmap) are tracked in [`docs/project/backlog.md`](backlog.md) — the canonical backlog for non-critical work.
