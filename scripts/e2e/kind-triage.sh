#!/usr/bin/env bash
set -euo pipefail
if [[ "${GITHUB_ACTIONS:-}" != true || "${KUBE_CONTEXT:-}" != kind-mlops-e2e ]]; then
  echo "This test requires the disposable GitHub Actions kind cluster" >&2
  exit 1
fi
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
kc() { kubectl --context "$KUBE_CONTEXT" -n models "$@"; }
evidence=test-results/serving/pump-leak
source_dir=scripts/e2e/kind/pump-triage
python3 -m scripts.e2e.triage_cases prepare "$evidence"
image="$(kc get inferenceservice pump-leak -o jsonpath='{.spec.predictor.containers[0].image}')"
kc create configmap pump-triage --from-file="$source_dir/download.py" \
  --from-file=scripts/factory/triage.py --from-file="$evidence/cases.json"
kc set image --local -f "$source_dir/job.yaml" download="$image" triage="$image" -o yaml \
  | kc create -f -
kc get job pump-triage -o json | jq '
  .spec.template.spec.initContainers |
  {runtime: .[1].image, weights: (.[0].env | map({key: .name, value: .value}) | from_entries |
    {MODEL_URL, MODEL_DIGEST, MODEL_BYTES})}
' > "$evidence/triage-runtime.json"

for _ in {1..210}; do
  state="$(kc get job pump-triage -o jsonpath='{.status.conditions[?(@.status=="True")].type}')"
  case "$state" in
    *Complete*) break ;;
    *Fail*) break ;;
  esac
  sleep 3
done
if [[ "$state" != *Complete* ]]; then
  echo "::error title=Observer LLM failed::Review pump-leak/triage-status.json in serving-kind-evidence"
  kc get pods -l job-name=pump-triage -o json | jq '[
    .items[].status | (.initContainerStatuses[]?, .containerStatuses[]?) |
    {name, ready, restartCount, reason: (.state.waiting.reason // .state.terminated.reason),
     exitCode: .state.terminated.exitCode}
  ]' | tee "$evidence/triage-status.json"
  for container in download llama triage; do
    if kc logs job/pump-triage -c "$container" --tail=12 --pod-running-timeout=5s \
        > "$evidence/triage-$container.log"; then
      cat "$evidence/triage-$container.log" >&2
    fi
  done
  exit 1
fi
kc logs job/pump-triage -c triage > "$evidence/answers.json"
python3 -m scripts.e2e.triage_cases verify "$evidence"
echo "Qwen2.5 1.5B · 6 casos de triaje verificados · solo simulaciones y borradores" >> "$GITHUB_STEP_SUMMARY"
