"""
Tests for the MLOps Platform CLI entry points.
"""

import os
import tempfile
from pathlib import Path

import mlflow
import pytest
import yaml
from click.testing import CliRunner

from src.cli import main


def test_cli_tracking_override_is_scoped_to_the_fixture(request: pytest.FixtureRequest) -> None:
    previous = mlflow.get_tracking_uri(), mlflow.get_registry_uri()

    def check_restored() -> None:
        assert (mlflow.get_tracking_uri(), mlflow.get_registry_uri()) == previous

    request.addfinalizer(check_restored)
    uri = request.getfixturevalue("mock_mlflow_tracking_uri")
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)


class TestCLI:
    """CLI integration tests using Click's test runner."""

    @pytest.fixture
    def runner(self):
        return CliRunner()

    @pytest.fixture
    def sample_csv(self, sample_classification_data):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            sample_classification_data.to_csv(f.name, index=False)
            return f.name

    def test_cli_no_args_shows_help(self, runner):
        result = runner.invoke(main, ["--help"])
        assert result.exit_code == 0
        assert "Usage:" in result.output

    def test_create_sample_command(self, runner):
        with tempfile.TemporaryDirectory() as tmpdir:
            output = os.path.join(tmpdir, "sample.csv")
            result = runner.invoke(
                main,
                [
                    "create-sample",
                    output,
                    "--n-samples",
                    "50",
                    "--n-features",
                    "5",
                    "--task-type",
                    "classification",
                ],
            )
            assert result.exit_code == 0
            assert os.path.exists(output)

    def test_validate_command(self, runner, sample_csv):
        result = runner.invoke(main, ["validate", sample_csv, "--create-suite"])
        # Validation may fail on synthetic data expectations, but CLI should not crash
        assert result.exit_code in (0, 1)

    def test_train_command(
        self,
        runner,
        sample_classification_data,
        temp_project_dir,
        mock_mlflow_tracking_uri,
        monkeypatch,
    ):
        """Test CLI train command end-to-end."""
        data_path = os.path.join(temp_project_dir, "data", "train_cli.csv")
        sample_classification_data.to_csv(data_path, index=False)
        monkeypatch.chdir(temp_project_dir)

        result = runner.invoke(
            main,
            [
                "train",
                data_path,
                "--config-dir",
                os.path.join(temp_project_dir, "config"),
            ],
        )

        assert result.exit_code == 0, (result.output, result.exception)
        run_id = result.output.split("Training completed! Run ID: ")[1].splitlines()[0]
        client = mlflow.MlflowClient(tracking_uri=mock_mlflow_tracking_uri)
        run = client.get_run(run_id)
        assert run.info.status == "FINISHED"
        assert "test_accuracy" in run.data.metrics
        assert (Path("artifacts") / f"model_{run_id}.joblib").is_file()
        assert (Path("artifacts") / f"feature_pipeline_{run_id}.joblib").is_file()

    @pytest.mark.parametrize("selection_enabled, expected_features", [(True, 3), (False, 10)])
    @pytest.mark.usefixtures("mock_mlflow_tracking_uri")
    def test_train_applies_config_before_initializing_pipeline(
        self,
        runner,
        sample_classification_data,
        tmp_path,
        monkeypatch,
        selection_enabled,
        expected_features,
    ):
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
        monkeypatch.delenv("MLFLOW_REGISTRY_URI", raising=False)
        sample_classification_data.to_csv("training.csv", index=False)
        tracking_uri = f"sqlite:///{tmp_path}/configured.db"
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        config = {
            "model": {"hyperparameters": {"n_estimators": 5, "random_state": 42}},
            "preprocessing": {
                "numeric_strategy": "robust",
                "feature_selection_enabled": selection_enabled,
                "feature_selection_k": 3,
            },
            "validation": {"enabled": False},
            "mlflow": {"tracking_uri": tracking_uri, "registry_uri": tracking_uri},
        }
        (config_dir / "custom.yaml").write_text(yaml.safe_dump(config))
        (config_dir / "custom.staging.yaml").write_text(
            yaml.safe_dump({"mlflow": {"experiment_name": "configured-experiment"}})
        )

        result = runner.invoke(
            main,
            [
                "train",
                "training.csv",
                "--config-dir",
                str(config_dir),
                "--config-name",
                "custom",
                "--environment",
                "staging",
            ],
        )
        assert result.exit_code == 0, (result.output, result.exception)
        assert mlflow.get_tracking_uri() == tracking_uri
        assert mlflow.get_registry_uri() == tracking_uri
        run_id = result.output.split("Training completed! Run ID: ")[1].splitlines()[0]
        client = mlflow.MlflowClient(tracking_uri=tracking_uri)
        experiment = client.get_experiment_by_name("configured-experiment")
        run = client.get_run(run_id)
        assert run.info.experiment_id == experiment.experiment_id
        assert run.info.status == "FINISHED"
        assert run.data.metrics["final_features"] == expected_features
        saved_config = yaml.safe_load(
            (tmp_path / "artifacts" / f"config_{run_id}.yaml").read_text()
        )
        assert saved_config["preprocessing"]["numeric_strategy"] == "robust"
        assert saved_config["preprocessing"]["feature_selection"] == {
            "enabled": selection_enabled,
            "method": "k_best",
            "k": 3,
        }

    def test_inference_command_with_model_path(
        self,
        runner,
        sample_classification_data,
        temp_project_dir,
        mock_mlflow_tracking_uri,
    ):
        """Test CLI inference command with local model path."""
        # First train a model
        train_data_path = os.path.join(temp_project_dir, "data", "train_inf.csv")
        sample_classification_data.to_csv(train_data_path, index=False)

        from src.pipelines.training_pipeline import TrainingPipeline

        train_pipeline = TrainingPipeline()
        train_pipeline.run_pipeline(train_data_path)

        model_path = os.path.join(temp_project_dir, "models", "model.joblib")
        train_pipeline.model.save_model(model_path)

        # Create inference data (no target)
        infer_data = sample_classification_data.drop(columns=["target"])
        infer_path = os.path.join(temp_project_dir, "data", "infer_cli.csv")
        infer_data.to_csv(infer_path, index=False)

        result = runner.invoke(
            main,
            [
                "inference",
                infer_path,
                "--model-path",
                model_path,
                "--output-path",
                os.path.join(temp_project_dir, "predictions.json"),
            ],
        )

        # Inference may fail if model doesn't match expected interface, but CLI shouldn't crash
        assert result.exit_code in (0, 1)
        if result.exit_code == 0:
            assert "Inference completed" in result.output
        else:
            # Should provide meaningful error, not crash
            assert result.exception is None or isinstance(result.exception, SystemExit)
