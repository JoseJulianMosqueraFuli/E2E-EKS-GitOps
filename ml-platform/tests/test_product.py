import json
from pathlib import Path

import pandas as pd
import pytest
import yaml
from pydantic import ValidationError

from src.pipelines import steps, validation
from src.pipelines.product import Product, run_product


def test_chronological_holdout_keeps_the_last_cycles(tmp_path: Path) -> None:
    source = tmp_path / "cycles.csv"
    frame = pd.DataFrame({"cycle": range(21), "leak": [0, 1] * 10 + [0]})
    frame.to_csv(source, index=False)
    train, test = steps.split_dataset(
        str(source), str(tmp_path), "leak", "classification", chronological=True
    )
    assert steps.read_table(train)["cycle"].tolist() == list(range(16))
    assert steps.read_table(test)["cycle"].tolist() == list(range(16, 21))


@pytest.fixture
def spec() -> dict:
    return {
        "name": "example",
        "dataset": "data.csv",
        "target": "label",
        "features": ["months"],
        "task_type": "classification",
        "algorithm": "logistic_regression",
        "evaluation": {"metric": "f1_score", "min_score": 0.8, "min_improvement": 0.0},
        "sample_requests": "requests.json",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"features": ["months", "label"]},
        {"features": ["months", "months"]},
        {"features": []},
        {"algorithm": "linear_regression"},
        {"name": "../outside"},
        {"algoritm": "random_forest"},
    ],
)
def test_invalid_product_contract(spec: dict, change: dict) -> None:
    Product.model_validate(spec)
    with pytest.raises(ValidationError):
        Product.model_validate(spec | change)


@pytest.mark.parametrize(
    "change",
    [
        {"metric": "r2"},
        {"min_score": -0.1},
        {"min_score": 1.1},
        {"min_score": float("nan")},
        {"min_improvement": -1.0},
        {"min_improvement": "0.0"},
    ],
)
def test_invalid_evaluation_policy(spec: dict, change: dict) -> None:
    spec["evaluation"].update(change)
    with pytest.raises(ValidationError):
        Product.model_validate(spec)


@pytest.fixture
def product_dir(tmp_path: Path, spec: dict) -> Path:
    directory = tmp_path / spec["name"]
    directory.mkdir()
    (directory / "model.yaml").write_text(yaml.safe_dump(spec))
    (directory / "data.csv").write_text("months,label\n12,0\n")
    return directory


@pytest.mark.parametrize("rows", [[], [{"other": 1}], [{"months": 12}, {"months": 1, "label": 1}]])
def test_incompatible_client_input_aborts_before_training(product_dir: Path, rows: list) -> None:
    (product_dir / "requests.json").write_text(json.dumps(rows))
    with pytest.raises(ValueError, match="sample request"):
        run_product(product_dir / "model.yaml", product_dir / "state")
    assert not (product_dir / "state").exists()


def test_cannot_read_files_outside_product(product_dir: Path) -> None:
    outside = product_dir.parent / "other.json"
    outside.write_text('[{"months": 1}]')
    (product_dir / "requests.json").symlink_to(outside)
    with pytest.raises(ValueError, match="inside the product directory"):
        run_product(product_dir / "model.yaml", product_dir / "state")


def test_undeclared_training_columns_rejected_before_writing(product_dir: Path) -> None:
    data = product_dir / "data.csv"
    data.write_text("months,account_id,label\n12,1,0\n")
    with pytest.raises(ValueError, match="Dataset columns"):
        validation.validate_data(str(data), str(product_dir), "label", "production", ["months"])
    assert not list(product_dir.rglob("*.parquet"))


@pytest.mark.parametrize("score,baseline", [(0.8, 0.8), (0.8, 0.9), (float("nan"), 0.2)])
def test_candidate_must_beat_naive_model(
    monkeypatch: pytest.MonkeyPatch, score: float, baseline: float
) -> None:
    data = pd.DataFrame({"months": [12, 1], "label": [0, 1]})
    monkeypatch.setattr(steps, "read_table", lambda uri: data)
    monkeypatch.setattr(steps.mlflow.sklearn, "load_model", lambda uri: object())
    monkeypatch.setattr(steps, "compute_metrics", lambda *args: {"f1_score": score})
    monkeypatch.setattr(steps, "_champion", lambda *args: None)
    report = steps.evaluate(
        "candidate", "test.csv", "example", "label", "classification", baseline_score=baseline
    )
    assert report["approved"] is False
    assert report["baseline_score"] == baseline
