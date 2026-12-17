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
CHURN = ROOT / "products" / "churn"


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


def test_churn_serves_and_keeps_champion_after_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = f"sqlite:///{tmp_path}/mlflow.db"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.setenv("MLFLOW_REGISTRY_URI", uri)
    monkeypatch.chdir(tmp_path)

    first = _run_product(CHURN / "model.yaml", tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr

    registry = mlflow.MlflowClient()
    champion = registry.get_model_version_by_alias("churn", "champion")
    app, version = serving.build_app("churn")
    assert version == str(champion.version)
    records = json.loads((CHURN / "requests.json").read_text())
    with TestClient(app) as client:
        response = client.post("/invocations", json={"dataframe_records": records})
        assert response.status_code == 200, response.text
        assert response.json()["predictions"] == [0, 1]
        assert response.headers["X-Model-Name"] == "churn"
        assert response.headers["X-Model-Version"] == version

        incomplete = records[0].copy()
        del incomplete["contract"]
        invalid = client.post("/invocations", json={"dataframe_records": [incomplete]})
        assert invalid.status_code == 400

    spec = shutil.copytree(CHURN, tmp_path / "products" / "churn") / "model.yaml"
    product = yaml.safe_load(spec.read_text())
    product["evaluation"]["min_score"] = 1.0
    spec.write_text(yaml.safe_dump(product))
    rejected = _run_product(spec, tmp_path)
    assert rejected.returncode != 0, rejected.stdout + rejected.stderr

    experiment = registry.get_run(champion.run_id).info.experiment_id
    runs = registry.search_runs([experiment], filter_string="tags.approved = 'false'")
    assert len(runs) == 1, rejected.stdout + rejected.stderr
    report = mlflow.artifacts.load_dict(f"runs:/{runs[0].info.run_id}/evaluation.json")
    assert report["thresholds"]["min_score"] == 1.0
    assert report["metrics"][report["primary_metric"]] < 1.0
    assert report["champion"]["version"] == version
    assert registry.get_model_version_by_alias("churn", "champion").version == champion.version
    versions = registry.search_model_versions("name = 'churn'")
    assert [v.version for v in versions] == [champion.version]
