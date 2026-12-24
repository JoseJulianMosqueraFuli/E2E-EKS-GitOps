#!/usr/bin/env bash
set -euo pipefail
if [[ "${GITHUB_ACTIONS:-}" != true || "${KUBE_CONTEXT:-}" != kind-mlops-e2e ]]; then
  echo "This test requires the disposable GitHub Actions kind cluster" >&2
  exit 1
fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
kc() { kubectl --context "$KUBE_CONTEXT" "$@"; }
product=products/pump-leak
evidence=test-results/serving/pump-leak
mkdir -p "$evidence"
stage=training
diagnostics() {
  local rc=$?
  if (( rc != 0 )); then
    printf 'stage=%s\n' "$stage" >> "$GITHUB_OUTPUT"
    echo "::error title=pump-leak failed during $stage::See serving-kind-evidence/pump-leak"
    kc get pods -A -l 'app.kubernetes.io/name in (pump-training,pump-cycles,pump-observer)' \
      -o 'custom-columns=POD:.metadata.name,PHASE:.status.phase,REASON:.status.reason,EXIT:.status.containerStatuses[*].state.terminated.exitCode,TERMINATED:.status.containerStatuses[*].state.terminated.reason,WAITING:.status.containerStatuses[*].state.waiting.reason' \
      | tee "$evidence/pods.txt"
  fi
  exit "$rc"
}
trap diagnostics EXIT
image="$(kc -n models get inferenceservice default-model -o jsonpath='{.spec.predictor.containers[0].image}')"

run_step() {
  local name="$1" phase
  shift
  kc -n argo-workflows create -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: pump-$name
  labels:
    app.kubernetes.io/name: pump-$name
    app.kubernetes.io/part-of: mlops-platform
spec:
  restartPolicy: Never
  activeDeadlineSeconds: 300
  automountServiceAccountToken: false
  securityContext:
    runAsNonRoot: true
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: step
      image: $image
      imagePullPolicy: IfNotPresent
      command: $(jq -cn --args '$ARGS.positional' -- "$@")
      env:
        - name: MLFLOW_ENABLE_TELEMETRY
          value: "false"
        - name: MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR
          value: "false"
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: ["ALL"]
      resources:
        requests:
          cpu: 100m
          memory: 512Mi
        limits:
          cpu: "1"
          memory: 1536Mi
      volumeMounts:
        - name: product
          mountPath: /products/pump-leak
          readOnly: true
        - name: tmp
          mountPath: /tmp
  volumes:
    - name: product
      configMap:
        name: pump-leak
    - name: tmp
      emptyDir: {}
EOF
  for _ in {1..110}; do
    phase="$(kc -n argo-workflows get pod "pump-$name" -o jsonpath='{.status.phase}')"
    case "$phase" in
      Succeeded)
        kc -n argo-workflows logs "pump-$name" --tail=1 | jq -e . > "$evidence/$name.json"
        return ;;
      Failed)
        kc -n argo-workflows logs "pump-$name" --tail=60 >&2
        return 1 ;;
    esac
    sleep 3
  done
  echo "Timed out waiting for pump-$name" >&2
  return 1
}

kc -n argo-workflows create configmap pump-leak \
  --from-file="$product/model.yaml" --from-file="$product/cycles.csv" --from-file="$product/requests.json"
run_step training python -m src.cli step run-product --spec /products/pump-leak/model.yaml \
  --work-dir /tmp/products --tracking-uri http://dev-mlflow-server.mlflow:5000
version="$(jq -er --arg sha "$GITHUB_SHA" '
  select(.model == "pump-leak" and .alias == "champion" and .git_commit == $sha
    and .predictions == [0,1]) | .version | select(test("^[1-9][0-9]{0,18}$"))
' "$evidence/training.json")"
stage=serving
kc patch --local -k scripts/e2e/kind/pump-leak --type=merge \
  -p "{\"spec\":{\"predictor\":{\"annotations\":{\"mlops-platform/model-version\":\"$version\"}}}}" \
  -o yaml | kc create -f -
kc -n models wait --for=condition=Ready inferenceservice/pump-leak --timeout=420s

stage=observer
kc create -k gitops/applications/apps/model-serving/overlays/dev-observer
if ! kc -n models wait --for=condition=complete job/pump-observer --timeout=120s; then
  kc -n models logs job/pump-observer | tee "$evidence/observer.json"
  exit 1
fi
kc -n models logs job/pump-observer > "$evidence/observer.json"

stage=cycles
run_step cycles python -c '
import json
from pathlib import Path
from src.pipelines.inspection import inspect_pump

url = "http://pump-leak-predictor.models.svc.cluster.local/invocations"
records = json.loads(Path("/products/pump-leak/requests.json").read_text())
print(json.dumps([inspect_pump(url, "DEMO-01", row, None, demo=True) for row in records]))
'
stage=verification
python3 -m scripts.factory.demo --kind-evidence "$evidence"
echo "pump-leak@champion v$version · MLflow, KServe y HTTP coinciden · 2 ciclos históricos verificados · revisión humana" >> "$GITHUB_STEP_SUMMARY"
