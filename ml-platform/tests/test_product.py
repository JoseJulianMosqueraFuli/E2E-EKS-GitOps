import json
from pathlib import Path
from unittest.mock import MagicMock, call

import pandas as pd
import pytest
import yaml
from click.testing import CliRunner
from pydantic import ValidationError

from src.cli import main
from src.pipelines import product, steps, validation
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


def test_spec_cannot_link_outside_product(product_dir: Path) -> None:
    spec = product_dir / "model.yaml"
    outside = product_dir.parent / "model.yaml"
    spec.rename(outside)
    spec.symlink_to(outside)
    with pytest.raises(ValueError, match="inside the product directory"):
        run_product(spec, product_dir / "state")


@pytest.fixture
def projected_product(product_dir: Path) -> Path:
    revision = product_dir / "..revision"
    revision.mkdir()
    (product_dir / "..data").symlink_to(revision, target_is_directory=True)
    (product_dir / "model.yaml").rename(revision / "model.yaml")
    (product_dir / "data.csv").rename(revision / "data.csv")
    frame = pd.DataFrame({"months": range(20), "label": [0, 1] * 10})
    frame.to_csv(revision / "data.csv", index=False)
    (revision / "requests.json").write_text('[{"months": 1}]')
    for name in ("model.yaml", "data.csv", "requests.json"):
        (product_dir / name).symlink_to(Path("..data") / name)
    return product_dir / "model.yaml"


@pytest.mark.parametrize(
    "uri,commit",
    [
        ("sqlite:///other.db", "a" * 40),
        ("http://user:pass@mlflow:5000", "a" * 40),
        ("https://mlflow:5000?key=value", "a" * 40),
        ("http://mlflow:5000", "unknown"),
        ("http://mlflow:5000", "0" * 40),
    ],
)
def test_invalid_remote_configuration_aborts_without_writes(
    projected_product: Path, monkeypatch: pytest.MonkeyPatch, uri: str, commit: str
) -> None:
    monkeypatch.setenv("GIT_COMMIT", commit)
    state = projected_product.parent / "state"
    with pytest.raises(ValueError, match="MLflow server|GIT_COMMIT"):
        run_product(projected_product, state, tracking_uri=uri)
    assert not state.exists()


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    server = MagicMock()
    server.get_tracking_uri.return_value = "http://prior-tracking"
    server.get_registry_uri.return_value = "http://prior-registry"
    server.get_experiment_by_name.return_value = None
    server.pyfunc.load_model.return_value.predict.return_value = pd.Series([1])
    server.train.return_value = ("runs:/test/model", "a" * 32)
    server.evaluate.return_value = {
        "approved": True,
        "primary_metric": "f1_score",
        "metrics": {"f1_score": 1.0},
        "baseline_score": 0.5,
    }
    server.register.return_value = "7"
    monkeypatch.setattr(product, "mlflow", server)
    for name in ("train", "evaluate", "register", "check_alias"):
        monkeypatch.setattr(steps, name, getattr(server, name))
    return server


def test_default_run_ignores_remote_mlflow_configuration(
    projected_product: Path, registry: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "https://unrelated")
    monkeypatch.setenv("MLFLOW_REGISTRY_URI", "https://unrelated")
    state = projected_product.parent / "state"
    run_product(projected_product, state)
    local = f"sqlite:///{state / 'mlflow.db'}"
    assert registry.set_tracking_uri.call_args_list[0] == call(local)
    assert registry.set_registry_uri.call_args_list[0] == call(local)
    registry.create_experiment.assert_called_once_with(
        "product-example", artifact_location=(state / "artifacts/example").as_uri()
    )


def test_cluster_run_uses_one_server_and_keeps_server_artifact_defaults(
    projected_product: Path, registry: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_COMMIT", "b" * 40)
    state = projected_product.parent / "state"
    uri = "http://dev-mlflow-server.mlflow:5000"
    result = CliRunner().invoke(
        main,
        [
            "step",
            "run-product",
            "--spec",
            str(projected_product),
            "--work-dir",
            str(state),
            "--tracking-uri",
            uri,
        ],
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary == json.loads((state / "example/latest.json").read_text())
    assert summary["git_commit"] == "b" * 40
    assert summary["version"] == "7"
    assert registry.set_tracking_uri.call_args_list == [call(uri), call("http://prior-tracking")]
    assert registry.set_registry_uri.call_args_list == [call(uri), call("http://prior-registry")]
    registry.create_experiment.assert_not_called()
    registry.register.assert_called_once_with("runs:/test/model", "example")
    registry.check_alias.assert_called_once_with("example", "7")


def test_rejected_cluster_candidate_leaves_registry_untouched(
    projected_product: Path, registry: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_COMMIT", "b" * 40)
    registry.evaluate.return_value = {"approved": False, "reasons": ["below threshold"]}
    state = projected_product.parent / "state"
    with pytest.raises(ValueError, match="Evaluation rejected"):
        run_product(projected_product, state, tracking_uri="https://mlflow")
    registry.register.assert_not_called()
    registry.set_tracking_uri.assert_called_with("http://prior-tracking")
    registry.set_registry_uri.assert_called_with("http://prior-registry")
    assert not (state / "example/latest.json").exists()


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
