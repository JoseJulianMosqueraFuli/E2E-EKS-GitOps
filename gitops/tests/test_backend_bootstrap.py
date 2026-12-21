import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path("scripts/bootstrap-terraform-backend.sh")
DEV = Path("infra/environments/dev")
ACCOUNT = "1" * 12
AWS_DOUBLE = r"""
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
with Path("calls.jsonl").open("a") as stream:
    print(json.dumps(args), file=stream)
assert os.environ["AWS_REGION"] == os.environ["AWS_DEFAULT_REGION"]
action = args[1]
if action == "get-caller-identity":
    print("1" * 12)
elif action == "head-bucket":
    status = os.getenv("HEAD", "404")
    if status != "200":
        print(f"Error ({status}) when calling the HeadBucket operation", file=sys.stderr)
        sys.exit(1)
elif action == "get-bucket-location":
    print(os.getenv("LOCATION", "None"))
elif action == "get-bucket-encryption":
    print(os.getenv("KMS_KEY", "None"))
elif action == "get-bucket-policy":
    if not Path("policy.json").exists():
        print("An error occurred (NoSuchBucketPolicy)", file=sys.stderr)
        sys.exit(1)
    print(Path("policy.json").read_text())
elif action == "put-bucket-policy":
    if os.environ.get("FAIL_BUCKET_POLICY"):
        sys.exit(7)
    Path("policy.json").write_text(args[args.index("--policy") + 1])
"""


@pytest.fixture
def backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    SCRIPT.parent.mkdir()
    DEV.mkdir(parents=True)
    shutil.copy(ROOT / SCRIPT, SCRIPT)
    shutil.copy(ROOT / "Makefile", "Makefile")
    aws = tmp_path / "aws"
    aws.write_text(f"#!{sys.executable}\n{AWS_DOUBLE}")
    aws.chmod(0o755)
    terraform = tmp_path / "terraform"
    terraform.write_text('#!/bin/sh\necho "$@" > terraform.log\n')
    terraform.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("AWS_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setenv("AWS_REGION", "eu-west-2")
    return DEV / "backend.hcl"


def run(*args: str, **variables: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, env={**os.environ, **variables}, capture_output=True, text=True, check=False
    )


def bootstrap(region: str = "us-east-1", **variables: str) -> subprocess.CompletedProcess[str]:
    return run("bash", str(SCRIPT), "dev", region, "--execute", **variables)


def calls() -> list[list[str]]:
    return [json.loads(line) for line in Path("calls.jsonl").read_text().splitlines()]


@pytest.mark.parametrize("environment", ["dev", "staging", "prod", "account"])
def test_preview_is_offline_without_credentials(backend: Path, environment: str) -> None:
    result = run("make", "backend-preview", f"ENV={environment}", AWS_REGION="", AWS_ACCOUNT_ID="")
    assert result.returncode == 0, result.stderr
    assert f"mlops-terraform-state-{environment}-AWS_ACCOUNT_ID-AWS_REGION" in result.stdout
    assert f'key = "{environment}/terraform.tfstate"' in result.stdout
    assert not Path("calls.jsonl").exists() and not Path("terraform.log").exists()
    assert not list(Path("infra").rglob("backend.hcl"))


@pytest.mark.parametrize("region", ["us-east-1", "eu-west-2"])
def test_bootstrap_matches_preview_and_protects_the_bucket(backend: Path, region: str) -> None:
    preview = run("bash", str(SCRIPT), "dev", region)
    assert not backend.exists() and not Path("calls.jsonl").exists()
    result = bootstrap(region)
    assert result.returncode == 0, result.stderr
    settings = backend.read_text()
    assert settings in preview.stdout
    assert backend.stat().st_mode & 0o777 == 0o600
    assert f'allowed_account_ids = ["{ACCOUNT}"]' in settings
    assert "use_lockfile = true" in settings and "encrypt = true" in settings
    assert f"arn:aws:kms:{region}:{ACCOUNT}:alias/aws/s3" in settings
    assert "dynamodb_table" not in settings
    actions = {call[1]: call for call in calls() if call[0] == "s3api"}
    create = actions["create-bucket"]
    assert create[create.index("--bucket") + 1] == f"mlops-terraform-state-dev-{ACCOUNT}-{region}"
    assert ("--create-bucket-configuration" in create) == (region != "us-east-1")
    assert "Status=Enabled" in actions["put-bucket-versioning"]
    assert actions["put-public-access-block"][-1].count("=true") == 4
    assert "aws:kms" in actions["put-bucket-encryption"][-1]
    assert "aws:SecureTransport" in actions["put-bucket-policy"][-1]
    for name, args in actions.items():
        if name != "create-bucket":
            assert args[args.index("--expected-bucket-owner") + 1] == ACCOUNT
    assert not any(call[0] == "dynamodb" for call in calls())
    assert not Path("terraform.log").exists()


@pytest.mark.parametrize("status", ["403", "400", "Timeout"])
def test_head_errors_do_not_trigger_creation(backend: Path, status: str) -> None:
    result = bootstrap(HEAD=status)
    assert result.returncode != 0 and status in result.stderr
    assert [call[1] for call in calls()] == ["get-caller-identity", "head-bucket"]
    assert not backend.exists()


def test_failed_policy_can_be_retried_without_replacing_it(backend: Path) -> None:
    assert bootstrap(FAIL_BUCKET_POLICY="true").returncode != 0
    assert not backend.exists()
    assert bootstrap(HEAD="200").returncode == 0
    policy = Path("policy.json")
    existing = json.loads(policy.read_text())
    existing["Statement"][0]["Resource"].reverse()
    policy.write_text(json.dumps(existing))
    assert bootstrap(HEAD="200").returncode == 0
    assert backend.exists()
    actions = [call[1] for call in calls()]
    assert actions.count("create-bucket") == 1
    assert actions.count("put-bucket-policy") == 2


@pytest.mark.parametrize("variables", [{"KMS_KEY": "custom"}, {"LOCATION": "eu-west-2"}, {}])
def test_existing_bucket_conflicts_stop_before_mutation(
    backend: Path, variables: dict[str, str]
) -> None:
    Path("policy.json").write_text('{"Statement":[]}')
    assert bootstrap(HEAD="200", **variables).returncode != 0
    assert not any(call[1].startswith(("create-", "put-")) for call in calls())
    assert not backend.exists()


def test_wrong_session_stops_before_s3(backend: Path) -> None:
    assert bootstrap(AWS_ACCOUNT_ID="2" * 12).returncode != 0
    assert [call[1] for call in calls()] == ["get-caller-identity"]
    assert not backend.exists()


def test_bad_inputs_or_existing_configuration_fail_locally(backend: Path) -> None:
    assert bootstrap(AWS_ACCOUNT_ID="").returncode != 0
    assert bootstrap(AWS_ACCOUNT_ID="abc").returncode != 0
    assert bootstrap('broken"region').returncode != 0
    backend.write_text('bucket = "existing"')
    assert bootstrap().returncode != 0
    assert backend.read_text() == 'bucket = "existing"'
    assert not Path("calls.jsonl").exists()


def test_init_requires_backend_and_clean_preserves_state(backend: Path) -> None:
    assert run("make", "init", "ENV=dev").returncode != 0
    assert not Path("terraform.log").exists()
    backend.write_text('bucket = "example"')
    assert run("make", "init", "ENV=dev").returncode == 0
    assert Path("terraform.log").read_text().split() == [
        f"-chdir={DEV}",
        "init",
        "-input=false",
        "-backend-config=backend.hcl",
    ]
    (DEV / ".terraform").mkdir()
    files = ["terraform.tfstate", "terraform.tfstate.backup", ".terraform/terraform.tfstate"]
    for name in files:
        (DEV / name).write_text("preserve")
    assert run("make", "clean").returncode == 0
    assert backend.exists()
    assert all((DEV / name).read_text() == "preserve" for name in files)


@pytest.mark.parametrize("environment", ["dev", "staging", "prod", "account"])
def test_roots_require_a_terraform_version_with_s3_lockfiles(environment: str) -> None:
    main = (ROOT / f"infra/environments/{environment}/main.tf").read_text()
    assert 'required_version = ">= 1.11"' in main
