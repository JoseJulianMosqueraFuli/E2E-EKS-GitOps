import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / "scripts/factory/check_gates.py"
TRIVY = "aquasecurity/trivy-action@v0.36.0"


def check(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(CHECKER), "--root", str(root)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=10,
    )


def workflow(root: Path, job: dict) -> Path:
    path = root / ".github/workflows/pr.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump({"jobs": {"test": job}}), encoding="utf-8")
    return path


def test_current_workflows_pass() -> None:
    result = check(ROOT)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "make validate || true",
        "pytest||true; echo ok",
        "make lint || \\\n  true",
        "cd gitops\npytest || # keep going\n true",
        "(make test)||true",
    ],
)
def test_detects_shell_failure_masking(tmp_path: Path, command: str) -> None:
    workflow(tmp_path, {"steps": [{"run": command}]})
    result = check(tmp_path)
    assert result.returncode == 1
    assert "pr.yaml" in result.stderr and "step 1" in result.stderr and "|| true" in result.stderr


def test_ignores_documentation_comments_expressions_and_literal_text(tmp_path: Path) -> None:
    job = {
        "continue-on-error": False,
        "steps": [
            {
                "name": "Never add || true",
                "if": "${{ inputs.test || true }}",
                "continue-on-error": "false",
                "run": (
                    "echo 'pytest || true'\n"
                    "make lint # never || true\n"
                    "echo ${{ inputs.x || true }}"
                ),
            },
            {"uses": "example/action@v1", "with": {"continue-on-error": True}},
        ],
    }
    workflow(tmp_path, job)
    result = check(tmp_path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("flag", [True, "${{ matrix.experimental }}", "true"])
def test_flags_both_job_and_step_continue_on_error(tmp_path: Path, flag: str | bool) -> None:
    step = {"run": "pytest", "continue-on-error": flag}
    workflow(tmp_path, {"continue-on-error": flag, "steps": [step]})
    result = check(tmp_path)
    assert result.returncode == 1
    assert result.stderr.count("continue-on-error") == 2


@pytest.mark.parametrize("inputs", [{}, {"exit-code": "0"}, {"exit-code": 2}, {"exit-code": True}])
def test_trivy_must_block_even_when_another_scan_is_blocking(tmp_path: Path, inputs: dict) -> None:
    steps = [{"uses": TRIVY, "with": {"exit-code": "1"}}, {"uses": TRIVY, "with": inputs}]
    workflow(tmp_path, {"steps": steps})
    result = check(tmp_path)
    assert result.returncode == 1
    assert "step 2" in result.stderr and "exit-code" in result.stderr


@pytest.mark.parametrize("scan_type, expected", [("fs", 0), ("config", 1)])
def test_sarif_requires_a_matching_gate(tmp_path: Path, scan_type: str, expected: int) -> None:
    report = {"format": "sarif", "output": "results.sarif", "scan-type": "fs"}
    gate = {"scan-type": scan_type, "exit-code": 1}
    workflow(tmp_path, {"steps": [{"uses": TRIVY, "with": report}, {"uses": TRIVY, "with": gate}]})
    result = check(tmp_path)
    assert result.returncode == expected, result.stderr


def test_untrusted_workflows_are_only_read_as_data(tmp_path: Path) -> None:
    marker = tmp_path / "executed"
    path = workflow(tmp_path, {"steps": [{"run": f"touch {marker}"}]})
    assert check(tmp_path).returncode == 0
    path.write_text(f"!!python/object/apply:os.system ['touch {marker}']", encoding="utf-8")
    assert check(tmp_path).returncode == 1
    assert not marker.exists()


def test_no_workflows_and_symlinks_fail_closed(tmp_path: Path) -> None:
    directory = tmp_path / ".github/workflows"
    directory.mkdir(parents=True)
    assert check(tmp_path).returncode == 1
    (directory / "pr.yml").symlink_to(ROOT / ".github/workflows/ci.yml")
    assert check(tmp_path).returncode == 1
