import argparse
import logging
import re
import shlex
from pathlib import Path
from typing import Any

import yaml


def _mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("expected a YAML mapping")
    return value


def _masks_failure(command: str) -> bool:
    command = command.replace("\\\n", "")
    if "||" not in command:
        return False
    command = re.sub(r"\$\{\{.*?\}\}", "EXPRESSION", command, flags=re.DOTALL)
    tokens = shlex.shlex(command, posix=True, punctuation_chars=True)
    tokens.whitespace_split = True
    previous = ""
    for token in tokens:
        if previous.lstrip(")") == "||" and token == "true":
            return True
        previous = token
    return False


def _allows_failure(node: dict[str, Any]) -> bool:
    return str(node.get("continue-on-error", False)).lower() != "false"


def _check_job(job: dict[str, Any], location: str) -> list[str]:
    errors = []
    if _allows_failure(job):
        errors.append(f"{location}: continue-on-error must be false")
    steps = job.get("steps", [])
    if not isinstance(steps, list):
        raise ValueError("expected a list of steps")
    blocking = set()
    reports = {}
    for number, raw_step in enumerate(steps, start=1):
        step = _mapping(raw_step)
        where = f"{location} step {number}"
        if _allows_failure(step):
            errors.append(f"{where}: continue-on-error must be false")
        if "run" in step and _masks_failure(str(step["run"])):
            errors.append(f"{where}: shell command masks failure with || true")
        action = str(step.get("uses", "")).partition("@")[0].lower()
        if action != "aquasecurity/trivy-action":
            continue
        inputs = _mapping(step.get("with", {}))
        target = (
            str(inputs.get("scan-type", "image")),
            str(inputs.get("scan-ref", ".")),
            str(inputs.get("image-ref", "")),
        )
        if str(inputs.get("exit-code")) == "1":
            blocking.add(target)
        elif inputs.get("format") == "sarif" and inputs.get("output"):
            reports[where] = target
        else:
            errors.append(f"{where}: Trivy requires exit-code 1")
    for where, target in reports.items():
        if target not in blocking:
            errors.append(f"{where}: Trivy SARIF report needs a matching scan with exit-code 1")
    return errors


def check_gates(root: Path) -> list[str]:
    directory = root / ".github" / "workflows"
    if directory.parent.is_symlink() or directory.is_symlink():
        return ["refusing to follow a symlink to workflows"]
    paths = sorted(p for p in directory.iterdir() if p.suffix in (".yml", ".yaml"))
    if not paths:
        return ["no workflows found in .github/workflows"]
    errors = []
    for path in paths:
        if path.is_symlink() or not path.is_file():
            errors.append(f"{path.name!r}: expected a regular workflow file")
            continue
        try:
            workflow = _mapping(yaml.safe_load(path.read_text(encoding="utf-8")))
            jobs = _mapping(workflow.get("jobs"))
            if not jobs:
                raise ValueError("workflow contains no jobs")
            for name, job in jobs.items():
                errors.extend(_check_job(_mapping(job), f"{path.name!r} job {name!r}"))
        except (yaml.YAMLError, RecursionError):
            errors.append(f"{path.name!r}: invalid workflow YAML")
        except ValueError as error:
            errors.append(f"{path.name!r}: {error}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Check GitHub Actions failure policies")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    logging.basicConfig(format="%(levelname)s %(message)s", level=logging.INFO)
    try:
        errors = check_gates(args.root)
    except OSError as error:
        logging.error("Cannot read workflows: %s", error)
        return 1
    for message in errors:
        logging.error("%s", message)
    if errors:
        return 1
    logging.info("Workflow gate checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
