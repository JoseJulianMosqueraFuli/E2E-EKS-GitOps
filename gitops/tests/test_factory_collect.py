import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2]), *sys.path]):
    from scripts.factory import collect

REPO = "example/platform"
HEAD = "1" * 40
MERGE = "2" * 40
ISSUE = {"number": 7, "state": "open", "body": "private"}
PR = {
    "number": 8,
    "head": {"sha": HEAD},
    "state": "closed",
    "merged": True,
    "merge_commit_sha": MERGE,
    "title": "private",
}
RUN = {"id": 15, "workflow_id": 6, "head_sha": HEAD, "status": "completed", "conclusion": "failure"}
SERVICE = {
    "spec": {"predictor": {"annotations": {"mlops-platform/model-version": "3"}}},
    "status": {"conditions": [{"type": "Ready", "status": "True"}], "url": "private"},
}
APP = {
    "status": {"sync": {"status": "Synced", "revision": MERGE}, "health": {"status": "Healthy"}},
    "spec": {"destination": {"server": "private"}},
}


@pytest.fixture(autouse=True)
def api(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.delenv("GH_TOKEN", raising=False)
    factory = Mock()
    monkeypatch.setattr(collect, "HTTPSConnection", factory)
    connection = factory.return_value
    connection.getresponse.return_value.status = 200
    return connection


@pytest.fixture(autouse=True)
def kubectl(monkeypatch: pytest.MonkeyPatch) -> Mock:
    run = Mock()
    monkeypatch.setattr(collect.subprocess, "run", run)
    return run


def _responses(*data: dict) -> list[bytes]:
    return [json.dumps(item).encode() for item in data]


def test_github_uses_pr_head_and_excludes_free_text(
    api: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GH_TOKEN", "private")
    runs = {"workflow_runs": [{**RUN, "display_title": "private", "logs_url": "private"}]}
    api.getresponse.return_value.read.side_effect = _responses(ISSUE, PR, runs)
    evidence = collect.github_evidence(REPO, 7, 8)
    assert [call.args for call in api.request.call_args_list] == [
        ("GET", f"/repos/{REPO}/issues/7"),
        ("GET", f"/repos/{REPO}/pulls/8"),
        ("GET", f"/repos/{REPO}/actions/runs?head_sha={HEAD}&per_page=100"),
    ]
    assert api.request.call_args.kwargs["headers"]["Authorization"] == "Bearer private"
    assert evidence["issue"] == {"number": 7, "state": "open"}
    assert evidence["pr"]["head_sha"] == HEAD
    assert evidence["pr"]["merged"] is True
    assert evidence["pr"]["merge_commit_sha"] == MERGE
    assert evidence["runs"] == [RUN]
    assert not evidence["unavailable"]
    assert "private" not in json.dumps(evidence)


def test_ignores_synthetic_merge_sha_and_mismatched_runs(api: Mock) -> None:
    pr = {**PR, "merged": False, "state": "open"}
    runs = {"workflow_runs": [RUN, {**RUN, "head_sha": MERGE}, {**RUN, "conclusion": "private"}]}
    api.getresponse.return_value.read.side_effect = _responses(ISSUE, pr, runs)
    evidence = collect.github_evidence(REPO, 7, 8)
    assert "Authorization" not in api.request.call_args.kwargs["headers"]
    assert evidence["pr"]["merge_commit_sha"] is None
    assert evidence["runs"] == [RUN]
    assert evidence["unavailable"] == ["runs"]


def test_missing_pr_does_not_fall_back_to_unfiltered_runs(api: Mock) -> None:
    api.getresponse.side_effect = [
        Mock(status=200, read=Mock(return_value=json.dumps(ISSUE))),
        Mock(status=403),
    ]
    evidence = collect.github_evidence(REPO, 7, 8)
    assert api.request.call_count == 2
    assert evidence["issue"]["state"] == "open"
    assert evidence["runs"] == []
    assert evidence["unavailable"] == ["pr", "runs"]


def test_github_failures_never_leak_response_data(api: Mock) -> None:
    api.getresponse.return_value.read.side_effect = [TimeoutError("private"), b"private"]
    evidence = collect.github_evidence(REPO, 7, 8)
    assert evidence["unavailable"] == ["issue", "pr", "runs"]
    assert "private" not in json.dumps(evidence)


@pytest.mark.parametrize("args", [("x/..", 1, 2), ("x/y?a", 1, 2), (REPO, 1, False), (REPO, -1, 2)])
def test_invalid_repository_or_number_fails_before_network(api: Mock, args: tuple) -> None:
    with pytest.raises(ValueError):
        collect.github_evidence(*args)
    api.request.assert_not_called()


def test_cluster_uses_only_named_reads_and_keeps_model_and_git_separate(kubectl: Mock) -> None:
    kubectl.side_effect = [Mock(stdout=data) for data in _responses(SERVICE, APP)]
    evidence = collect.cluster_evidence("kind-demo")
    prefix = ["kubectl", "--context", "kind-demo", "get"]
    assert [call.args[0] for call in kubectl.call_args_list] == [
        prefix + ["inferenceservices.serving.kserve.io", "pump-leak", "-n", "models", "-o", "json"],
        prefix + ["applications.argoproj.io", "model-serving-dev", "-n", "argocd", "-o", "json"],
    ]
    assert evidence == {
        "inference_service": {"ready": "True", "model_version": "3"},
        "application": {"sync": "Synced", "health": "Healthy", "revision": MERGE},
        "unavailable": [],
    }


def test_cluster_redacts_errors_and_invalid_annotations(kubectl: Mock) -> None:
    service = {
        "status": SERVICE["status"],
        "spec": {"predictor": {"annotations": {"mlops-platform/model-version": "private"}}},
    }
    kubectl.side_effect = [
        Mock(stdout=json.dumps(service)),
        subprocess.CalledProcessError(1, "kubectl", stderr="private"),
    ]
    evidence = collect.cluster_evidence("kind-demo")
    assert evidence["inference_service"] == {"ready": "True", "model_version": None}
    assert evidence["unavailable"] == ["inference_service", "application"]
    assert "private" not in json.dumps(evidence)


@pytest.mark.parametrize("context", ["", "--help", "x\ny", "x;echo"])
def test_cluster_requires_explicit_context(kubectl: Mock, context: str) -> None:
    with pytest.raises(ValueError):
        collect.cluster_evidence(context)
    kubectl.assert_not_called()
