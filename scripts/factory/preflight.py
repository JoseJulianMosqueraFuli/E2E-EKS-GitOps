import argparse
import json
import os
import re
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
from urllib.parse import quote

from scripts.factory import agent

LABEL = "factory:build"
SECRETS = {
    "factory-builder": "ANTHROPIC_API_KEY",
    "factory-reviewers": "ANTHROPIC_API_KEY",
    "factory-publisher": "FACTORY_APP_PRIVATE_KEY",
}
DEFAULT_BRANCH_ONLY = ("factory-builder", "factory-publisher")
PULL_REQUEST_REF = "refs/pull/*/merge"
REQUIRED_CHECKS = ("ML Platform Tests", "Kubernetes Validate", "Security Scan", "Factory verdict")
MATRIX_CHECKS = tuple(f"Factory / {role}" for role in agent.REVIEWERS)
VARIABLES = {
    "FACTORY_MODEL": re.compile(r"[a-z0-9][a-z0-9.-]{0,99}"),
    "FACTORY_APP_CLIENT_ID": re.compile(r"[A-Za-z0-9.]{1,100}"),
    "FACTORY_BOT": re.compile(r"[a-z0-9][a-z0-9-]{0,99}\[bot\]"),
}
REPOSITORY = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)?"
    r"([A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}?)(?:\.git)?/?"
)

Result = tuple[str, str, str]


def repository(value: str) -> str:
    match = REPOSITORY.fullmatch(value.strip())
    if not match or match[1].split("/")[1] in (".", ".."):
        raise ValueError("Expected a GitHub owner/repository")
    return match[1]


def _get(path: str, token: str | None) -> tuple[int, object]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "factory-preflight"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with closing(HTTPSConnection("api.github.com", timeout=15)) as connection:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            status = response.status
            raw = response.read(2_000_001)
    except (OSError, HTTPException):
        return 0, None
    if status != 200:
        return status, None
    if len(raw) > 2_000_000:
        return 0, None
    try:
        return status, json.loads(raw)
    except (ValueError, RecursionError):
        return 0, None


def _items(data: object, key: str) -> list[dict]:
    values = data.get(key) if isinstance(data, dict) else None
    return [item for item in values if isinstance(item, dict)] if isinstance(values, list) else []


def _names(data: object, key: str) -> set[str] | None:
    values = data.get(key) if isinstance(data, dict) else None
    if not isinstance(data, dict) or not isinstance(values, list):
        return None
    if data.get("total_count", len(values)) != len(values):
        return None
    return {item["name"] for item in _items(data, key) if isinstance(item.get("name"), str)}


def _unreadable(check: str, status: int) -> Result:
    return "FAIL", check, f"cannot read it (HTTP {status})"


def check_branch(rules: object, branch: str) -> list[Result]:
    if not isinstance(rules, list):
        return [("FAIL", f"rules for {branch}", "cannot read the active rules")]
    parameters: dict[str, list[dict]] = {}
    for rule in rules:
        if isinstance(rule, dict) and isinstance(rule.get("type"), str):
            value = rule.get("parameters")
            parameters.setdefault(rule["type"], []).append(value if isinstance(value, dict) else {})
    results = []
    signed = "required_signatures" in parameters
    results.append(
        ("OK" if signed else "FAIL", "signed commits", "" if signed else "require signed commits")
    )
    if "required_linear_history" not in parameters:
        results.append(("FAIL", "linear history", "require linear history"))
    reviews = parameters.get("pull_request", [])
    missing = []
    if not any(
        type(p.get("required_approving_review_count")) is int
        and p["required_approving_review_count"] >= 1
        for p in reviews
    ):
        missing.append("one approval")
    if not any(p.get("require_code_owner_review") is True for p in reviews):
        missing.append("code owner review")
    if not any(p.get("dismiss_stale_reviews_on_push") is True for p in reviews):
        missing.append("dismissal of stale approvals")
    results.append(
        ("FAIL", "pull request review", "require " + ", ".join(missing))
        if missing
        else ("OK", "pull request review", "")
    )
    contexts = {
        check.get("context")
        for p in parameters.get("required_status_checks", [])
        for check in _items(p, "required_status_checks")
    }
    absent = [name for name in REQUIRED_CHECKS if name not in contexts]
    results.append(
        ("FAIL", "required checks", "add " + ", ".join(absent))
        if absent
        else ("OK", "required checks", "")
    )
    blocking = [name for name in MATRIX_CHECKS if name in contexts]
    if blocking:
        results.append(
            (
                "FAIL",
                "review matrix checks",
                "remove " + ", ".join(blocking) + "; Factory verdict covers them",
            )
        )
    return results


def check_environment(
    base: str, environment: dict | None, name: str, branch: str, token: str | None
) -> list[Result]:
    if environment is None:
        return [("FAIL", f"environment {name}", "create it with required reviewers")]
    results = []
    approved = any(
        rule.get("type") == "required_reviewers" and _items(rule, "reviewers")
        for rule in _items(environment, "protection_rules")
    )
    results.append(
        ("OK", f"{name} approval", "")
        if approved
        else ("FAIL", f"{name} approval", "add a required reviewer")
    )
    policy = environment.get("deployment_branch_policy")
    check = f"{name} branches"
    allowed = branch if name in DEFAULT_BRANCH_ONLY else PULL_REQUEST_REF
    expected = {(allowed, "branch")}
    if not isinstance(policy, dict):
        results.append(("FAIL", check, f"select only the {allowed} branch"))
    elif policy.get("custom_branch_policies") is not True:
        fix = f"select only the {allowed} branch"
        results.append(("FAIL", check, f"{fix} instead of protected branches only"))
    else:
        path = f"{base}/environments/{quote(name, safe='')}/deployment-branch-policies"
        status, data = _get(f"{path}?per_page=100", token)
        policies = {
            (item.get("name"), item.get("type")) for item in _items(data, "branch_policies")
        }
        if status != 200 or _names(data, "branch_policies") is None:
            results.append(_unreadable(check, status))
        elif policies != expected:
            results.append(("FAIL", check, f"allow only the {allowed} branch"))
        else:
            results.append(("OK", check, ""))
    check = f"{name} secrets"
    if not token:
        return [*results, ("SKIP", check, "set GH_TOKEN to read secret names")]
    status, data = _get(f"{base}/environments/{quote(name, safe='')}/secrets?per_page=100", token)
    names = _names(data, "secrets")
    if status != 200 or names is None:
        return [*results, _unreadable(check, status)]
    wanted = SECRETS[name]
    extra = sorted(names & (set(SECRETS.values()) - {wanted}))
    if wanted not in names:
        results.append(("FAIL", check, f"add {wanted}"))
    elif extra:
        results.append(("FAIL", check, "remove " + ", ".join(extra)))
    else:
        results.append(("OK", check, ""))
    return results


def check_settings(base: str, token: str | None) -> list[Result]:
    if not token:
        return [
            ("SKIP", "repository variables", "set GH_TOKEN to read variables"),
            ("SKIP", "repository secrets", "set GH_TOKEN to read secret names"),
            ("SKIP", "ruleset bypass", "set GH_TOKEN to read bypass actors"),
        ]
    results = []
    status, data = _get(f"{base}/actions/variables?per_page=100", token)
    if status != 200 or _names(data, "variables") is None:
        results.append(_unreadable("repository variables", status))
    else:
        values = {item.get("name"): item.get("value") for item in _items(data, "variables")}
        invalid = [
            name
            for name, pattern in VARIABLES.items()
            if not isinstance(value := values.get(name), str) or not pattern.fullmatch(value)
        ]
        results.append(
            ("FAIL", "repository variables", "set " + ", ".join(invalid))
            if invalid
            else ("OK", "repository variables", "")
        )
        enabled = values.get("FACTORY_ENABLED") == "true"
        results.append(
            ("OK", "factory switch", "enabled" if enabled else "FACTORY_ENABLED is not true yet")
        )
    status, data = _get(f"{base}/actions/secrets?per_page=100", token)
    names = _names(data, "secrets")
    if status != 200 or names is None:
        results.append(_unreadable("repository secrets", status))
    else:
        shared = sorted(names & set(SECRETS.values()))
        results.append(
            ("FAIL", "repository secrets", "move " + ", ".join(shared) + " to their environments")
            if shared
            else ("OK", "repository secrets", "")
        )
    status, data = _get(f"{base}/rulesets?includes_parents=true&per_page=100", token)
    if status != 200 or not isinstance(data, list) or len(data) >= 100:
        return [*results, _unreadable("ruleset bypass", status)]
    apps = []
    for summary in data:
        if not isinstance(summary, dict) or summary.get("target") != "branch":
            continue
        if summary.get("enforcement") != "active" or type(summary.get("id")) is not int:
            continue
        status, ruleset = _get(f"{base}/rulesets/{summary['id']}", token)
        actors = ruleset.get("bypass_actors") if isinstance(ruleset, dict) else None
        if status != 200 or not isinstance(actors, list):
            return [*results, ("SKIP", "ruleset bypass", "GH_TOKEN cannot read bypass actors")]
        apps += [
            f"{summary.get('name')}: app {actor.get('actor_id')}"
            for actor in actors
            if isinstance(actor, dict) and actor.get("actor_type") == "Integration"
        ]
    results.append(
        ("FAIL", "ruleset bypass", "remove " + "; ".join(apps))
        if apps
        else ("OK", "ruleset bypass", "")
    )
    return results


def preflight(repo: str, token: str | None) -> list[Result]:
    base = f"/repos/{repository(repo)}"
    status, info = _get(base, token)
    branch = info.get("default_branch") if isinstance(info, dict) else None
    if status != 200 or not isinstance(branch, str) or not branch:
        return [_unreadable("repository", status)]
    status, _ = _get(f"{base}/labels/{quote(LABEL, safe='')}", token)
    results: list[Result] = [
        (
            ("OK", f"label {LABEL}", "")
            if status == 200
            else ("FAIL", f"label {LABEL}", "create it" if status == 404 else f"HTTP {status}")
        )
    ]
    status, rules = _get(f"{base}/rules/branches/{quote(branch, safe='')}?per_page=100", token)
    results += check_branch(rules, branch)
    status, data = _get(f"{base}/environments?per_page=100", token)
    if status != 200 or not isinstance(data, dict):
        results.append(_unreadable("environments", status))
    else:
        environments = {item.get("name"): item for item in _items(data, "environments")}
        for name in SECRETS:
            results += check_environment(base, environments.get(name), name, branch, token)
    return results + check_settings(base, token)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the GitHub setup of the factory")
    parser.add_argument("--repo", required=True, help="owner/repository or its GitHub URL")
    args = parser.parse_args()
    token = os.environ.get("GH_TOKEN") or None
    if token and (not token.isascii() or not token.isprintable() or " " in token):
        raise SystemExit("GH_TOKEN is malformed")
    try:
        results = preflight(args.repo, token)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    for status, check, detail in results:
        print(f"{status:<4} {check}" + (f": {detail}" if detail else ""))
    failed = sum(status == "FAIL" for status, _, _ in results)
    skipped = sum(status == "SKIP" for status, _, _ in results)
    print(f"{failed} failed, {skipped} not verified, {len(results) - failed - skipped} passed")
    return 1 if failed or skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
