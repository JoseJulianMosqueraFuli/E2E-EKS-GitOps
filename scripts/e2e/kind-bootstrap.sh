#!/usr/bin/env bash
set -euo pipefail
[ "${GITHUB_ACTIONS:-}" = true ] || { echo "This test runs only in GitHub Actions" >&2; exit 1; }
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CONTEXT="${KUBE_CONTEXT:-kind-mlops-e2e}"
case "$CONTEXT" in kind-*) ;; *) echo "A disposable kind context is required" >&2; exit 1 ;; esac
REF="${BOOTSTRAP_REF:-${GITHUB_HEAD_REF:-${GITHUB_REF_NAME:-main}}}"
INSTALLER="${ROOT}/gitops/scripts/install-gitops-controllers.sh"
EXPECTED_APPS="argo-workflows-dev external-secrets-dev kserve-dev mlflow-dev model-serving-dev"
FAKE_ACCOUNT="111111111111"
STAGE="setup"
kc() { kubectl --context "$CONTEXT" "$@"; }
log() { STAGE="$*"; echo "=== $*"; }

artifacts="${ROOT}/test-results/bootstrap"
mkdir -p "$artifacts"
diagnostics() {
  rc=$?
  [ "$rc" -eq 0 ] || echo "::error title=bootstrap e2e failed at: ${STAGE}::see the bootstrap-kind-evidence artifact"
  kc get pods -A -o wide > "$artifacts/pods.txt" || true
  kc get events -A --sort-by=.lastTimestamp > "$artifacts/events.txt" || true
  kc get gitrepositories,kustomizations,helmrepositories,helmreleases -A -o yaml > "$artifacts/flux.yaml" || true
  kc -n argocd get applicationsets,applications,appprojects -o yaml > "$artifacts/argocd.yaml" || true
  kc -n argocd logs deployment/argocd-repo-server --all-containers --tail=300 > "$artifacts/repo-server.log" 2>&1 || true
  exit "$rc"
}
trap diagnostics EXIT

workdir="$(mktemp -d)"
printf 'AWS_ACCOUNT_ID=%s\nAWS_REGION=us-east-1\n' "$FAKE_ACCOUNT" > "$workdir/aws.env"
while IFS='=' read -r key value; do
  case "$key" in
    aws_account_id) value="$FAKE_ACCOUNT" ;;
    region) value="us-east-1" ;;
    cluster_name) value="mlops-dev-cluster" ;;
    vpc_id) value="vpc-kind" ;;
    kms_key_id) value="arn:aws:kms:us-east-1:${FAKE_ACCOUNT}:key/kind" ;;
    *_irsa_role) value="arn:aws:iam::${FAKE_ACCOUNT}:role/kind" ;;
  esac
  printf '%s=%s\n' "$key" "$value"
done < "${ROOT}/gitops/platform/flux.env.example" > "$workdir/flux.env"
python3 "${ROOT}/gitops/scripts/validate-flux-config.py" "$workdir/flux.env"

log "install Flux and ArgoCD"
AWS_CONFIG_FILE="$workdir/aws.env" ENVIRONMENT=dev KUBE_CONTEXT="$CONTEXT" bash "$INSTALLER" install

log "apply the dev Flux layers from ${REF}"
kc -n flux-system create configmap platform-runtime-config --from-env-file="$workdir/flux.env" \
  --dry-run=client -o yaml | kc apply -f -
kc apply -k "${ROOT}/gitops/infrastructure/clusters/dev/config"
overlay="${artifacts}/flux-overlay"
mkdir -p "$overlay"
cat > "$overlay/kustomization.yaml" <<EOF
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ../../../gitops/infrastructure/clusters/dev/infrastructure
patches:
  - target:
      kind: GitRepository
    patch: |
      - op: replace
        path: /spec/ref
        value:
          branch: "${REF}"
EOF
kc apply -k "$overlay"
for layer in infrastructure-controllers infrastructure-security infrastructure-addons infrastructure-networking; do
  log "wait for Flux layer ${layer}"
  kc -n flux-system wait --for=condition=Ready "kustomization/${layer}" --timeout=900s
done
kc get storageclass gp3

log "generate the dev ArgoCD applications from ${REF}"
ENVIRONMENT=dev KUBE_CONTEXT="$CONTEXT" bash "$INSTALLER" applications
kc -n argocd patch applicationset mlops-applications --type json -p \
  "[{\"op\":\"replace\",\"path\":\"/spec/generators/0/matrix/generators/1/list/elements/0/branch\",\"value\":\"${REF}\"}]"

log "wait for ArgoCD to render every dev application"
deadline=$((SECONDS + 900))
while :; do
  summary="$(kc -n argocd get applications.argoproj.io -o json | jq -r --arg ref "$REF" --arg expected "$EXPECTED_APPS" '
    [.items[] | {
      name: .metadata.name,
      revision: .spec.source.targetRevision,
      sync: (.status.sync.status // "Unknown"),
      errors: [(.status.conditions // [])[] | select(.type == "ComparisonError" or .type == "InvalidSpecError") | .message]
    }] as $apps
    | ($apps | map(.name) | sort | join(" ")) as $names
    | if $names == $expected
         and all($apps[]; .revision == $ref and (.sync == "Synced" or .sync == "OutOfSync") and (.errors | length) == 0)
      then "ready"
      else ($apps | map("\(.name) revision=\(.revision) sync=\(.sync) errors=\(.errors | join("; "))") | join("\n"))
      end')"
  [ "$summary" = ready ] && break
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "$summary" >&2
    exit 1
  fi
  sleep 15
done
kc -n argocd get applications.argoproj.io
echo "Dev bootstrap rendered from ${REF}: Flux layers ready and ${EXPECTED_APPS} generated without comparison errors"
