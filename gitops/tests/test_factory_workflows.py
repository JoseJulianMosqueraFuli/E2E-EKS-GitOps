import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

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
    result = subprocess.check_output(
        [sys.executable, *container["command"][1:]], cwd=tmp_path, text=True
    )
    report = json.loads(result)
    assert report["estado_riesgo"] == "sin_lectura"
    assert report["requiere_revision_humana"]
