#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TF_DIR="$ROOT/infra/environments/dev"
PLATFORM_DIR="$ROOT/gitops/platform"
INSTALLER="$ROOT/gitops/scripts/install-gitops-controllers.sh"
DEFAULT_CLUSTER="mlops-dev-cluster"
CLEANUP_SECONDS="${WINDOW_CLEANUP_SECONDS:-600}"
EXECUTE=0
LOG="${WINDOW_LOG:-${TMPDIR:-/tmp}/aws-window-$(date -u +%Y%m%dT%H%M%SZ).log}"

usage() {
  echo "Usage: $0 {foundation|up|down|report} [--execute]" >&2
  exit 2
}

[ "$#" -ge 1 ] || usage
command="$1"
shift
for arg in "$@"; do
  case "$arg" in
    --execute) EXECUTE=1 ;;
    *) usage ;;
  esac
done

phase() {
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG"
}

run() {
  if [ "$EXECUTE" = 1 ]; then
    "$@"
  else
    printf 'dry-run:'
    printf ' %q' "$@"
    printf '\n'
  fi
}

tf_output() {
  terraform -chdir="$TF_DIR" output -json "$1"
}

window_region() {
  if [ -n "${AWS_REGION:-}" ]; then
    echo "$AWS_REGION"
  else
    tf_output platform_config | jq -r '.AWS_REGION'
  fi
}

window_cluster() {
  local name
  name="$(tf_output flux_runtime_config 2>/dev/null | jq -r '.cluster_name // empty' || true)"
  echo "${name:-$DEFAULT_CLUSTER}"
}

write_config() {
  local flux_base="$PLATFORM_DIR/flux.env.example"
  [ -f "$PLATFORM_DIR/flux.env" ] && flux_base="$PLATFORM_DIR/flux.env"
  tf_output platform_config | jq -r 'to_entries[] | "\(.key)=\(.value)"' >"$PLATFORM_DIR/aws.env.tmp"
  mv "$PLATFORM_DIR/aws.env.tmp" "$PLATFORM_DIR/aws.env"
  python3 "$ROOT/gitops/scripts/validate-aws-config.py" "$PLATFORM_DIR/aws.env"
  tf_output flux_runtime_config | jq -r --rawfile base "$flux_base" '
    . as $values
    | $base | split("\n") | map(select(test("=")))
    | map((split("=")[0]) as $key
        | if $values[$key] != null then "\($key)=\($values[$key])" else . end)
    | .[]' >"$PLATFORM_DIR/flux.env.tmp"
  mv "$PLATFORM_DIR/flux.env.tmp" "$PLATFORM_DIR/flux.env"
  python3 "$ROOT/gitops/scripts/validate-flux-config.py" "$PLATFORM_DIR/flux.env"
}

cluster_reachable() {
  kubectl --context "$1" get --raw /readyz >/dev/null 2>&1
}

has_resource() {
  kubectl --context "$1" api-resources -o name 2>/dev/null | grep -qx "$2"
}

count_applications() {
  kubectl --context "$1" -n argocd get applications.argoproj.io -o json | jq '.items | length'
}

count_ebs_volumes() {
  kubectl --context "$1" get pv -o json \
    | jq '[.items[] | select(.spec.csi.driver == "ebs.csi.aws.com")] | length'
}

wait_for_zero() {
  local description="$1" timeout="$2" deadline count
  shift 2
  deadline=$((SECONDS + timeout))
  while :; do
    count="$("$@")"
    [ "$count" = 0 ] && return 0
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "Timed out waiting for $description: $count left" >&2
      return 1
    fi
    sleep 10
  done
}

aws_or_missing() {
  local output
  if output="$("$@" 2>&1)"; then
    printf '%s\n' "${output:-  none}"
  elif grep -q ResourceNotFoundException <<<"$output"; then
    echo "  none"
  else
    echo "$output" >&2
    return 1
  fi
}

report() {
  local region="$1" cluster="$2"
  echo "EKS cluster $cluster:"
  aws_or_missing aws eks describe-cluster --region "$region" --name "$cluster" \
    --query cluster.status --output text
  echo "Unattached EBS volumes (all in the region; PVC name when the CSI driver tagged it):"
  aws_or_missing aws ec2 describe-volumes --region "$region" \
    --filters Name=status,Values=available \
    --query 'Volumes[].[VolumeId,Size,CreateTime,Tags[?Key==`kubernetes.io/created-for/pvc/name`]|[0].Value]' \
    --output text
  echo "NAT gateways tagged Environment=dev:"
  aws_or_missing aws ec2 describe-nat-gateways --region "$region" \
    --filter Name=tag:Environment,Values=dev Name=state,Values=pending,available,deleting \
    --query 'NatGateways[].[NatGatewayId,State]' --output text
  echo "Unassociated Elastic IPs:"
  aws_or_missing aws ec2 describe-addresses --region "$region" \
    --query 'Addresses[?AssociationId==null].[AllocationId,PublicIp]' --output text
  echo "Control plane log groups:"
  aws_or_missing aws logs describe-log-groups --region "$region" \
    --log-group-name-prefix "/aws/eks/$cluster/" --query 'logGroups[].logGroupName' --output text
}

foundation() {
  phase "foundation: apply with cluster_enabled=false"
  run terraform -chdir="$TF_DIR" apply -var cluster_enabled=false
}

up() {
  phase "up: apply with cluster_enabled=true"
  run terraform -chdir="$TF_DIR" apply -var cluster_enabled=true
  if [ "$EXECUTE" != 1 ]; then
    echo "dry-run: write gitops/platform/aws.env and gitops/platform/flux.env from the Terraform outputs"
    echo "dry-run: update kubeconfig, then run install, reconcile and applications with $INSTALLER"
    return
  fi
  local region cluster
  region="$(window_region)"
  cluster="$(window_cluster)"
  phase "up: kubeconfig for $cluster"
  aws eks update-kubeconfig --region "$region" --name "$cluster" --alias "$cluster"
  phase "up: platform configuration from Terraform outputs"
  write_config
  phase "up: Flux and ArgoCD controllers"
  ENVIRONMENT=dev KUBE_CONTEXT="$cluster" bash "$INSTALLER" install
  phase "up: Flux reconciliation"
  ENVIRONMENT=dev KUBE_CONTEXT="$cluster" FLUX_CONFIG_FILE="$PLATFORM_DIR/flux.env" \
    bash "$INSTALLER" reconcile
  phase "up: ArgoCD applications"
  ENVIRONMENT=dev KUBE_CONTEXT="$cluster" bash "$INSTALLER" applications
  phase "up: done"
}

seconds_until() {
  local left=$(($1 - SECONDS))
  [ "$left" -gt 0 ] && echo "$left" || echo 1
}

kubernetes_cleanup() {
  local cluster="$1" status=0 deadline apps_deadline
  deadline=$((SECONDS + CLEANUP_SECONDS))
  apps_deadline=$((SECONDS + CLEANUP_SECONDS / 2))
  if [ "$EXECUTE" = 1 ] && ! cluster_reachable "$cluster"; then
    phase "down: $cluster is unreachable"
    return 1
  fi
  phase "down: delete ArgoCD applications (cleanup budget ${CLEANUP_SECONDS}s)"
  if [ "$EXECUTE" != 1 ] || has_resource "$cluster" applicationsets.argoproj.io; then
    run kubectl --context "$cluster" -n argocd delete applicationset mlops-applications \
      --ignore-not-found --wait=true --timeout="$(seconds_until "$apps_deadline")s" || status=1
    if [ "$EXECUTE" = 1 ]; then
      wait_for_zero "ArgoCD applications" "$(seconds_until "$apps_deadline")" \
        count_applications "$cluster" || status=1
    fi
  fi
  phase "down: delete PersistentVolumeClaims"
  run kubectl --context "$cluster" delete pvc --all --all-namespaces --wait=true \
    --timeout="$(seconds_until "$deadline")s" || status=1
  if [ "$EXECUTE" = 1 ]; then
    wait_for_zero "EBS-backed PersistentVolumes" "$(seconds_until "$deadline")" \
      count_ebs_volumes "$cluster" || status=1
  else
    echo "dry-run: wait until no PersistentVolume uses ebs.csi.aws.com"
  fi
  return "$status"
}

down() {
  local region="${AWS_REGION:-AWS_REGION}" cluster="$DEFAULT_CLUSTER"
  if [ "$EXECUTE" = 1 ]; then
    region="$(window_region)"
    cluster="$(window_cluster)"
  fi
  if ! kubernetes_cleanup "$cluster"; then
    phase "down: Kubernetes cleanup incomplete; continuing so billing stops, check the report for volumes"
  fi
  phase "down: apply with cluster_enabled=false"
  run terraform -chdir="$TF_DIR" apply -var cluster_enabled=false
  phase "down: delete the control plane log group"
  if [ "$EXECUTE" = 1 ]; then
    aws_or_missing aws logs delete-log-group --region "$region" \
      --log-group-name "/aws/eks/$cluster/cluster"
  else
    run aws logs delete-log-group --region "$region" --log-group-name "/aws/eks/$cluster/cluster"
  fi
  phase "down: billable leftovers"
  run report "$region" "$cluster"
}

case "$command" in
  foundation) foundation ;;
  up) up ;;
  down) down ;;
  report) report "$(window_region)" "$(window_cluster)" ;;
  *) usage ;;
esac
echo "Timeline: $LOG"
