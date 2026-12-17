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
    connection: Mock = factory.return_value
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
        "sources": {"kserve": "consultada", "argocd": "consultada"},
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
    assert evidence["sources"] == {"kserve": "consultada", "argocd": "error_kubectl"}
    assert evidence["unavailable"] == ["inference_service", "application"]
    assert "private" not in json.dumps(evidence)


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (FileNotFoundError("private"), "kubectl_ausente"),
        (subprocess.TimeoutExpired("private", 15), "tiempo_agotado"),
        (
            subprocess.CalledProcessError(
                1, "kubectl", stderr=b"Error from server (Forbidden): private"
            ),
            "acceso_denegado",
        ),
        (
            subprocess.CalledProcessError(
                1, "kubectl", stderr=b"Error from server (NotFound): private"
            ),
            "recurso_no_encontrado",
        ),
    ],
)
def test_distinguishes_kubectl_errors_from_argo_status(
    kubectl: Mock, failure: Exception, reason: str
) -> None:
    kubectl.side_effect = [failure, Mock(stdout=json.dumps(APP).encode())]
    evidence = collect.cluster_evidence("kind-demo")
    assert evidence["sources"] == {"kserve": reason, "argocd": "consultada"}
    assert evidence["application"]["health"] == "Healthy"
    assert "private" not in json.dumps(evidence)


@pytest.mark.parametrize("context", ["", "--help", "x\ny", "x;echo"])
def test_cluster_requires_explicit_context(kubectl: Mock, context: str) -> None:
    with pytest.raises(ValueError):
        collect.cluster_evidence(context)
    kubectl.assert_not_called()


@pytest.fixture
def service_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setattr(collect, "SERVICE_ACCOUNT", tmp_path)
    (tmp_path / "token").write_text("offline-test-only\n", encoding="ascii")
    tls = Mock()
    monkeypatch.setattr(collect.ssl, "create_default_context", tls)
    return tls


def test_in_cluster_only_reads_the_named_service_with_mounted_credentials(
    api: Mock, kubectl: Mock, service_account: Mock, tmp_path: Path
) -> None:
    api.getresponse.return_value.read.return_value = json.dumps(SERVICE).encode()
    evidence = collect.cluster_evidence("in-cluster")
    service_account.assert_called_once_with(cafile=str(tmp_path / "ca.crt"))
    assert isinstance(collect.HTTPSConnection, Mock)
    collect.HTTPSConnection.assert_called_once_with(
        "kubernetes.default.svc", timeout=10, context=service_account.return_value
    )
    api.request.assert_called_once_with(
        "GET",
        "/apis/serving.kserve.io/v1beta1/namespaces/models/inferenceservices/pump-leak",
        headers={"Accept": "application/json", "Authorization": "Bearer offline-test-only"},
    )
    api.close.assert_called_once()
    kubectl.assert_not_called()
    assert evidence == {
        "inference_service": {"ready": "True", "model_version": "3"},
        "application": {"sync": None, "health": None, "revision": None},
        "sources": {"kserve": "consultada", "argocd": "no_consultada"},
        "unavailable": [],
    }


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (302, "error_http"),
        (401, "autenticacion_rechazada"),
        (403, "acceso_denegado"),
        (404, "recurso_no_encontrado"),
        (503, "error_http"),
    ],
)
def test_in_cluster_never_follows_redirects_or_exposes_error_responses(
    service_account: Mock, api: Mock, kubectl: Mock, status: int, reason: str
) -> None:
    api.getresponse.return_value.status = status
    evidence = collect.cluster_evidence("in-cluster")
    assert evidence["unavailable"] == ["inference_service"]
    assert evidence["sources"] == {"kserve": reason, "argocd": "no_consultada"}
    assert evidence["inference_service"] == {"ready": None, "model_version": None}
    assert api.request.call_count == 1
    api.getresponse.return_value.read.assert_not_called()
    kubectl.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("token", "credenciales_ausentes"),
        ("ca", "error_tls"),
        ("timeout", "tiempo_agotado"),
        ("connection", "error_conexion"),
        ("malformed", "respuesta_invalida"),
        ("missing_predictor", "respuesta_invalida"),
        ("oversized", "respuesta_invalida"),
    ],
)
def test_in_cluster_errors_never_expose_the_token_or_fall_back_to_kubectl(
    tmp_path: Path,
    service_account: Mock,
    api: Mock,
    kubectl: Mock,
    capsys: pytest.CaptureFixture[str],
    failure: str,
    reason: str,
) -> None:
    if failure == "token":
        (tmp_path / "token").write_text("", encoding="ascii")
    elif failure == "ca":
        service_account.side_effect = OSError("offline-test-only")
    elif failure == "timeout":
        api.request.side_effect = TimeoutError("offline-test-only")
    elif failure == "connection":
        api.request.side_effect = OSError("offline-test-only")
    elif failure == "missing_predictor":
        api.getresponse.return_value.read.return_value = json.dumps(APP).encode()
    elif failure == "oversized":
        api.getresponse.return_value.read.return_value = (
            json.dumps(SERVICE).encode() + b" " * 2_000_000
        )
    else:
        api.getresponse.return_value.read.return_value = b"offline-test-only"
    evidence = collect.cluster_evidence("in-cluster")
    assert evidence["unavailable"] == ["inference_service"]
    assert evidence["sources"] == {"kserve": reason, "argocd": "no_consultada"}
    captured = capsys.readouterr()
    assert "offline-test-only" not in json.dumps(evidence) + captured.out + captured.err
    if failure in ("token", "ca"):
        api.request.assert_not_called()
    kubectl.assert_not_called()
