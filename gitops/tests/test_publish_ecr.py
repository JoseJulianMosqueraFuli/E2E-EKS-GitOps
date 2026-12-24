import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    from gitops.scripts import publish_ecr

WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/publish-ecr.yml").read_text())
JOB = WORKFLOW["jobs"]["publish"]
VALIDATE = next(s for s in JOB["steps"] if s.get("name") == "Validate release inputs")
ROLE = "arn:aws:iam::111111111111:role/mlops-dev-ecr-publisher"
SERVER, SERVER_VERSION = JOB["env"]["MLFLOW_IMAGE"].split(":")
MLFLOW = f"mlops-dev-{SERVER}"
TRAINER = "mlops-dev-trainer"
MONITOR = "mlops-dev-monitoring"
SHA = "a" * 40
VERSION = "1.2.3"


class Registry:
    DEVNULL = subprocess.DEVNULL

    def __init__(self) -> None:
        self.tags: dict[tuple[str, str], str] = {}
        self.writes: list[tuple[str, str]] = []
        self.pulls: list[str] = []
        self.failure = "ImageNotFound"
        self.source = publish_ecr.mlflow_inputs()
        self.interrupt = False

    def check_output(self, cmd: list[str]) -> bytes:
        if cmd[:3] == ["docker", "image", "inspect"]:
            assert cmd[-1] in self.pulls
            return json.dumps(
                {
                    "org.opencontainers.image.revision": SHA,
                    "io.mlops.mlflow-inputs": self.source,
                }
            ).encode()
        assert cmd[:3] == ["aws", "ecr", "batch-get-image"]
        repo = cmd[cmd.index("--repository-name") + 1]
        tag = cmd[cmd.index("--image-ids") + 1].removeprefix("imageTag=")
        body = self.tags.get((repo, tag))
        if body is None:
            error = {"failureCode": self.failure, "imageId": {"imageTag": tag}}
            return json.dumps({"images": [], "failures": [error]}).encode()
        identifier = {
            "imageTag": tag,
            "imageDigest": "sha256:" + hashlib.sha256(body.encode()).hexdigest(),
        }
        item = {"imageManifest": body, "imageId": identifier}
        return json.dumps({"images": [item], "failures": []}).encode()

    def run(self, cmd: list[str], *, check: bool, stdout: int | None = None) -> None:
        assert check
        if cmd[:2] == ["docker", "pull"]:
            assert "@sha256:" in cmd[-1]
            self.pulls.append(cmd[-1])
            return
        if cmd[:2] == ["docker", "tag"]:
            assert cmd[2] in self.pulls
            return
        if cmd[:2] == ["docker", "push"]:
            repo, tag = cmd[-1].split("/")[-1].split(":")
            assert tag.startswith("sha-")
            body = json.dumps({"config": {"digest": f"{repo}-{tag}"}})
        else:
            assert cmd[:3] == ["aws", "ecr", "put-image"]
            if self.interrupt:
                raise subprocess.CalledProcessError(1, cmd)
            repo = cmd[cmd.index("--repository-name") + 1]
            tag = cmd[cmd.index("--image-tag") + 1]
            uri = cmd[cmd.index("--image-manifest") + 1]
            body = Path(uri.removeprefix("file://")).read_text()
            digest = cmd[cmd.index("--image-digest") + 1]
            assert digest == "sha256:" + hashlib.sha256(body.encode()).hexdigest()
        assert (repo, tag) not in self.tags
        self.tags[repo, tag] = body
        self.writes.append((repo, tag))


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Registry:
    registry = Registry()
    monkeypatch.setattr(publish_ecr, "subprocess", registry)
    for key, value in {
        "REGISTRY": "ecr.invalid",
        "DEPLOY_ENV": "dev",
        "GITHUB_SHA": SHA,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "MLFLOW_IMAGE": JOB["env"]["MLFLOW_IMAGE"],
        "PLATFORM_VERSION": VERSION,
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }.items():
        monkeypatch.setenv(key, value)
    return registry


def prepare() -> dict[str, str]:
    output = Path(os.environ["GITHUB_OUTPUT"])
    output.write_text("")
    with patch.object(sys, "argv", ["publish_ecr.py", "prepare"]):
        publish_ecr.main()
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


def publish(plan: dict[str, str]) -> None:
    with (
        patch.object(sys, "argv", ["publish_ecr.py", "publish"]),
        patch.dict(os.environ, SCAN_PLAN=json.dumps(plan)),
    ):
        publish_ecr.main()


def test_first_publication_and_retry(registry: Registry) -> None:
    plan = prepare()
    assert all(plan[name] == "build" for name in ("trainer", "mlflow", "monitoring"))
    assert registry.writes == []
    publish(plan)
    assert len(registry.tags) == 6
    for repo, tag in ((TRAINER, VERSION), (MLFLOW, SERVER_VERSION), (MONITOR, VERSION)):
        assert registry.tags[repo, tag] == registry.tags[repo, f"sha-{SHA}"]
    registry.writes.clear()
    retry = prepare()
    assert len(registry.pulls) == 3
    assert all(retry[name].startswith("sha256:") for name in ("trainer", "mlflow", "monitoring"))
    publish(retry)
    assert registry.writes == []


def test_resume_after_failed_retag(registry: Registry) -> None:
    registry.interrupt = True
    with pytest.raises(subprocess.CalledProcessError):
        publish(prepare())
    assert registry.writes == [(TRAINER, f"sha-{SHA}")]
    registry.interrupt = False
    publish(prepare())
    assert len(registry.writes) == len(registry.tags) == 6


def test_next_commit_reuses_mlflow_only(
    registry: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish(prepare())
    registry.writes.clear()
    new_sha = "b" * 40
    monkeypatch.setenv("GITHUB_SHA", new_sha)
    with pytest.raises(ValueError, match="revision"):
        prepare()
    monkeypatch.setenv("PLATFORM_VERSION", "1.2.4")
    registry.source = "changed"
    with pytest.raises(ValueError, match="mlflow-inputs"):
        prepare()
    assert not registry.writes
    registry.source = publish_ecr.mlflow_inputs()
    plan = prepare()
    assert plan["trainer"] == plan["monitoring"] == "build"
    assert plan["mlflow"].startswith("sha256:")
    publish(plan)
    assert len(registry.writes) == 5
    assert registry.tags[MLFLOW, SERVER_VERSION] == registry.tags[MLFLOW, f"sha-{new_sha}"]


def test_reject_conflicts_before_any_push(registry: Registry) -> None:
    plan = prepare()
    registry.tags[MONITOR, VERSION] = "changed during the scans"
    with pytest.raises(ValueError, match="changed during scanning"):
        publish(plan)
    registry.tags[MONITOR, f"sha-{SHA}"] = "different manifest"
    with pytest.raises(ValueError, match="disagree"):
        prepare()
    assert not registry.writes


def test_lookup_errors_are_not_missing_tags(registry: Registry) -> None:
    registry.failure = "KmsError"
    with pytest.raises(ValueError, match="KmsError"):
        prepare()
    assert not registry.writes


def test_reject_invalid_manifest_digest(registry: Registry) -> None:
    registry.tags[TRAINER, VERSION] = "original"
    lookup = registry.check_output

    def corrupt(cmd: list[str]) -> bytes:
        response = json.loads(lookup(cmd))
        for image in response["images"]:
            image["imageManifest"] = "unexpected manifest"
        return json.dumps(response).encode()

    with patch.object(registry, "check_output", side_effect=corrupt):
        with pytest.raises(ValueError, match="Invalid manifest"):
            prepare()
    assert not registry.pulls and not registry.writes


def test_verify_alias_after_publication(registry: Registry) -> None:
    plan = prepare()
    run = registry.run

    def lose_alias(cmd: list[str], *, check: bool, stdout: int | None = None) -> None:
        run(cmd, check=check, stdout=stdout)
        if cmd[:3] == ["aws", "ecr", "put-image"]:
            del registry.tags[TRAINER, VERSION]

    with patch.object(registry, "run", side_effect=lose_alias):
        with pytest.raises(ValueError, match="Could not verify both tags"):
            publish(plan)
    assert registry.writes == [(TRAINER, f"sha-{SHA}"), (TRAINER, VERSION)]


@pytest.mark.parametrize(
    "key,value",
    [("DEPLOY_ENV", "prod"), ("GITHUB_EVENT_NAME", "push"), ("PLATFORM_VERSION", "latest")],
)
def test_only_manual_dev_releases(
    registry: Registry, monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit):
        prepare()
    assert not registry.pulls and not registry.writes


def test_only_manual_main_job_can_request_dev_credentials() -> None:
    triggers = WORKFLOW.get("on", WORKFLOW.get(True))
    assert set(triggers) == {"workflow_dispatch"}
    assert triggers["workflow_dispatch"]["inputs"]["environment"]["options"] == ["dev"]
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert JOB["if"] == "github.ref == 'refs/heads/main' && inputs.environment == 'dev'"
    assert JOB["environment"] == "dev"
    assert JOB["permissions"] == {"contents": "read", "id-token": "write"}
    steps = JOB["steps"]
    actions = {s["uses"].split("@")[0]: s for s in steps if "uses" in s}
    assert actions["actions/checkout"]["with"]["persist-credentials"] is False
    credentials = actions["aws-actions/configure-aws-credentials"]
    assert steps.index(VALIDATE) < steps.index(credentials)
    inputs = credentials["with"]
    assert VALIDATE["env"]["ROLE"] == inputs["role-to-assume"] == "${{ vars.AWS_ROLE_ARN }}"
    assert VALIDATE["env"]["REGION"] == inputs["aws-region"] == "${{ vars.AWS_REGION }}"


@pytest.mark.parametrize(
    "role,region,valid",
    [
        (ROLE, "us-east-1", True),
        (ROLE, "ap-southeast-2", True),
        (ROLE, "", False),
        (ROLE, "invalid", False),
        ("", "us-east-1", False),
        (ROLE.replace(":role/", ":user/"), "us-east-1", False),
        (ROLE.replace("1111", "abcd"), "us-east-1", False),
        (ROLE.replace("1", "", 1), "us-east-1", False),
        (ROLE.replace("1", "0"), "us-east-1", False),
        (ROLE.replace("dev", "staging"), "us-east-1", False),
        (ROLE.replace("ecr-publisher", "other"), "us-east-1", False),
    ],
)
def test_release_inputs_before_aws_login(role: str, region: str, valid: bool) -> None:
    env = {"ROLE": role, "REGION": region, "PLATFORM_VERSION": VERSION, "DEPLOY_ENV": "dev"}
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", VALIDATE["run"]], env=env, capture_output=True, text=True
    )
    assert result.returncode == (0 if valid else 1), result.stdout + result.stderr


def terraform_block(path: str, header: str) -> str:
    text = (ROOT / "infra" / path / "main.tf").read_text()
    return " ".join(text.split(header + " {", 1)[1].split("\n}", 1)[0].split())


def test_publisher_trust_requires_github_audience_environment_and_branch() -> None:
    provider = terraform_block(
        "modules/ecr-publisher", 'resource "aws_iam_openid_connect_provider" "github"'
    )
    assert 'url = "https://token.actions.githubusercontent.com"' in provider
    assert 'client_id_list = ["sts.amazonaws.com"]' in provider
    role = terraform_block("modules/ecr-publisher", 'resource "aws_iam_role" "publisher"')
    assert "assume_role_policy = data.aws_iam_policy_document.trust.json" in role
    assert (
        "var.oidc_provider_arn == null || var.oidc_provider_arn == local.account_provider_arn"
        in role
    )
    trust = terraform_block("modules/ecr-publisher", 'data "aws_iam_policy_document" "trust"')
    assert trust.count("statement {") == 1
    assert 'actions = ["sts:AssumeRoleWithWebIdentity"]' in trust
    assert 'principals { type = "Federated" identifiers = [local.provider_arn] }' in trust
    claims = {
        "aud": "sts.amazonaws.com",
        "sub": "repo:${var.repository}:environment:${var.environment}",
        "ref": "refs/heads/main",
    }
    for claim, value in claims.items():
        assert (
            'condition { test = "StringEquals" '
            f'variable = "token.actions.githubusercontent.com:{claim}" '
            f'values = ["{value}"] }}'
        ) in trust


def test_publisher_permissions_are_scoped_to_the_image_repositories() -> None:
    policy = terraform_block("modules/ecr-publisher", 'data "aws_iam_policy_document" "publish"')
    statements = re.findall(r"statement \{ actions = (\[.*?\]) resources = (.*?) \}", policy)
    assert policy.count("statement {") == len(statements) == 2
    assert {scope: set(json.loads(actions)) for actions, scope in statements} == {
        '["*"]': {"ecr:GetAuthorizationToken"},
        "var.repository_arns": {
            "ecr:BatchCheckLayerAvailability",
            "ecr:InitiateLayerUpload",
            "ecr:UploadLayerPart",
            "ecr:CompleteLayerUpload",
            "ecr:PutImage",
            "ecr:BatchGetImage",
            "ecr:GetDownloadUrlForLayer",
        },
    }


@pytest.mark.parametrize("environment", ["dev", "staging", "prod"])
def test_publisher_uses_only_the_three_platform_repositories(environment: str) -> None:
    block = terraform_block(f"environments/{environment}", 'module "ecr_publisher"')
    assert 'source = "../../modules/ecr-publisher"' in block
    assert f'environment = "{environment}"' in block
    assert "repository = var.github_repository" in block
    assert "oidc_provider_arn = var.github_oidc_provider_arn" in block
    assert f"create_oidc_provider = {'true' if environment == 'dev' else 'false'}" in block
    assert (
        'repository_arns = [for name in ["trainer", "mlflow_server", "monitoring"] '
        ": module.ecr.repository_arns[name]]"
    ) in block


def test_trivy_scans_each_commit_tag_even_when_reusing_images() -> None:
    steps = JOB["steps"]
    resolve = next(i for i, step in enumerate(steps) if step.get("id") == "resolve")
    assert steps[resolve]["run"] == "python3 gitops/scripts/publish_ecr.py prepare"
    builds = [step for step in steps if step.get("with", {}).get("load")]
    scans = [step for step in steps if "trivy-action" in step.get("uses", "")]
    for key, build, scan in zip(("trainer", "mlflow", "monitoring"), builds, scans, strict=True):
        assert build["if"] == f"steps.resolve.outputs.{key} == 'build'"
        assert resolve < steps.index(build) < steps.index(scan) < len(steps) - 1
        assert "if" not in scan
        assert scan["with"]["image-ref"] == build["with"]["tags"]
        assert scan["with"]["image-ref"].endswith(":sha-${{ github.sha }}")
        assert scan["with"]["exit-code"] == "1"
        label = (
            "io.mlops.mlflow-inputs=${{ steps.resolve.outputs.mlflow_inputs }}"
            if key == "mlflow"
            else "org.opencontainers.image.revision=${{ github.sha }}"
        )
        assert build["with"]["labels"] == label
    assert steps[-1]["run"] == "python3 gitops/scripts/publish_ecr.py publish"
    assert steps[-1]["env"]["SCAN_PLAN"] == "${{ toJSON(steps.resolve.outputs) }}"
