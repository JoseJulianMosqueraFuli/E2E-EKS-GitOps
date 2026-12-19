# ML platform

Python components for training, inference, feature management, data validation and model monitoring.
Supports Python 3.11–3.14; ML CI and container images use Python 3.14.11.

[Documentation index](../docs/README.md) · [Local walkthrough (Español)](../docs/quick-start-guide.md) · [ML development guide](../docs/ml-platform-guide.md)

## Local setup

Install Python and Poetry, then run from `ml-platform/`. Select an installed interpreter in the
supported range; Python 3.15 is not supported by this project's dependency declarations.

```bash
poetry env use python3.14
poetry install -E dev
poetry run python -m src.cli create-sample data/sample.csv --n-samples 1000
poetry run python -m src.cli step --help
```

Follow the [local walkthrough](../docs/quick-start-guide.md) to train, evaluate, register and predict
with an isolated SQLite registry and local artifacts. It uses the same `step` commands as Argo and
requires no AWS account or cluster. Python imports start with `src`, not `ml_platform.src`.

For contributor checks, install the `dev` extra and run:

```bash
poetry run pytest tests/ -v
```

Use the committed `poetry.lock` for reproducible development. `package-mode = false` means Poetry
installs dependencies without installing the project as a package, so use `python -m src.cli` from
this directory. An editable pip install is a separate packaging option and does not consume this lockfile.

## Dependencies and extras

| Install target | Contents |
|----------------|----------|
| core (default) | pandas, numpy, scipy, scikit-learn, pyarrow, MLflow, boto3, click |
| `validation`   | Great Expectations (`src.cli validate`, `DataValidator`) |
| `monitoring`   | Evidently, prometheus-client, FastAPI, uvicorn (`src/monitoring`) |
| `features`     | Feast (`src/features`) |
| `dev`          | All extras above + pytest, black, flake8, isort, mypy |

`DataValidator` and `TrainingPipeline` are imported lazily, so the core install can run the pipeline steps
without the optional extras.
SQLAlchemy stays on 2.0 and Tenacity below 9 so the core and all extras resolve to a single compatible
version of each dependency, including Feast's Tenacity requirement.
Pillow is pinned to 13.0.0 in the lock and the standalone MLflow server image to fix
[CVE-2026-112403](https://github.com/python-pillow/Pillow/security/advisories/GHSA-8g5g-8vmr-9782).
This security update requires Python 3.11 or newer. Training and monitoring images install the same
locked dependency on Python 3.14.11.
MLflow models use the `skops` serialization format. Logging allows only the internal
`sklearn.tree._tree.Tree` type needed by the models fitted in this process; arbitrary types discovered in
external artifacts are not automatically trusted.

Keep the MLflow server image and deployment tags aligned with the client version in `poetry.lock`.
`MLFLOW_TRACKING_URI` must point to the tracking server root URL, without an `/api/2.0` suffix.
The training CLI writes the URI returned by MLflow (`models:/<model_id>`) to `model-uri.txt`
and the training run ID to `run-id.txt`. Evaluation and reference predictions load that exact
model. This avoids retrying a missing `runs:/<run_id>/model` artifact through the storage proxy.
Evaluation writes its metrics, decision and report to the original training run. If Argo
reports missing output files, inspect the preceding training exception: the previous client 3.17.1 /
server 2.22.5 mismatch returned 404 on `/api/2.0/mlflow/logged-models`. Both now use 3.18.0.

The server image also includes `src/pipelines/mlflow_bootstrap.py`, invoked by a Kubernetes init
container. It serializes fresh PostgreSQL schema initialization across replicas with an advisory lock
and rejects outdated existing schemas until an explicit, backed-up migration is performed. The server
uses one HTTP worker per pod; MLflow's internal job execution is disabled because pipelines run in Argo.
Resource budgets and the recovery procedure are in the
[platform runtime contract](../docs/architecture/platform-runtime-config.md#backup-and-recovery).

Feast uses entity-key serialization version 3. Existing local SQLite snapshots contain older keys and
timestamp storage: back them up and rematerialize current validated source data into a new online
database before switching. Updating the YAML alone does not migrate stored data. The tests create fresh
temporary stores and verify actual historical and online feature values. See
[Feast's key migration guide](https://github.com/feast-dev/feast/blob/master/docs/how-to-guides/entity-reserialization-of-from-v2-to-v3.md).

## Pipeline steps (`src.cli step`)

Each Argo task runs one step inside the `mlops-platform` image. Inputs and outputs are URIs
(local paths or `s3://`); outputs for Argo are written as files in `--outputs-dir`.
Choose an explicit output directory when running locally; the CLI default is `/tmp`.

| Command | Does | Writes |
|---------|------|--------|
| `step split` | Splits raw data into train/test Parquet (stratified for classification) | `features-path.txt`, `test-data-path.txt` |
| `step train` | Fits preprocessing + model as one sklearn pipeline, logs it to MLflow | `model-uri.txt`, `run-id.txt` |
| `step evaluate` | Scores the candidate on held-out data; approves only if it reaches `--min-score` and beats `@champion` by `--min-improvement` | `model-approved.txt`, `evaluation-metrics.json` |
| `step register` | Registers the approved model and points `@champion` to it | `model-version.txt`, `previous-version.txt` (empty for the first model) |
| `step set-alias` | Moves `--alias` (default `champion`) to `--version`; without a version it removes the alias. The deployment template uses it to roll back | Alias change |
| `step validate-data` | Checks the input dataset and writes the validated dataset | `validated-data.txt`, `validation-report.json` |
| `step validate-deployment` | Sends sample rows to the deployed model and checks predictions; retries until `--timeout` while the endpoint is unavailable or reports a version other than `--expected-version`, fails at once on `4xx`, and with `--model-uri` fails if predictions differ from that registry model | Validation status |
| `step serve` | Serves the version behind `--alias` (default `champion`) with the MLflow scoring protocol on `--port` (default 8080); KServe runs it as the predictor | HTTP server (`/ping`, `/invocations`) |
| `step chaos-canary` | Creates or verifies an MLflow parameter and artifact across a fault | `canary-run-id.txt` during preparation |
| `step backup-db` / `step restore-db` | Backs up PostgreSQL to S3 or restores into a separate empty database | Backup key or restore status |
| `step notify` | Logs the deployment outcome and optionally sends the configured webhook | Notification status |

`evaluate` reports a rejection through `model-approved.txt`; a successful command exit does not
mean the candidate passed. `register` changes the alias without reading that file. Argo's workflow
conditions enforce the gate; local callers must check the decision before registering.

The `step` commands use CLI options and MLflow environment variables, rather than the YAML
configuration consumed by the separate `train` command. See [configuration boundaries](../docs/ml-platform-guide.md#configuración)
before adapting existing examples.

The same code runs locally, on kind with an S3-compatible gateway (`AWS_ENDPOINT_URL`, `MLFLOW_S3_ENDPOINT_URL`) and on EKS
with IRSA. Implementation: `src/pipelines/steps.py` and `src/pipelines/serving.py`; tests:
`tests/test_steps.py` and `tests/test_serving.py`. Serving on KServe: [KServe guide](../k8s/mlops-stack/kserve/README.md).

## Container images

All three images install dependencies during the build and remove pip from the final
runtime, including its bundled libraries. Rebuild the image to change a dependency.
The builder and test stages retain their packaging tools.

| File | Image | Notes |
|------|-------|-------|
| `Dockerfile` | `mlops-platform` | Stages `builder` (core deps from `poetry.lock`), `test` (all extras + pytest, including Feast definitions and temporary test data), `runtime` (non-root UID 8737, read-only root filesystem compatible) |
| `Dockerfile.mlflow-server` | `mlflow-server` | MLflow 3.18.0 + psycopg2 + boto3, UID 1000; matches the locked client |
| `Dockerfile.monitoring` | monitoring service | Monitoring extra from `poetry.lock`, UID 8737, import and HTTP health checks |

CI (`.github/workflows/ml-platform-image.yml`) runs the `test` stage and publishes `runtime` to GHCR for
`linux/amd64` with `sha-` tags. On EKS the manifests pull from ECR (`mlops-<env>-trainer`).
The manual `publish-ecr.yml` workflow publishes the initial dev images through GitHub OIDC.
See the [configuration and recovery contract](../docs/architecture/platform-runtime-config.md) before
upgrading an existing MLflow database or running backup/restore.

See [the ML platform guide](../docs/ml-platform-guide.md) for configuration and pipeline usage.
Infrastructure and cluster deployment are managed from the repository root.
