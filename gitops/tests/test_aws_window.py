import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

TERRAFORM = """#!/usr/bin/env bash
echo "terraform $*" >> "$CALLS"
case "$*" in
  *"output -json platform_config"*)
    echo '{"AWS_ACCOUNT_ID":"111111111111","AWS_REGION":"us-east-1"}' ;;
  *"output -json flux_runtime_config"*) cat <<'JSON'
{"aws_account_id":"111111111111","region":"us-east-1","cluster_name":"mlops-dev-cluster",
 "vpc_id":"vpc-1","kms_key_id":"arn:aws:kms:us-east-1:111111111111:key/1",
 "alb_irsa_role":"arn:aws:iam::111111111111:role/alb","ebs_irsa_role":"arn:aws:iam::111111111111:role/ebs",
 "ca_irsa_role":"arn:aws:iam::111111111111:role/ca"}
JSON
  ;;
esac
"""

RECORDER = """#!/usr/bin/env bash
echo "{name} $*" >> "$CALLS"
{body}
"""


def make_root(tmp_path, kubectl_body="exit 0"):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "infra/environments/dev").mkdir(parents=True)
    (root / "gitops/platform").mkdir(parents=True)
    (root / "gitops/scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/aws-window.sh", root / "scripts/aws-window.sh")
    shutil.copy(
        ROOT / "gitops/platform/flux.env.example", root / "gitops/platform/flux.env.example"
    )
    for name in ["validate-aws-config.py", "validate-flux-config.py"]:
        shutil.copy(ROOT / "gitops/scripts" / name, root / "gitops/scripts" / name)
    installer = root / "gitops/scripts/install-gitops-controllers.sh"
    installer.write_text(
        "#!/usr/bin/env bash\n"
        'echo "installer $1 ENVIRONMENT=$ENVIRONMENT KUBE_CONTEXT=$KUBE_CONTEXT '
        'FLUX_CONFIG_FILE=${FLUX_CONFIG_FILE:-}" >> "$CALLS"\n'
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "terraform": TERRAFORM,
        "aws": RECORDER.format(name="aws", body="exit 0"),
        "kubectl": RECORDER.format(name="kubectl", body=kubectl_body),
    }
    for name, content in stubs.items():
        path = bin_dir / name
        path.write_text(content)
        path.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(tmp_path / "calls.log"),
        "WINDOW_LOG": str(tmp_path / "timeline.log"),
    }
    env.pop("AWS_REGION", None)
    return root, env


def window(root, env, *args):
    return subprocess.run(
        ["bash", str(root / "scripts/aws-window.sh"), *args],
        env=env,
        capture_output=True,
        text=True,
    )


def calls(env):
    path = Path(env["CALLS"])
    return path.read_text().splitlines() if path.exists() else []


def test_unknown_command_is_rejected(tmp_path):
    root, env = make_root(tmp_path)
    assert window(root, env, "destroy").returncode == 2
    assert window(root, env, "up", "--force").returncode == 2


@pytest.mark.parametrize("command", ["foundation", "up", "down"])
def test_dry_run_never_calls_providers(tmp_path: Path, command: str) -> None:
    root, env = make_root(tmp_path)
    result = window(root, env, command)
    assert result.returncode == 0, result.stderr
    assert calls(env) == []
    assert "dry-run:" in result.stdout


def test_dry_run_down_orders_cleanup_before_the_cluster_teardown(tmp_path):
    root, env = make_root(tmp_path)
    steps = [line for line in window(root, env, "down").stdout.splitlines() if "dry-run:" in line]
    joined = "\n".join(steps)
    assert joined.index("delete applicationset") < joined.index("delete pvc")
    assert joined.index("delete pvc") < joined.index("cluster_enabled=false")
    assert joined.index("cluster_enabled=false") < joined.index("delete-log-group")
    assert joined.index("delete-log-group") < joined.index("report ")
    assert "delete pvc --all --all-namespaces" in joined
    assert "--region AWS_REGION" in joined
    assert "/aws/eks/mlops-dev-cluster/cluster" in joined


def test_explicit_report_only_reads_terraform_outputs_and_aws(tmp_path: Path) -> None:
    root, env = make_root(tmp_path)
    result = window(root, env, "report")
    assert result.returncode == 0, result.stderr
    lines = calls(env)
    assert [line.split()[2:] for line in lines[:2]] == [
        ["output", "-json", "platform_config"],
        ["output", "-json", "flux_runtime_config"],
    ]
    assert [line.split()[:3] for line in lines[2:]] == [
        ["aws", "eks", "describe-cluster"],
        ["aws", "ec2", "describe-volumes"],
        ["aws", "ec2", "describe-nat-gateways"],
        ["aws", "ec2", "describe-addresses"],
        ["aws", "logs", "describe-log-groups"],
    ]


def test_up_writes_platform_config_from_terraform_outputs(tmp_path):
    root, env = make_root(tmp_path)
    result = window(root, env, "up", "--execute")
    assert result.returncode == 0, result.stderr
    aws_env = (root / "gitops/platform/aws.env").read_text().splitlines()
    assert aws_env == ["AWS_ACCOUNT_ID=111111111111", "AWS_REGION=us-east-1"]
    flux_env = (root / "gitops/platform/flux.env").read_text()
    assert "REPLACE_" not in flux_env
    assert "cluster_name=mlops-dev-cluster" in flux_env
    installer = [line for line in calls(env) if line.startswith("installer")]
    assert [line.split()[1] for line in installer] == ["install", "reconcile", "applications"]
    assert all("ENVIRONMENT=dev KUBE_CONTEXT=mlops-dev-cluster" in line for line in installer)
    assert installer[1].endswith("gitops/platform/flux.env")


def test_down_still_tears_down_the_cluster_when_kubernetes_is_unreachable(tmp_path):
    root, env = make_root(tmp_path, kubectl_body="exit 1")
    result = window(root, env, "down", "--execute")
    assert result.returncode == 0, result.stderr
    lines = calls(env)
    assert not any(line.startswith("kubectl") and " delete" in line for line in lines)
    assert any("apply -var cluster_enabled=false" in line for line in lines)
    assert any("logs delete-log-group" in line for line in lines)
    assert lines[-1].startswith("aws logs describe-log-groups ")
    assert "Kubernetes cleanup incomplete" in Path(env["WINDOW_LOG"]).read_text()


@pytest.mark.parametrize(
    "value,executes", [("1", True), ("0", False), ("true", False), ("", False)]
)
def test_make_targets_only_execute_with_execute_1(value, executes):
    result = subprocess.run(
        ["make", "-n", "-C", str(ROOT), "window-down", f"EXECUTE={value}"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert ("--execute" in result.stdout) is executes


def test_dry_run_down_bounds_kubernetes_cleanup(tmp_path):
    root, env = make_root(tmp_path)
    env["WINDOW_CLEANUP_SECONDS"] = "300"
    output = window(root, env, "down").stdout
    assert "--timeout=150s" in output
    assert "--timeout=300s" in output
