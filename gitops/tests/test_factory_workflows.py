import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
OBSERVER = ROOT / "gitops/applications/apps/model-serving/overlays/dev-observer"

with patch.object(sys, "path", [str(ROOT), *sys.path]):
    from scripts.factory import flow


def test_factory_issue_labels_and_verification_match_the_parser() -> None:
    form = yaml.safe_load((ROOT / ".github/ISSUE_TEMPLATE/factory.yml").read_text())
    assert tuple(field["attributes"]["label"] for field in form["body"]) == flow.HEADINGS
    targets = form["body"][-1]["attributes"]["options"]
    assert set(targets) == {"make test-products", "make test-unit"}
    workflow = yaml.safe_load((WORKFLOWS / "factory-build.yml").read_text())
    jobs = workflow["jobs"]
    assert workflow["permissions"] == {"contents": "read"}
    assert "github.repository_owner" in jobs["propose"]["if"]
    assert "factory:build" in jobs["propose"]["if"]
    assert jobs["verify"]["needs"] == "propose"
    verify = json.dumps(jobs["verify"])
    assert all(target in verify for target in targets)
    assert "secrets." not in verify and "environment" not in jobs["verify"]
    assert set(jobs["publish"]["needs"]) == {"propose", "verify"}
    assert "prepare-publication" in json.dumps(jobs["publish"])
    assert "gh pr create --draft" in json.dumps(jobs["publish"])
    for job in jobs.values():
        assert job["steps"][0]["with"]["persist-credentials"] is False


def test_review_uses_base_code_and_has_no_write_permissions() -> None:
    jobs = yaml.safe_load((WORKFLOWS / "factory-review.yml").read_text())["jobs"]
    review = jobs["review"]
    assert review["needs"] == "gates"
    assert set(review["strategy"]["matrix"]["role"]) == set(flow.agent.REVIEWERS)
    assert set(review["permissions"].values()) == {"read"}
    assert review["steps"][0]["with"]["ref"] == "${{ github.event.pull_request.base.sha }}"
    assert "FACTORY_BOT" in review["if"]
    assert "head.repo.full_name == github.repository" in review["if"]
    assert "trusted/scripts/factory/check_gates.py --root candidate" in json.dumps(jobs["gates"])


@pytest.mark.parametrize(
    ("gates", "review", "branch", "accepted"),
    [
        ("success", "skipped", "fix/typo", True),
        ("success", "success", "factory/1-2-abc", True),
        ("success", "skipped", "factory/1-2-abc", False),
        ("success", "failure", "factory/1-2-abc", False),
        ("success", "cancelled", "factory/1-2-abc", False),
        ("failure", "skipped", "fix/typo", False),
        ("failure", "success", "factory/1-2-abc", False),
        ("cancelled", "skipped", "fix/typo", False),
        ("", "", "fix/typo", False),
    ],
)
def test_one_required_check_reports_on_every_pull_request(
    gates: str, review: str, branch: str, accepted: bool
) -> None:
    jobs = yaml.safe_load((WORKFLOWS / "factory-review.yml").read_text())["jobs"]
    verdict = jobs["verdict"]
    assert verdict["name"] == "Factory verdict"
    assert verdict["if"] == "always()"
    assert set(verdict["needs"]) == set(jobs) - {"verdict"}
    assert verdict["permissions"] == {}
    assert "strategy" not in verdict and "environment" not in verdict
    (step,) = verdict["steps"]
    assert step["env"] == {
        "GATES": "${{ needs.gates.result }}",
        "REVIEW": "${{ needs.review.result }}",
    }
    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env={"GATES": gates, "REVIEW": review, "GITHUB_HEAD_REF": branch},
        capture_output=True,
        timeout=15,
    )
    assert (result.returncode == 0) is accepted


def test_observer_can_only_read_the_named_service_and_runs_offline(tmp_path: Path) -> None:
    output = subprocess.check_output(["kustomize", "build", OBSERVER], text=True)
    resources = {item["kind"]: item for item in yaml.safe_load_all(output)}
    assert set(resources) == {"ServiceAccount", "Role", "RoleBinding", "Job", "ConfigMap"}
    assert all(item["metadata"]["namespace"] == "models" for item in resources.values())
    assert resources["Role"]["rules"] == [
        {
            "apiGroups": ["serving.kserve.io"],
            "resources": ["inferenceservices"],
            "resourceNames": ["pump-leak"],
            "verbs": ["get"],
        }
    ]
    assert resources["RoleBinding"]["roleRef"]["name"] == resources["Role"]["metadata"]["name"]
    pod = resources["Job"]["spec"]["template"]["spec"]
    assert pod["serviceAccountName"] == resources["ServiceAccount"]["metadata"]["name"]
    assert pod["volumes"][0]["configMap"]["name"] == resources["ConfigMap"]["metadata"]["name"]
    container = pod["containers"][0]
    assert container["args"] == ["--context", "in-cluster"]
    assert "AWS_REGION" not in container["image"] and "AWS_ACCOUNT_ID" not in container["image"]
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    module = tmp_path / "scripts/factory"
    module.mkdir(parents=True)
    sources = resources["ConfigMap"]["data"]
    assert set(sources) == {"agent.py", "collect.py", "observe.py"}
    for name, code in sources.items():
        (module / name).write_text(code)
    result = subprocess.run(
        [sys.executable, *container["command"][1:], *container["args"]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["fuentes"]["kserve"] == "credenciales_ausentes"
    assert report["fuentes"]["argocd"] == "no_consultada"
    assert report["estado_servicio"] == "desconocido"
    assert report["estado_riesgo"] == "sin_lectura"
    assert report["requiere_revision_humana"]


def test_kind_training_reserves_cpu_for_the_running_predictor() -> None:
    workflow = subprocess.check_output(
        [
            "bash",
            "-euc",
            """
            source scripts/e2e/workflow-helpers.sh
            kc() { cat; }
            MODEL_NAME=default-model
            submit_training -1.0 s3://mlops-curated-data/training/data.csv
            """,
        ],
        cwd=ROOT,
        text=True,
    )
    spec = yaml.safe_load(workflow)["spec"]
    assert spec["workflowTemplateRef"]["name"] == "model-training-template"
    assert yaml.safe_load(spec["podSpecPatch"]) == {
        "containers": [{"name": "main", "resources": {"requests": {"cpu": "250m"}}}]
    }


def test_kind_registration_checks_both_versions_on_the_register_node() -> None:
    node = {
        "displayName": "register-model",
        "outputs": {
            "parameters": [
                {"name": "model-version", "value": "3"},
                {"name": "previous-version", "value": "2"},
            ]
        },
    }
    workflow = json.dumps({"status": {"nodes": {"e2e-train-123": node}}})
    for current, previous, expected in [("3", "2", 0), ("4", "2", 1), ("3", "1", 1)]:
        result = subprocess.run(
            [
                "bash",
                "-euc",
                """
                source scripts/e2e/workflow-helpers.sh
                workflow=$1
                kc() { echo "$workflow"; }
                expect_registration workflow.argoproj.io/e2e-train "$2" "$3"
                """,
                "bash",
                workflow,
                current,
                previous,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode == expected, result.stdout + result.stderr


def test_pump_rehearsal_keeps_dev_predictor_and_reuses_its_serving_contract() -> None:
    overlays = OBSERVER.parent
    dev = subprocess.check_output(["kustomize", "build", overlays / "dev"], text=True)
    original = next(item for item in yaml.safe_load_all(dev) if item["kind"] == "InferenceService")
    assert original["metadata"]["name"] == "default-model"
    predictor = original["spec"]["predictor"]
    args = predictor["containers"][0]["args"]
    assert args[args.index("--model-name") + 1] == "default-model"
    args[args.index("--model-name") + 1] = "pump-leak"
    rendered = subprocess.check_output(
        ["kustomize", "build", ROOT / "scripts/e2e/kind/pump-leak"], text=True
    )
    pump = yaml.safe_load(rendered)
    assert pump["kind"] == "InferenceService"
    assert pump["metadata"]["name"] == "pump-leak"
    assert pump["metadata"]["namespace"] == "models"
    assert pump["spec"]["predictor"] == predictor


def test_pump_rehearsal_follows_rollback_and_only_runs_in_ci() -> None:
    workflow = yaml.safe_load((WORKFLOWS / "e2e-kind.yml").read_text())
    steps = workflow["jobs"]["smoke"]["steps"]
    commands = [step.get("run") for step in steps]
    assert commands.index("make e2e-kind-serve") < commands.index("make e2e-kind-product")
    assert commands.index("make e2e-kind-product") < commands.index("make e2e-kind-triage")
    runtime = yaml.safe_load((ROOT / "scripts/e2e/kind/pump-triage/job.yaml").read_text())
    image = runtime["spec"]["template"]["spec"]["initContainers"][1]["image"]
    build = next(step for step in steps if step.get("with", {}).get("tags") == image)
    scan = next(step for step in steps if step.get("with", {}).get("image-ref") == image)
    assert build["with"]["load"] is True and not build["with"].get("push")
    assert scan["uses"].startswith("aquasecurity/trivy-action@")
    assert scan["with"]["exit-code"] == "1"
    assert steps.index(build) < steps.index(scan) < commands.index("make e2e-kind-triage")
    assert any("kind load docker-image" in cmd and image in cmd for cmd in commands if cmd)
    assert any(
        step.get("with", {}).get("build-args") == "GIT_COMMIT=${{ github.sha }}" for step in steps
    )
    for context in ("kind-mlops-e2e", "kind-other"):
        for script in ("kind-product.sh", "kind-triage.sh"):
            blocked = subprocess.run(
                ["bash", ROOT / "scripts/e2e" / script],
                env={
                    "KUBE_CONTEXT": context,
                    "GITHUB_ACTIONS": str(context == "kind-other").lower(),
                },
                capture_output=True,
                text=True,
            )
            assert blocked.returncode == 1
            assert "disposable GitHub Actions kind cluster" in blocked.stderr
