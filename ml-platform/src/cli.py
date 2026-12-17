"""
CLI Entry Point

Click-based CLI for the MLOps Platform.
Provides commands for training, inference, validation, and sample data generation.
"""

import json
import os
from dataclasses import asdict
from pathlib import Path

import click

from src.data.data_loader import DataLoader
from src.pipelines import steps
from src.pipelines.inference_pipeline import InferencePipeline
from src.utils.config_manager import ConfigManager
from src.utils.logging_config import MLOpsLogger, setup_logging

setup_logging()
logger = MLOpsLogger("cli")


@click.group()
def main():
    """MLOps Platform CLI - Training, inference, and data validation."""


@main.command("train")
@click.argument("data_path")
@click.option("--config-dir", default="config", help="Configuration directory")
@click.option("--config-name", default="config", help="Configuration file name")
@click.option("--environment", default="dev", help="Environment (dev/staging/prod)")
def train_cmd(data_path, config_dir, config_name, environment):
    """Train a machine learning model."""
    from src.pipelines.training_pipeline import TrainingPipeline

    config_manager = ConfigManager(config_dir=config_dir, environment=environment)
    config = config_manager.load_config(config_name)

    if not config_manager.validate_config(config):
        raise click.ClickException("Invalid configuration")

    pipeline_config = asdict(config)
    preprocessing = pipeline_config["preprocessing"]
    preprocessing["feature_selection"] = {
        "enabled": preprocessing.pop("feature_selection_enabled"),
        "method": preprocessing.pop("feature_selection_method"),
        "k": preprocessing.pop("feature_selection_k"),
    }
    pipeline = TrainingPipeline(config=pipeline_config)
    results = pipeline.run_pipeline(data_path)

    click.echo(f"Training completed! Run ID: {results['run_id']}")
    click.echo(f"Test Metrics: {results['test_metrics']}")


@main.command("inference")
@click.argument("data_path")
@click.option("--model-uri", help="MLflow model URI")
@click.option("--model-path", help="Local model path")
@click.option("--feature-pipeline-path", help="Feature pipeline path")
@click.option("--output-path", help="Output path for predictions")
@click.option("--batch/--single", default=False, help="Batch or single inference")
@click.option("--batch-size", default=1000, type=int, help="Batch size")
@click.option("--return-probabilities", is_flag=True, help="Return probabilities")
@click.option("--confidence-threshold", default=0.8, type=float, help="Confidence threshold")
def inference_cmd(
    data_path,
    model_uri,
    model_path,
    feature_pipeline_path,
    output_path,
    batch,
    batch_size,
    return_probabilities,
    confidence_threshold,
):
    """Run model inference."""
    inference_pipeline = InferencePipeline(
        model_uri=model_uri,
        model_path=model_path,
        feature_pipeline_path=feature_pipeline_path,
    )

    health = inference_pipeline.health_check()
    if health["status"] != "healthy":
        raise click.ClickException(f"Inference pipeline unhealthy: {health}")

    loader = DataLoader()

    if batch:
        results = inference_pipeline.predict_batch(data_path, output_path, batch_size=batch_size)
        click.echo(f"Batch inference completed: {results['num_samples']} predictions")
    else:
        data = loader.load_csv(data_path)
        results = inference_pipeline.predict(
            data,
            return_probabilities=return_probabilities,
            confidence_threshold=confidence_threshold,
        )
        click.echo(f"Inference completed: {results['num_samples']} predictions")
        if output_path:
            inference_pipeline.save_predictions_with_metadata(results, output_path)


@main.command("validate")
@click.argument("data_path")
@click.option("--suite-name", default="data_validation_suite", help="Expectation suite name")
@click.option("--create-suite", is_flag=True, help="Create new expectation suite")
def validate_cmd(data_path, suite_name, create_suite):
    """Validate data quality."""
    from src.data.data_validator import DataValidator

    loader = DataLoader()
    data = loader.load_csv(data_path)

    validator = DataValidator()

    if create_suite:
        suite_name = validator.create_expectation_suite(
            suite_name, data.sample(min(1000, len(data))), overwrite=True
        )

    results = validator.validate_data(data, suite_name)

    click.echo("Data validation completed!")
    click.echo(f"Success: {results['success']}")
    click.echo(f"Success Rate: {results['success_percent']:.1f}%")
    click.echo(f"Report URL: {validator.get_validation_report_url()}")


@main.command("create-sample")
@click.argument("output_path")
@click.option("--n-samples", default=1000, type=int, help="Number of samples")
@click.option("--n-features", default=10, type=int, help="Number of features")
@click.option(
    "--task-type",
    type=click.Choice(["classification", "regression"]),
    default="classification",
    help="Task type",
)
def create_sample_cmd(output_path, n_samples, n_features, task_type):
    """Create sample data for testing."""
    loader = DataLoader()
    data = loader.create_sample_data(
        n_samples=n_samples, n_features=n_features, task_type=task_type
    )

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

    if output_path.endswith(".csv"):
        data.to_csv(output_path, index=False)
    elif output_path.endswith(".parquet"):
        data.to_parquet(output_path, index=False)
    else:
        raise click.ClickException("Output path must end with .csv or .parquet")

    click.echo(f"Created sample data: {data.shape}")
    click.echo(f"Saved to: {output_path}")


TASK_TYPE_OPTION = click.option(
    "--task-type",
    type=click.Choice(list(steps.TASK_TYPES)),
    default="classification",
    help="Task type",
)
TARGET_OPTION = click.option("--target", default="target", help="Target column")
OUTPUTS_DIR_OPTION = click.option(
    "--outputs-dir", default="/tmp", help="Directory for Argo output parameter files"
)


@main.group("step")
def step():
    """Single pipeline steps, one per container (used by Argo Workflows)."""


@step.command("run-product", help="Train, evaluate and register a product in MLflow.")
@click.option("--spec", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--work-dir", required=True, type=click.Path(file_okay=False, path_type=Path))
@click.option(
    "--tracking-uri",
    help="Use this MLflow HTTP(S) server for tracking and registry. Requires GIT_COMMIT. "
    "Defaults to isolated local SQLite.",
)
def step_run_product_cmd(spec: Path, work_dir: Path, tracking_uri: str | None) -> None:
    import yaml

    from src.pipelines.product import run_product

    try:
        result = run_product(spec, work_dir, tracking_uri=tracking_uri)
    except (ValueError, yaml.YAMLError) as error:
        raise click.ClickException(str(error)) from error
    click.echo(json.dumps(result))


@step.command("inspect-pump", help="Check one pump cycle against the served model.")
@click.option("--url", default="http://127.0.0.1:8080/invocations", show_default=True)
@click.option("--asset", required=True)
@click.option("--input", "source", required=True, type=click.File("r"))
@click.option("--observed-at", help="ISO timestamp including the UTC offset for a real cycle")
@click.option("--demo-index", type=click.IntRange(min=0), help="Replay a historical list entry")
@click.option("--output", type=click.File("w", atomic=True), default="-")
def step_inspect_pump_cmd(url, asset, source, observed_at, demo_index, output):
    from src.pipelines.inspection import inspect_pump

    try:
        data = json.load(source)
        if demo_index is not None:
            if observed_at or not isinstance(data, list) or demo_index >= len(data):
                raise ValueError("Select a valid demo record without an observation timestamp")
            data = data[demo_index]
        result = inspect_pump(url, asset, data, observed_at, demo_index is not None)
    except ValueError as error:
        raise click.ClickException(str(error)) from error
    click.echo(json.dumps(result), file=output)


@step.command("split")
@click.option("--input", "input_uri", required=True, help="Raw data URI (.csv/.parquet)")
@click.option("--output", "output_prefix", required=True, help="Output prefix URI")
@TARGET_OPTION
@TASK_TYPE_OPTION
@click.option("--test-size", default=0.2, type=float, help="Test fraction")
@OUTPUTS_DIR_OPTION
def step_split_cmd(input_uri, output_prefix, target, task_type, test_size, outputs_dir):
    """Split raw data into train and test sets."""
    train_uri, test_uri = steps.split_dataset(
        input_uri, output_prefix, target, task_type, test_size=test_size
    )
    steps.write_outputs(
        outputs_dir, {"features-path.txt": train_uri, "test-data-path.txt": test_uri}
    )
    click.echo(f"train={train_uri} test={test_uri}")


@step.command("train")
@click.option("--features", "train_uri", required=True, help="Training data URI")
@click.option("--model-name", required=True, help="Registered model name")
@click.option("--experiment-name", required=True, help="MLflow experiment name")
@TARGET_OPTION
@TASK_TYPE_OPTION
@click.option("--algorithm", default="random_forest", help="Algorithm name")
@click.option("--params", default="{}", help="Hyperparameters as JSON")
@OUTPUTS_DIR_OPTION
def step_train_cmd(
    train_uri, model_name, experiment_name, target, task_type, algorithm, params, outputs_dir
):
    """Train a model pipeline and log it to MLflow."""
    model_uri, run_id = steps.train(
        train_uri,
        model_name,
        experiment_name,
        target,
        task_type,
        algorithm=algorithm,
        params=json.loads(params),
    )
    steps.write_outputs(outputs_dir, {"model-uri.txt": model_uri, "run-id.txt": run_id})
    click.echo(f"model_uri={model_uri}")


@step.command("evaluate")
@click.option("--model-uri", required=True, help="Candidate model URI")
@click.option("--test-data", "test_uri", required=True, help="Test data URI")
@click.option("--model-name", required=True, help="Registered model name")
@TARGET_OPTION
@TASK_TYPE_OPTION
@click.option("--min-score", default=0.0, type=float, help="Minimum primary metric")
@click.option("--min-improvement", default=0.0, type=float, help="Required gain over champion")
@click.option("--alias", default="champion", help="Alias of the model to beat")
@OUTPUTS_DIR_OPTION
def step_evaluate_cmd(
    model_uri,
    test_uri,
    model_name,
    target,
    task_type,
    min_score,
    min_improvement,
    alias,
    outputs_dir,
):
    """Evaluate a candidate and decide whether it can be promoted."""
    report = steps.evaluate(
        model_uri,
        test_uri,
        model_name,
        target,
        task_type,
        min_score=min_score,
        min_improvement=min_improvement,
        alias=alias,
    )
    steps.write_outputs(
        outputs_dir,
        {
            "model-approved.txt": str(report["approved"]).lower(),
            "evaluation-metrics.json": json.dumps(report),
        },
    )
    click.echo(f"approved={report['approved']} reasons={report['reasons']}")


@step.command("register")
@click.option("--model-uri", required=True, help="Approved model URI")
@click.option("--model-name", required=True, help="Registered model name")
@click.option("--alias", default="champion", help="Alias to assign")
@OUTPUTS_DIR_OPTION
def step_register_cmd(model_uri, model_name, alias, outputs_dir):
    """Register an approved model and assign an alias."""
    previous = steps.alias_version(model_name, alias) or ""
    version = steps.register(model_uri, model_name, alias=alias)
    steps.write_outputs(
        outputs_dir, {"model-version.txt": version, "previous-version.txt": previous}
    )
    click.echo(f"version={version} previous={previous or 'none'}")


@step.command("set-alias")
@click.option("--model-name", required=True, help="Registered model name")
@click.option("--alias", default="champion", help="Alias to move")
@click.option("--version", default="", help="Target version; empty removes the alias")
@click.option(
    "--expected-version", help="Require the alias to point to this version before changing it"
)
def step_set_alias_cmd(model_name, alias, version, expected_version):
    """Move an alias to a version, or remove it when no version is given."""
    steps.set_alias(model_name, alias, version, expected_version=expected_version)
    click.echo(f"{model_name}@{alias} -> {version or 'removed'}")


@step.command("check-alias")
@click.option("--model-name", required=True, help="Registered model name")
@click.option("--version", required=True, help="Expected registered version")
@click.option("--alias", default="champion", help="Alias to check")
def step_check_alias_cmd(model_name, version, alias):
    current = steps.check_alias(model_name, version, alias)
    click.echo(f"{model_name}@{alias} -> {current}")


@step.command("backup-db")
@click.option("--bucket", required=True, envvar="S3_BACKUP_BUCKET")
@click.option("--prefix", default="mlflow-backups")
def step_backup_db_cmd(bucket, prefix):
    from src.pipelines.database_backup import backup_database

    click.echo(backup_database(bucket, prefix))


@step.command("restore-db")
@click.option("--bucket", required=True, envvar="S3_BACKUP_BUCKET")
@click.option("--key", required=True)
@click.option("--database", required=True)
def step_restore_db_cmd(bucket, key, database):
    from src.pipelines.database_backup import restore_database

    restore_database(bucket, key, database)
    click.echo("Backup restored and checksum verified")


@step.command("chaos-canary")
@click.option("--phase", type=click.Choice(["prepare", "verify"]), required=True)
@click.option("--workflow", required=True)
@click.option("--run-id")
@OUTPUTS_DIR_OPTION
def step_chaos_canary_cmd(phase, workflow, run_id, outputs_dir):
    from src.pipelines.chaos_probe import prepare_canary, verify_canary

    if phase == "prepare":
        run_id = prepare_canary(workflow)
        steps.write_outputs(outputs_dir, {"canary-run-id.txt": run_id})
    elif run_id:
        verify_canary(run_id, workflow)
    else:
        raise click.ClickException("--run-id is required for verification")
    click.echo(f"Canary {phase} succeeded")


@step.command("validate-data")
@click.option("--input", "source", required=True)
@click.option("--output-prefix", required=True)
@click.option("--target", default="target")
@click.option("--suite", type=click.Choice(["default", "production"]), default="default")
@OUTPUTS_DIR_OPTION
def step_validate_data_cmd(source, output_prefix, target, suite, outputs_dir):
    from src.pipelines.validation import validate_data

    report = validate_data(source, output_prefix, target, suite)
    steps.write_outputs(
        outputs_dir,
        {"validated-data.txt": report["data_uri"], "validation-report.json": json.dumps(report)},
    )
    click.echo(json.dumps(report))


@step.command("validate-deployment")
@click.option("--url", required=True)
@click.option("--data-uri", required=True)
@click.option("--target", default="target")
@click.option("--model-uri", default=None, help="Registry model whose predictions must match")
@click.option("--expected-version", default=None, help="Version the endpoint must report")
@click.option("--timeout", default=300, type=int, help="Seconds to wait for the endpoint")
def step_validate_deployment_cmd(url, data_uri, target, model_uri, expected_version, timeout):
    from src.pipelines.validation import validate_deployment

    validate_deployment(
        url,
        data_uri,
        target,
        timeout=timeout,
        model_uri=model_uri,
        expected_version=expected_version,
    )
    click.echo("Prediction request and response verified")


@step.command("serve")
@click.option("--model-name", required=True)
@click.option("--alias", default="champion")
@click.option("--host", default="0.0.0.0")
@click.option("--port", default=8080, type=int)
def step_serve_cmd(model_name, alias, host, port):
    from src.pipelines.serving import serve

    serve(model_name, alias, host, port)


@step.command("notify")
@click.option("--model-name", required=True)
@click.option("--version", required=True)
@click.option("--status", required=True)
def step_notify_cmd(model_name, version, status):
    from src.pipelines.validation import notify_pipeline

    notify_pipeline(model_name, version, status)
    click.echo(f"{model_name} {version}: {status}")


if __name__ == "__main__":
    main()
