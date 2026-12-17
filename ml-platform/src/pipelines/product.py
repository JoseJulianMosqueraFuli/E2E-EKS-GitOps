import json
import os
import re
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

import mlflow
import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from sklearn.dummy import DummyClassifier, DummyRegressor

from src.pipelines import steps, validation


class Evaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    metric: str
    min_score: float = Field(le=1)
    min_improvement: float = Field(ge=0)
    min_recall: float | None = Field(default=None, ge=0, le=1)
    min_precision: float | None = Field(default=None, ge=0, le=1)


class Product(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    name: str = Field(pattern=r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$", max_length=63)
    dataset: str
    features: list[str] = Field(min_length=1)
    target: str = Field(min_length=1)
    task_type: Literal["classification", "regression"]
    split: Literal["random", "chronological"] = "random"
    algorithm: str
    hyperparameters: dict[str, JsonValue] = Field(default_factory=dict)
    evaluation: Evaluation
    sample_requests: str

    @model_validator(mode="after")
    def validate_contract(self) -> Self:
        if len(set(self.features)) != len(self.features) or not all(self.features):
            raise ValueError("Feature names must be unique and nonempty")
        if self.target in self.features:
            raise ValueError("The target cannot be a feature")
        if self.algorithm not in steps.MODEL_CLASSES[self.task_type].SUPPORTED_ALGORITHMS:
            raise ValueError(f"Unsupported {self.task_type} algorithm: {self.algorithm}")
        if self.evaluation.metric != steps.PRIMARY_METRIC[self.task_type]:
            raise ValueError(f"Expected metric {steps.PRIMARY_METRIC[self.task_type]}")
        if self.task_type == "classification" and self.evaluation.min_score < 0:
            raise ValueError("Classification min_score must be nonnegative")
        return self


def _local_file(directory: Path, filename: str) -> Path:
    path = (directory / filename).resolve()
    if not path.is_relative_to(directory) or not path.is_file():
        raise ValueError(f"Expected a file inside the product directory: {filename}")
    return path


def _requests(path: Path, features: list[str]) -> pd.DataFrame:
    rows = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(rows, list)
        or not rows
        or any(not isinstance(row, dict) or set(row) != set(features) for row in rows)
    ):
        raise ValueError("Each sample request must contain exactly the declared features")
    return pd.DataFrame(rows, columns=features)


def _baseline(product: Product, train_uri: str, test_uri: str) -> float:
    train = steps.read_table(train_uri)
    test = steps.read_table(test_uri)
    estimator = (
        DummyClassifier(strategy="most_frequent")
        if product.task_type == "classification"
        else DummyRegressor()
    )
    estimator.fit(train[product.features], train[product.target])
    metrics = steps.compute_metrics(
        product.task_type, estimator, test[product.features], test[product.target]
    )
    return metrics[product.evaluation.metric]


def _server_uri(uri: str, commit: str) -> str:
    endpoint = urlsplit(uri)
    if (
        re.search(r"[\s\\?#]", uri)
        or endpoint.scheme not in ("http", "https")
        or not endpoint.hostname
        or endpoint.port == 0
        or endpoint.username is not None
        or endpoint.path not in ("", "/")
    ):
        raise ValueError("Expected an HTTP(S) MLflow server URL without credentials")
    if not re.fullmatch(r"[a-f0-9]{40}", commit) or commit == "0" * 40:
        raise ValueError("Remote registration requires a full Git SHA in GIT_COMMIT")
    return uri.rstrip("/")


def run_product(spec: Path, work_dir: Path, *, tracking_uri: str | None = None) -> dict:
    directory = spec.parent.resolve()
    spec = _local_file(directory, spec.name)
    product = Product.model_validate(yaml.safe_load(spec.read_text(encoding="utf-8")))
    if product.name != directory.name:
        raise ValueError("Product name must match its directory")
    source = _local_file(spec.parent, product.dataset)
    requests = _requests(_local_file(spec.parent, product.sample_requests), product.features)
    commit = os.environ.get("GIT_COMMIT", "unknown")
    root = work_dir.resolve()
    uri = (
        _server_uri(tracking_uri, commit)
        if tracking_uri is not None
        else f"sqlite:///{root / 'mlflow.db'}"
    )
    root.mkdir(parents=True, exist_ok=True)
    data = validation.validate_data(
        str(source), str(root / product.name), product.target, "production", product.features
    )
    train_uri, test_uri = steps.split_dataset(
        data["data_uri"],
        str(Path(data["data_uri"]).parent / product.split),
        product.target,
        product.task_type,
        chronological=product.split == "chronological",
    )
    experiment = f"product-{product.name}"
    previous_tracking = mlflow.get_tracking_uri()
    previous_registry = mlflow.get_registry_uri()
    try:
        mlflow.set_tracking_uri(uri)
        mlflow.set_registry_uri(uri)
        if tracking_uri is None and mlflow.get_experiment_by_name(experiment) is None:
            mlflow.create_experiment(
                experiment, artifact_location=(root / "artifacts" / product.name).as_uri()
            )
        result = _train_product(product, experiment, train_uri, test_uri, requests, data["sha256"])
    finally:
        mlflow.set_tracking_uri(previous_tracking)
        mlflow.set_registry_uri(previous_registry)
    result["git_commit"] = commit
    summary = root / product.name / f"{result['run_id']}.tmp"
    summary.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    summary.replace(summary.with_name("latest.json"))
    return result


def _train_product(
    product: Product,
    experiment: str,
    train_uri: str,
    test_uri: str,
    requests: pd.DataFrame,
    dataset_sha256: str,
) -> dict:
    model_uri, run_id = steps.train(
        train_uri,
        product.name,
        experiment,
        product.target,
        product.task_type,
        product.algorithm,
        product.hyperparameters,
    )
    with mlflow.start_run(run_id=run_id):
        mlflow.log_dict(product.model_dump(), "product.json")
        mlflow.log_params({"dataset_sha256": dataset_sha256, "target": product.target})
    report = steps.evaluate(
        model_uri,
        test_uri,
        product.name,
        product.target,
        product.task_type,
        min_score=product.evaluation.min_score,
        min_improvement=product.evaluation.min_improvement,
        min_recall=product.evaluation.min_recall,
        min_precision=product.evaluation.min_precision,
        baseline_score=_baseline(product, train_uri, test_uri),
    )
    if not report["approved"]:
        raise ValueError("Evaluation rejected: " + ", ".join(report["reasons"]))
    predictions = mlflow.pyfunc.load_model(model_uri).predict(requests)
    if len(predictions) != len(requests) or pd.isna(predictions).any():
        raise ValueError("The model must return one prediction per sample request")
    version = steps.register(model_uri, product.name)
    steps.check_alias(product.name, version)
    return {
        "model": product.name,
        "version": version,
        "alias": "champion",
        "run_id": run_id,
        "dataset_sha256": dataset_sha256,
        "metric": report["primary_metric"],
        "score": report["metrics"][report["primary_metric"]],
        "baseline": report["baseline_score"],
        "positive_recall": report["metrics"].get("positive_recall"),
        "positive_precision": report["metrics"].get("positive_precision"),
        "predictions": predictions.tolist(),
    }
