import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2]), *sys.path]):
    from scripts.factory import observe, triage

LATEST = {
    "model": "pump-leak",
    "version": "3",
    "alias": "champion",
    "run_id": "a" * 32,
    "git_commit": "b" * 40,
    "dataset_sha256": "c" * 64,
    "metric": "f1_score",
    "score": 0.96,
    "baseline": 0.46,
    "positive_recall": 0.92,
    "positive_precision": 0.95,
    "predictions": [0, 1],
}
READING = {
    "model": "pump-leak",
    "version": "3",
    "asset": "PUMP-01",
    "observed_at": "2020-01-01T00:00:00+00:00",
    "signal": 1,
    "demo": False,
    "raw": "private",
}
REMOTE = ["--repo", "org/platform", "--issue", "7", "--pr", "8", "--context", "kind-dev"]


@pytest.fixture(autouse=True)
def sources(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Mock:
    latest = tmp_path / "latest.json"
    latest.write_text(json.dumps(LATEST))
    monkeypatch.setattr(observe, "LATEST", latest)
    mock = Mock()
    monkeypatch.setattr(observe.collect, "github_evidence", mock.github)
    monkeypatch.setattr(observe.collect, "cluster_evidence", mock.cluster)
    monkeypatch.setattr(observe.agent, "explain", mock.explain)
    mock.github.return_value = {
        "repo": "org/platform",
        "issue": {"number": 7, "state": "open", "body": "private"},
        "pr": {
            "number": 8,
            "state": "closed",
            "merged": True,
            "head_sha": "d" * 40,
            "merge_commit_sha": LATEST["git_commit"],
        },
        "runs": [{"id": 1234, "status": "completed", "conclusion": "failure", "log": "private"}],
        "unavailable": [],
    }
    mock.cluster.return_value = {
        "inference_service": {"ready": "True", "model_version": "3"},
        "application": {"sync": "Synced", "health": "Healthy", "revision": LATEST["git_commit"]},
        "sources": {"kserve": "consultada", "argocd": "consultada"},
        "unavailable": [],
    }
    mock.explain.return_value = {"hechos": "Resumen para revisión."}
    return mock


def _reading(tmp_path: Path, **overrides: object) -> list[str]:
    path = tmp_path / "reading.json"
    path.write_text(json.dumps({**READING, **overrides}))
    return ["--reading", str(path)]


def test_local_triage_only_receives_minimal_facts_and_protects_simulations(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, sources: Mock
) -> None:
    args = [*REMOTE, *_reading(tmp_path, demo=True), "--triage", "--reference", "1"]
    draft = triage.GUIDANCE["C"].statements[0]
    with patch.object(triage, "_complete", side_effect=["C", draft]) as infer:
        assert observe.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["triaje"]["origen_a_revisar"] == "maquina"
    assert result["triaje"]["borrador_cliente"] == triage.DEMO_PREFIX + draft
    assert result["triaje"]["requiere_revision_humana"] is True
    sources.explain.assert_not_called()
    assert infer.call_count == 2
    for request in infer.call_args_list:
        assert (
            request.args[1]
            == "Service OK. Version verified. Leak detected. Reference check PASSED."
        )


def test_llm_failure_preserves_observation_without_publishing_a_diagnosis(
    capsys: pytest.CaptureFixture[str], sources: Mock
) -> None:
    with patch.object(triage, "_request", return_value={"choices": []}):
        assert observe.main([*REMOTE, "--triage"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["estado_servicio"] == "listo"
    assert result["estado_riesgo"] == "sin_lectura"
    assert result["requiere_revision_humana"] is True
    assert "triaje" not in result and "error" in result


def test_reference_requires_a_simulation(tmp_path: Path) -> None:
    with patch.object(triage, "_request") as infer, pytest.raises(SystemExit):
        observe.main([*_reading(tmp_path), "--triage", "--reference", "1"])
    infer.assert_not_called()


@pytest.mark.parametrize(
    "service,version,signal,reference,output",
    [
        ("listo", True, None, None, "C"),
        ("listo", True, 0, 1, "D"),
        ("listo", True, 1, 1, "B"),
        ("listo", False, 1, None, "C"),
        ("no_listo", True, 1, None, "C"),
        ("desconocido", None, None, None, "A"),
        ("listo", True, 1, None, "C extra"),
    ],
)
def test_reject_unsupported_llm_hypothesis(
    service: str, version: bool | None, signal: int | None, reference: int | None, output: str
) -> None:
    evidence = triage.Evidence(service, version, signal, reference, demo=True)
    with patch.object(triage, "_complete", return_value=output), pytest.raises(triage.TriageError):
        triage.diagnose(evidence)


def test_reject_unconstrained_customer_text() -> None:
    with patch.object(triage, "_complete", side_effect=["C", "Diagnóstico definitivo."]):
        with pytest.raises(triage.TriageError):
            triage.diagnose(triage.Evidence("listo", True, 1, None, demo=True))


def test_default_is_offline_and_examples_are_not_incidents(
    capsys: pytest.CaptureFixture[str], sources: Mock
) -> None:
    assert observe.main([]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["estado_riesgo"] == "sin_lectura"
    assert result["estado_servicio"] == "desconocido"
    assert result["fuentes"] == {
        "lectura": "no_consultada",
        "mlflow_local": "consultada",
        "github": "no_consultada",
        "kserve": "no_consultada",
        "argocd": "no_consultada",
    }
    assert result["requiere_revision_humana"] is True
    assert "0.9600" in result["hechos"][0]
    assert result["referencias_locales"]["run_id"] == LATEST["run_id"]
    assert result["faltantes"]
    assert not sources.mock_calls


def test_explicit_summary_never_falls_back_to_another_registry(tmp_path: Path) -> None:
    summary = tmp_path / "isolated.json"
    result = observe.report(None, None, None, latest_path=summary)
    assert result["fuentes"]["mlflow_local"] == "archivo_ausente"
    assert "run_id" not in result["referencias_locales"]
    summary.write_text(json.dumps({**LATEST, "version": "7", "run_id": "e" * 32}))
    result = observe.report(None, None, None, latest_path=summary)
    assert result["referencias_locales"]["run_id"] == "e" * 32
    assert result["referencias_locales"]["versiones"] == {"MLflow local": "7"}


@pytest.mark.parametrize(
    ("signal", "demo", "risk"),
    [
        (1, True, "simulacion"),
        (1, False, "indicios_para_revision"),
        (0, False, "sin_indicios_en_lectura"),
    ],
)
def test_inspection_is_time_bound_and_distinguishes_simulation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    signal: int,
    demo: bool,
    risk: str,
) -> None:
    assert observe.main(_reading(tmp_path, signal=signal, demo=demo)) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["estado_riesgo"] == risk
    assert result["referencias_locales"]["fecha_lectura"] == READING["observed_at"]
    assert "private" not in json.dumps(result)
    if demo:
        assert "simulación" in result["borrador_cliente"]
    else:
        assert "vigencia" in result["faltantes"][0]


def test_only_minimized_evidence_reaches_explain(
    sources: Mock, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    args = [*_reading(tmp_path), *REMOTE, "--ask", "¿Qué se sabe de PUMP-01?"]
    assert observe.main(args) == 0
    sources.github.assert_called_once_with("org/platform", 7, 8)
    sources.cluster.assert_called_once_with("kind-dev")
    result = json.loads(capsys.readouterr().out)
    assert result["divergencias"] == []
    assert result["estado_servicio"] == "listo"
    assert any("registro de origen" in item for item in result["faltantes"])
    assert result["explicacion"] == sources.explain.return_value
    payload = json.dumps(sources.explain.call_args.args)
    assert "failure" in payload and "KServe" in payload and "MLflow" in payload
    omitted = ["PUMP-01", "private", "2020-", "org/platform", "kind-dev", "1234", "predictions"]
    omitted.extend(str(LATEST[k]) for k in ("git_commit", "dataset_sha256", "run_id"))
    assert all(item not in payload for item in omitted)


def test_compares_git_revisions_but_keeps_independent_model_registries_separate(
    sources: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    cluster = sources.cluster.return_value
    cluster["inference_service"]["model_version"] = "2"
    cluster["application"]["revision"] = "e" * 40
    assert observe.main(REMOTE) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["estado_riesgo"] == "sin_lectura"
    assert len(result["divergencias"]) == 2
    assert all("SHA" in item for item in result["divergencias"])
    assert result["referencias_locales"]["versiones"] == {"MLflow local": "3", "KServe": "2"}
    sources.explain.assert_not_called()


def test_missing_or_unknown_revisions_are_never_treated_as_differences(
    sources: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    observe.LATEST.write_text(json.dumps({**LATEST, "git_commit": "unknown"}))
    sources.cluster.return_value["application"]["revision"] = None
    sources.cluster.return_value["unavailable"] = ["application"]
    assert observe.main(REMOTE) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["divergencias"] == []
    assert any("SHA" in item for item in result["faltantes"])
    assert any("Kubernetes" in item for item in result["faltantes"])


def test_inspection_survives_missing_local_summary_and_partial_evidence(
    sources: Mock,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(observe, "LATEST", tmp_path / "absent.json")
    sources.github.return_value.update(runs=[], unavailable=["runs"])
    assert observe.main([*_reading(tmp_path, version="2"), *REMOTE]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["estado_riesgo"] == "indicios_para_revision"
    assert result["referencias_locales"]["versiones"] == {"lectura": "2", "KServe": "3"}
    assert result["divergencias"] == []
    assert result["fuentes"]["github"] == "datos_incompletos"
    assert any("registro de origen" in item for item in result["faltantes"])
    assert any("MLflow" in item for item in result["faltantes"])
    assert any("runs" in item for item in result["faltantes"])


@pytest.mark.parametrize(
    ("ready", "state"),
    [("True", "listo"), ("False", "no_listo"), ("Unknown", "desconocido"), (None, "desconocido")],
)
def test_job_reports_readiness_without_assessing_the_machine(
    capsys: pytest.CaptureFixture[str], sources: Mock, ready: str | None, state: str
) -> None:
    observe.LATEST.write_text("invalid local summary")
    cluster = sources.cluster.return_value
    cluster["sources"]["argocd"] = "no_consultada"
    cluster["inference_service"] = {"ready": ready, "model_version": None}
    cluster["unavailable"] = ["inference_service"]
    assert observe.main(["--context", "in-cluster"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["estado_servicio"] == state
    assert result["estado_riesgo"] == "sin_lectura"
    assert result["fuentes"]["mlflow_local"] == "no_consultada"
    assert result["fuentes"]["argocd"] == "no_consultada"
    assert result["requiere_revision_humana"] is True
    assert "Argo CD" not in json.dumps(result)
    assert result["referencias_locales"]["versiones"] == {}
    if state != "listo":
        assert "Ready" in result["siguiente_paso"]


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        ("credenciales_ausentes", "faltan credenciales"),
        ("autenticacion_rechazada", "rechazó las credenciales"),
        ("acceso_denegado", "denegó el permiso"),
        ("recurso_no_encontrado", "no encontró el recurso"),
        ("tiempo_agotado", "tiempo de espera"),
        ("respuesta_invalida", "no es válida"),
    ],
)
def test_job_exits_with_a_readable_failure_report(
    capsys: pytest.CaptureFixture[str], sources: Mock, reason: str, message: str
) -> None:
    sources.cluster.return_value["sources"] = {"kserve": reason, "argocd": "no_consultada"}
    assert observe.main(["--context", "in-cluster"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["estado_servicio"] == "desconocido"
    assert result["estado_riesgo"] == "sin_lectura"
    assert result["fuentes"]["kserve"] == reason
    assert result["hechos"] == []
    assert message in result["siguiente_paso"]
    assert "fuga" not in result["borrador_cliente"]
    sources.explain.assert_not_called()


def test_cluster_access_failure_does_not_erase_a_recorded_signal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], sources: Mock
) -> None:
    sources.cluster.return_value["sources"] = {
        "kserve": "acceso_denegado",
        "argocd": "tiempo_agotado",
    }
    assert observe.main([*_reading(tmp_path), "--context", "kind-dev"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["estado_servicio"] == "desconocido"
    assert result["estado_riesgo"] == "indicios_para_revision"
    assert "KServe" not in result["referencias_locales"]["versiones"]
    assert "revision_argocd" not in result["referencias_locales"]
    assert any("Argo CD" in item and "tiempo de espera" in item for item in result["faltantes"])
    assert "no confirma" in result["borrador_cliente"]


def test_invalid_local_metrics_fail_before_explanation(sources: Mock) -> None:
    observe.LATEST.write_text(json.dumps({**LATEST, "positive_precision": float("nan")}))
    with pytest.raises(SystemExit):
        observe.main(["--ask", "¿Cuál es la precisión?"])
    sources.explain.assert_not_called()


@pytest.mark.parametrize(
    "invalid",
    [
        {"demo": None},
        {"signal": True},
        {"signal": 2},
        {"model": "churn"},
        {"observed_at": "2026-01-01"},
        {"observed_at": "9999-12-31T00:00:00+00:00"},
    ],
)
def test_invalid_reading_never_reaches_agent(tmp_path: Path, sources: Mock, invalid: dict) -> None:
    with pytest.raises(SystemExit):
        observe.main([*_reading(tmp_path, **invalid), "--ask", "¿Qué pasó?"])
    sources.explain.assert_not_called()


def test_partial_github_options_and_credentials_are_rejected_before_network(
    sources: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GH_TOKEN", "offline-test-only")
    for args in (["--issue", "3"], ["--ask", "¿Qué es offline-test-only?"]):
        with pytest.raises(SystemExit):
            observe.main(args)
    assert not sources.mock_calls


def test_provider_error_preserves_the_local_report_without_leaking_details(
    sources: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    sources.explain.side_effect = observe.agent.AgentError("private")
    assert observe.main(["--ask", "¿Hay una lectura?"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["estado_riesgo"] == "sin_lectura"
    assert "error" in result and "private" not in json.dumps(result)
