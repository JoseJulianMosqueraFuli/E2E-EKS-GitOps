import json
import shutil
import subprocess
import sys
from pathlib import Path

import mlflow
import pytest
import yaml
from fastapi.testclient import TestClient

from src.pipelines import serving

ROOT = Path(__file__).resolve().parents[2]
PUMP = ROOT / "products" / "pump-leak"


def test_maintenance_contract() -> None:
    spec = yaml.safe_load((PUMP / "model.yaml").read_text())
    assert spec["split"] == "chronological"
    assert spec["dataset"] == "cycles.csv"
    assert spec["sample_requests"] == "requests.json"
    assert spec["target"] == "pump_leak"
    assert spec["evaluation"]["metric"] == "f1_score"
    for key in ("min_score", "min_recall", "min_precision"):
        assert spec["evaluation"][key] >= 0.90


def _run_product(spec: Path, work_dir: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "src.cli",
            "step",
            "run-product",
            "--spec",
            spec,
            "--work-dir",
            work_dir,
        ],
        cwd=ROOT / "ml-platform",
        capture_output=True,
        text=True,
        timeout=180,
    )


def test_pump_leak_serves_and_keeps_champion_after_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = f"sqlite:///{tmp_path}/mlflow.db"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.setenv("MLFLOW_REGISTRY_URI", uri)
    monkeypatch.chdir(tmp_path)

    first = _run_product(PUMP / "model.yaml", tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr

    summary = tmp_path / "pump-leak/latest.json"
    result = json.loads(summary.read_text())
    assert result["score"] > result["baseline"]
    assert min(result["score"], result["positive_precision"], result["positive_recall"]) >= 0.9
    assert result["predictions"] == [0, 1]
    registry = mlflow.MlflowClient()
    champion = registry.get_model_version_by_alias("pump-leak", "champion")
    app, version = serving.build_app("pump-leak")
    assert version == str(champion.version)
    records = json.loads((PUMP / "requests.json").read_text())
    with TestClient(app) as client:
        response = client.post("/invocations", json={"dataframe_records": records})
        assert response.status_code == 200, response.text
        assert response.json()["predictions"] == [0, 1]
        assert response.headers["X-Model-Name"] == "pump-leak"
        assert response.headers["X-Model-Version"] == version

        incomplete = records[0].copy()
        del incomplete["flow_mean_l_min"]
        invalid = client.post("/invocations", json={"dataframe_records": [incomplete]})
        assert invalid.status_code == 400

    spec = shutil.copytree(PUMP, tmp_path / "products" / "pump-leak") / "model.yaml"
    product = yaml.safe_load(spec.read_text())
    product["evaluation"]["min_improvement"] = 0.01
    spec.write_text(yaml.safe_dump(product))
    rejected = _run_product(spec, tmp_path)
    assert rejected.returncode != 0, rejected.stdout + rejected.stderr

    experiment = registry.get_run(champion.run_id).info.experiment_id
    runs = registry.search_runs([experiment], filter_string="tags.approved = 'false'")
    assert len(runs) == 1, rejected.stdout + rejected.stderr
    report = mlflow.artifacts.load_dict(f"runs:/{runs[0].info.run_id}/evaluation.json")
    assert report["thresholds"]["min_improvement"] == 0.01
    assert "does not beat" in report["reasons"][0]
    assert report["champion"]["version"] == version
    assert registry.get_model_version_by_alias("pump-leak", "champion").version == champion.version
    versions = registry.search_model_versions("name = 'pump-leak'")
    assert [v.version for v in versions] == [champion.version]
    assert json.loads(summary.read_text()) == result
