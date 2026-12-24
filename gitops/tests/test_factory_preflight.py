import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2]), *sys.path]):
    from scripts.factory import preflight

REPO = "acme/pump"
BASE = f"/repos/{REPO}"
TOKEN = "offline-test-only"
APPROVAL = {"type": "required_reviewers", "reviewers": [{"type": "User", "reviewer": {"id": 1}}]}
SELECTED = {"protected_branches": False, "custom_branch_policies": True}
APP_BYPASS = {"actor_type": "Integration", "actor_id": 99, "bypass_mode": "always"}
RULES = f"{BASE}/rules/branches/main?per_page=100"
ENVIRONMENTS = f"{BASE}/environments?per_page=100"
VARIABLES = f"{BASE}/actions/variables?per_page=100"
SECRETS = f"{BASE}/actions/secrets?per_page=100"


def _policies(name: str) -> str:
    return f"{BASE}/environments/{name}/deployment-branch-policies?per_page=100"


def _secrets(name: str) -> str:
    return f"{BASE}/environments/{name}/secrets?per_page=100"


def _configured() -> dict[str, object]:
    checks = [{"context": name, "integration_id": 15368} for name in preflight.REQUIRED_CHECKS]
    review = {
        "required_approving_review_count": 1,
        "require_code_owner_review": True,
        "dismiss_stale_reviews_on_push": True,
    }
    names = ("factory-builder", "factory-reviewers", "factory-publisher")
    environments = [
        {"name": name, "protection_rules": [APPROVAL], "deployment_branch_policy": SELECTED}
        for name in names
    ]
    variables = {
        "FACTORY_MODEL": "claude-opus-5-6",
        "FACTORY_APP_CLIENT_ID": "Iv23liExample",
        "FACTORY_BOT": "pump-factory[bot]",
    }
    rulesets = [
        {"id": 1, "name": "main", "target": "branch", "enforcement": "active"},
        {"id": 2, "name": "approval", "target": "branch", "enforcement": "active"},
        {"id": 3, "name": "tags", "target": "tag", "enforcement": "active"},
    ]
    return {
        BASE: {"default_branch": "main"},
        f"{BASE}/labels/factory%3Abuild": {"name": "factory:build"},
        RULES: [
            {"type": "required_signatures"},
            {"type": "required_linear_history"},
            {"type": "pull_request", "parameters": {"required_approving_review_count": 0}},
            {"type": "pull_request", "parameters": review},
            {"type": "required_status_checks", "parameters": {"required_status_checks": checks}},
        ],
        ENVIRONMENTS: {"total_count": 3, "environments": environments},
        _policies("factory-builder"): {"branch_policies": [{"name": "main", "type": "branch"}]},
        _policies("factory-publisher"): {"branch_policies": [{"name": "main", "type": "branch"}]},
        _policies("factory-reviewers"): {
            "branch_policies": [{"name": "refs/pull/*/merge", "type": "branch"}]
        },
        _secrets("factory-builder"): {"secrets": [{"name": "ANTHROPIC_API_KEY"}]},
        _secrets("factory-reviewers"): {"secrets": [{"name": "ANTHROPIC_API_KEY"}]},
        _secrets("factory-publisher"): {"secrets": [{"name": "FACTORY_APP_PRIVATE_KEY"}]},
        VARIABLES: {"variables": [{"name": k, "value": v} for k, v in variables.items()]},
        SECRETS: {"secrets": [{"name": "UNRELATED"}]},
        f"{BASE}/rulesets?includes_parents=true&per_page=100": rulesets,
        f"{BASE}/rulesets/1": {"bypass_actors": []},
        f"{BASE}/rulesets/2": {
            "bypass_actors": [
                {"actor_type": "RepositoryRole", "actor_id": 5, "bypass_mode": "pull_request"}
            ]
        },
    }


class FakeGitHub:
    def __init__(self) -> None:
        self.routes = _configured()
        self.requests: list[tuple[str, str, dict]] = []

    def __call__(self, host: str, timeout: int) -> Mock:
        assert host == "api.github.com"
        connection = Mock()

        def request(method: str, path: str, headers: dict) -> None:
            self.requests.append((method, path, headers))
            data = self.routes.get(path)
            response = connection.getresponse.return_value
            response.status = 404 if data is None else 200
            response.read.return_value = json.dumps(data).encode()

        connection.request.side_effect = request
        return connection

    def environment(self, name: str) -> dict:
        data = self.routes[ENVIRONMENTS]
        assert isinstance(data, dict)
        return next(item for item in data["environments"] if item["name"] == name)


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(preflight, "HTTPSConnection", fake)
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    return fake


def _run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", ["preflight", "--repo", "git@github.com:acme/pump.git"])
    code = preflight.main()
    return code, capsys.readouterr().out


def test_configured_repository_passes_with_read_only_requests(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, output = _run(monkeypatch, capsys)
    assert code == 0, output
    assert output.splitlines()[-1] == "0 failed, 0 not verified, 17 passed"
    assert "OK   factory switch: FACTORY_ENABLED is not true yet" in output
    assert TOKEN not in output
    assert {method for method, _, _ in github.requests} == {"GET"}
    assert all(headers["Authorization"] == f"Bearer {TOKEN}" for *_, headers in github.requests)
    assert f"{BASE}/rulesets/3" not in [path for _, path, _ in github.requests]


def test_current_repository_needs_setup_and_a_token_for_private_settings(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GH_TOKEN")
    del github.routes[f"{BASE}/labels/factory%3Abuild"]
    github.routes[ENVIRONMENTS] = {"total_count": 1, "environments": [{"name": "copilot"}]}
    github.routes[RULES] = [
        {"type": "required_signatures"},
        {"type": "required_linear_history"},
        {"type": "pull_request", "parameters": {"required_approving_review_count": 0}},
        {"type": "required_status_checks", "parameters": {"required_status_checks": []}},
    ]
    code, output = _run(monkeypatch, capsys)
    assert code == 1
    assert output.splitlines() == [
        "FAIL label factory:build: create it",
        "OK   signed commits",
        "FAIL pull request review: require one approval, code owner review, "
        "dismissal of stale approvals",
        "FAIL required checks: add ML Platform Tests, Kubernetes Validate, Security Scan, "
        "Factory verdict",
        "FAIL environment factory-builder: create it with required reviewers",
        "FAIL environment factory-reviewers: create it with required reviewers",
        "FAIL environment factory-publisher: create it with required reviewers",
        "SKIP repository variables: set GH_TOKEN to read variables",
        "SKIP repository secrets: set GH_TOKEN to read secret names",
        "SKIP ruleset bypass: set GH_TOKEN to read bypass actors",
        "6 failed, 3 not verified, 1 passed",
    ]
    assert all("Authorization" not in headers for *_, headers in github.requests)
    assert not any("secrets" in path or "variables" in path for _, path, _ in github.requests)


def _required(github: FakeGitHub, contexts: list[str]) -> None:
    rules = github.routes[RULES]
    assert isinstance(rules, list)
    rules[-1]["parameters"]["required_status_checks"] = [{"context": c} for c in contexts]


MISCONFIGURATIONS = {
    "FAIL review matrix checks: remove Factory / security; Factory verdict covers them": (
        lambda g: _required(g, [*preflight.REQUIRED_CHECKS, "Factory / security"])
    ),
    "FAIL required checks: add Factory verdict": (
        lambda g: _required(g, list(preflight.REQUIRED_CHECKS[:-1]))
    ),
    "FAIL pull request review: require dismissal of stale approvals": (
        lambda g: g.routes[RULES][3]["parameters"].update(dismiss_stale_reviews_on_push=False)
    ),
    "FAIL signed commits: require signed commits": (
        lambda g: g.routes.update({RULES: g.routes[RULES][1:]})
    ),
    "FAIL linear history: require linear history": (lambda g: g.routes[RULES].pop(1)),
    "FAIL ruleset bypass: remove main: app 99": (
        lambda g: g.routes.update({f"{BASE}/rulesets/1": {"bypass_actors": [APP_BYPASS]}})
    ),
    "FAIL repository secrets: move ANTHROPIC_API_KEY to their environments": (
        lambda g: g.routes.update({SECRETS: {"secrets": [{"name": "ANTHROPIC_API_KEY"}]}})
    ),
    "FAIL repository variables: set FACTORY_BOT": (
        lambda g: g.routes[VARIABLES]["variables"][2].update(value="pump-factory")
    ),
    "FAIL factory-reviewers approval: add a required reviewer": (
        lambda g: g.environment("factory-reviewers").update(protection_rules=[])
    ),
    "FAIL factory-builder branches: select only the main branch instead of protected branches "
    "only": (
        lambda g: g.environment("factory-builder").update(
            deployment_branch_policy={"protected_branches": True, "custom_branch_policies": False}
        )
    ),
    "FAIL factory-publisher branches: select only the main branch": (
        lambda g: g.environment("factory-publisher").update(deployment_branch_policy=None)
    ),
    "FAIL factory-publisher branches: allow only the main branch": (
        lambda g: g.routes[_policies("factory-publisher")]["branch_policies"].append(
            {"name": "factory/*", "type": "branch"}
        )
    ),
    "FAIL factory-reviewers branches: allow only the refs/pull/*/merge branch": (
        lambda g: g.routes.update(
            {_policies("factory-reviewers"): {"branch_policies": [{"name": "main"}]}}
        )
    ),
    "FAIL factory-builder secrets: add ANTHROPIC_API_KEY": (
        lambda g: g.routes.update({_secrets("factory-builder"): {"secrets": []}})
    ),
    "FAIL factory-publisher secrets: remove ANTHROPIC_API_KEY": (
        lambda g: g.routes[_secrets("factory-publisher")]["secrets"].append(
            {"name": "ANTHROPIC_API_KEY"}
        )
    ),
    "FAIL factory-builder secrets: cannot read it (HTTP 404)": (
        lambda g: g.routes.pop(_secrets("factory-builder"))
    ),
    "SKIP ruleset bypass: GH_TOKEN cannot read bypass actors": (
        lambda g: g.routes.update({f"{BASE}/rulesets/2": {"name": "approval"}})
    ),
}


@pytest.mark.parametrize("expected", MISCONFIGURATIONS)
def test_each_unsafe_setting_is_reported(
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    expected: str,
) -> None:
    MISCONFIGURATIONS[expected](github)
    code, output = _run(monkeypatch, capsys)
    assert code == 1
    lines = output.splitlines()
    assert expected in lines
    assert len([line for line in lines if line[:4] in ("FAIL", "SKIP")]) == 1, output


def test_reviewers_need_a_pull_request_restriction(github: FakeGitHub) -> None:
    github.environment("factory-reviewers").update(deployment_branch_policy=None)
    results = preflight.preflight(REPO, TOKEN)
    assert (
        "FAIL",
        "factory-reviewers branches",
        "select only the refs/pull/*/merge branch",
    ) in results
    assert _policies("factory-reviewers") not in [path for _, path, _ in github.requests]


def test_enabled_factory_is_reported_without_failing(github: FakeGitHub) -> None:
    variables = github.routes[VARIABLES]
    assert isinstance(variables, dict)
    variables["variables"].append({"name": "FACTORY_ENABLED", "value": "true"})
    assert ("OK", "factory switch", "enabled") in preflight.preflight(REPO, TOKEN)


def test_unreadable_repository_stops_after_one_request(github: FakeGitHub) -> None:
    del github.routes[BASE]
    assert preflight.preflight(REPO, TOKEN) == [("FAIL", "repository", "cannot read it (HTTP 404)")]
    assert len(github.requests) == 1


@pytest.mark.parametrize(
    "value",
    ["https://github.com/acme/pump", "https://github.com/acme/pump.git", "acme/pump", "acme/pump/"],
)
def test_accepts_remote_urls(value: str) -> None:
    assert preflight.repository(value) == REPO


@pytest.mark.parametrize(
    "value", ["acme", "acme/..", "acme/pump?x=1", "https://example.com/acme/pump", "a/b/c"]
)
def test_invalid_repository_fails_before_network(github: FakeGitHub, value: str) -> None:
    with pytest.raises(ValueError):
        preflight.preflight(value, TOKEN)
    assert github.requests == []
