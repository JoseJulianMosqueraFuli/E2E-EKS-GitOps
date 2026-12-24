import argparse
import base64
import hashlib
import html
import json
import os
import re
import subprocess
from pathlib import Path

from scripts.factory import agent

HEADINGS = ("Objetivo", "Archivos editables", "Criterios de aceptación", "Verificación")
ALLOWED = re.compile(
    r"products/pump-leak/model\.yaml|ml-platform/src/(?:models|data)/[a-z][a-z0-9_]*\.py"
)
RULES = ("engineering", "architecture", "security", "ml-architecture", "python", "ml-engineering")
TESTS = ("products/tests/test_pump_leak.py", "ml-platform/tests/test_product.py")


def parse_spec(body: str) -> dict:
    parts = re.split(r"^### ([^\n]+)\n", body.replace("\r\n", "\n"), flags=re.MULTILINE)
    if parts[0].strip() or tuple(parts[1::2]) != HEADINGS:
        raise ValueError("Use the factory issue form without changing headings")
    objective, scope, acceptance, command = [p.strip() for p in parts[2::2]]
    if any(not v or v == "_No response_" or len(v) > 3000 for v in (objective, acceptance)):
        raise ValueError("An objective and acceptance criteria are required")
    files = [line.strip() for line in scope.splitlines()]
    if not 1 <= len(files) <= 3 or len(set(files)) != len(files):
        raise ValueError("Specify one to three distinct files")
    if not all(ALLOWED.fullmatch(path) for path in files):
        raise ValueError("Path outside the factory scope")
    if command not in ("make test-products", "make test-unit"):
        raise ValueError("Unsupported verification target")
    return dict(objective=objective, files=files, acceptance=acceptance, verification=command)


def editable(root: Path, spec: dict) -> dict:
    result = {}
    for name in spec["files"]:
        path = root / name
        if not ALLOWED.fullmatch(name) or path.resolve() != path or not path.parent.is_dir():
            raise ValueError("Invalid editable file")
        result[name] = path.read_text(encoding="utf-8") if path.exists() else None
    return result


def context(root: Path, spec: dict) -> dict:
    rules = ["AGENTS.md", *(f".agents/rules/{name}.md" for name in RULES)]
    return {
        "spec": spec,
        "editable": editable(root, spec),
        "rules": {path: (root / path).read_text(encoding="utf-8") for path in rules},
        "tests": {path: (root / path).read_text(encoding="utf-8") for path in TESTS},
    }


def materialize(root: Path, spec: dict, edits: list[dict]) -> None:
    original = editable(root, spec)
    result = original.copy()
    if not isinstance(edits, list) or not 1 <= len(edits) <= agent.MAX_EDITS:
        raise ValueError("Missing or excessive edits")
    for entry in edits:
        if (
            not isinstance(entry, dict)
            or set(entry) != {"path", "old", "new"}
            or not all(isinstance(v, str) and "\x00" not in v for v in entry.values())
        ):
            raise ValueError("Invalid edit")
        path, old, new = entry["path"], entry["old"], entry["new"]
        if path not in result:
            raise ValueError("Edit exceeds issue scope")
        content = result[path]
        if content is None and not old:
            result[path] = new
        elif content is not None and old and content.count(old) == 1:
            result[path] = content.replace(old, new, 1)
        else:
            raise ValueError("An edit did not match exactly once")
        if not result[path].strip() or len(result[path].encode()) > 60_000:
            raise ValueError("Invalid result size")
    if result == original:
        raise ValueError("No changes proposed")
    for path, text in result.items():
        if text != original[path]:
            (root / path).write_text(text, encoding="utf-8")


def fingerprint(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()[:20]


def check_authorization(issue: dict, current: dict) -> None:
    if (
        current["number"] != issue["number"]
        or current["state"] != "open"
        or current["body"] != issue["body"]
        or "factory:build" not in {label["name"] for label in current["labels"]}
    ):
        raise ValueError("Issue changed or build authorization was withdrawn")


def review_context(root: Path, event: dict) -> dict:
    pr = event["pull_request"]
    head = pr["head"]
    branch = re.fullmatch(r"factory/(\d+)-(\d+)-([a-f0-9]{20})", head["ref"])
    if not branch or head["repo"]["full_name"] != os.environ["GITHUB_REPOSITORY"]:
        raise ValueError("Expected an internal factory branch")
    issue = json.loads(Path(os.environ["FACTORY_ISSUE"]).read_text())
    body = issue["body"]
    if str(issue["number"]) != branch[1] or fingerprint(body) != branch[3]:
        raise ValueError("The issue changed after authorization")
    check_authorization(issue, issue)
    spec = parse_spec(body)
    base, commit = pr["base"]["sha"], head["sha"]
    if not all(re.fullmatch("[a-f0-9]{40}", sha) for sha in (base, commit)):
        raise ValueError("Invalid git revision")
    command = ["git", "diff", "--no-ext-diff", "--no-textconv", "--no-renames"]
    revision = f"{base}...{commit}"
    changed = subprocess.check_output(command + ["--name-only", revision], text=True)
    if not changed.strip() or not set(changed.splitlines()) <= set(spec["files"]):
        raise ValueError("PR exceeds approved scope")
    diff = subprocess.check_output(command + [revision], text=True)
    return {**context(root, spec), "diff": diff}


def report_usage(action: str) -> None:
    for call in agent.USAGE:
        counts = ", ".join(f"{name}={value}" for name, value in call.items())
        print(f"::notice title=Factory usage::{action}: {counts}".replace("%", "%25"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["propose", "materialize", "prepare-publication", *agent.REVIEWERS]
    )
    action = parser.parse_args().action
    try:
        run(action)
    finally:
        report_usage(action)


def run(action: str) -> None:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    root = Path.cwd()
    if action in agent.REVIEWERS:
        passed, explanation = agent.review(action, review_context(root, event))
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as summary:
            summary.write(f"<pre>{html.escape(explanation)}</pre>\n")
        if not passed:
            raise SystemExit("Review blocked. See job summary.")
        return
    issue = event["issue"]
    body = issue["body"]
    spec = parse_spec(body)
    if action == "propose":
        edits = agent.propose(context(root, spec))
        payload = base64.b64encode(json.dumps(edits, ensure_ascii=False).encode()).decode()
        run = int(os.environ["GITHUB_RUN_ID"])
        branch = f"factory/{int(issue['number'])}-{run}-{fingerprint(body)}"
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"proposal={payload}\nbranch={branch}\n")
    else:
        if action == "prepare-publication":
            check_authorization(issue, json.loads(Path(os.environ["FACTORY_ISSUE"]).read_text()))
        edits = json.loads(base64.b64decode(os.environ["PROPOSAL"], validate=True))
        materialize(root, spec, edits)


if __name__ == "__main__":
    main()
