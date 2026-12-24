import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    from scripts.factory import cycle, flow


def test_order_only_changes_weights_in_disposable_copy(tmp_path: Path) -> None:
    root = tmp_path.resolve() / "base"
    (root / cycle.MODEL).parent.mkdir(parents=True)
    original = "hyperparameters:\n  random_state: 42\nevaluation:\n  min_recall: 0.9\n"
    (root / cycle.MODEL).write_text(original)
    (root / cycle.ISSUE).write_text((ROOT / cycle.ISSUE).read_text())
    for file in ("cycles.csv", "requests.json"):
        (root / cycle.MODEL.with_name(file)).write_text(file)
    fingerprint, diff = cycle.prepare(root, tmp_path.resolve())
    assert (root / cycle.MODEL).read_text() == original
    assert fingerprint == flow.fingerprint((ROOT / cycle.ISSUE).read_text())
    assert "+  class_weight: balanced" in diff
    expected = yaml.safe_load(original)
    expected["hyperparameters"]["class_weight"] = "balanced"
    assert yaml.safe_load((tmp_path / cycle.MODEL).read_text()) == expected
    for file in ("cycles.csv", "requests.json"):
        path = cycle.MODEL.with_name(file)
        assert (root / path).read_bytes() == (tmp_path / path).read_bytes()


def test_experiment_distinguishes_ties_from_improvements() -> None:
    base = dict(
        dataset_sha256="same",
        metric="f1_score",
        version="1",
        predictions=[0, 1],
        score=0.91,
        positive_recall=0.92,
        positive_precision=0.9,
    )
    candidate = dict(base, version="2")
    assert cycle.compare(base, candidate)["sensibilidad"] == "empate"
    assert cycle.compare(base, dict(candidate, positive_recall=0.93))["sensibilidad"] == "mejora"
    assert cycle.compare(base, dict(candidate, positive_recall=0.91))["sensibilidad"] == "retroceso"
    for change in (dict(dataset_sha256="other"), dict(version="1"), dict(predictions=[0, 0])):
        with pytest.raises(ValueError):
            cycle.compare(base, {**candidate, **change})


@pytest.mark.parametrize(
    "stage,phase,hint",
    [
        ("training", "", "MLflow"),
        ("backup", "", "PostgreSQL"),
        ("chaos", "", "chaos-kind-evidence"),
        ("serving", "", "KServe"),
        ("product", "training", "pump-training"),
        ("product", "observer", "Ready"),
        ("product", "serving", "training.json"),
        ("product", "cycles", "cycles.json"),
        ("product", "verification", "SHA"),
        ("triage", "", "triage-status.json"),
        ("setup", "", "imágenes"),
        ("evidence", "", "artefactos"),
        ("", "arbitrary text", "sin confirmar"),
    ],
)
def test_kind_failure_report_is_read_only_and_preserves_the_failure(
    tmp_path: Path, stage: str, phase: str, hint: str
) -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/e2e-kind.yml").read_text())["jobs"]
    job = jobs["diagnose"]
    assert job["if"] == "failure()" and job["needs"] == "smoke"
    assert job["permissions"] == {}
    assert "secrets." not in json.dumps(job)
    assert "continue-on-error" not in jobs["smoke"]
    (step,) = job["steps"]
    assert step["env"]["PUMP"] == "${{ needs.smoke.outputs.pump }}"
    assert step["env"]["STAGE"] == "${{ needs.smoke.outputs.stage }}"
    source = jobs["smoke"]["outputs"]
    assert source["pump"] == "${{ steps.product.outputs.stage }}"
    for item in jobs["smoke"]["steps"]:
        if item.get("run", "").startswith("make e2e-kind-"):
            assert f"steps.{item['id']}.outcome == 'failure'" in source["stage"]
    output = tmp_path / "summary.md"
    env = {
        "PATH": os.environ["PATH"],
        "STAGE": stage,
        "PUMP": phase,
        "GITHUB_STEP_SUMMARY": str(output),
    }
    subprocess.run(["bash", "-e", "-c", step["run"]], check=True, env=env, cwd=tmp_path)
    assert hint in output.read_text()
    assert "arbitrary text" not in output.read_text()
    assert "no demuestra una avería" in output.read_text()
