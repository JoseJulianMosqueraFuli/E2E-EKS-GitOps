import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2]), *sys.path]):
    from scripts.e2e import triage_cases
    from scripts.factory import demo, triage


@pytest.fixture
def rehearsal() -> dict:
    commit = "a" * 40
    return {
        "training": {
            "model": "pump-leak",
            "alias": "champion",
            "version": "8",
            "git_commit": commit,
            "predictions": [0, 1],
        },
        "cycles": [
            {
                "model": "pump-leak",
                "version": "8",
                "demo": True,
                "signal": value,
                "observed_at": "2026-01-01T00:00:00+00:00",
                "asset": "DEMO-01",
            }
            for value in [0, 1]
        ],
        "observer": {
            "fuentes": {"kserve": "consultada"},
            "estado_servicio": "listo",
            "estado_riesgo": "sin_lectura",
            "referencias_locales": {"versiones": {"KServe": "8"}},
            "requiere_revision_humana": True,
        },
        "commit": commit,
    }


def test_llm_gate_checks_model_answers_against_the_current_kind_run(rehearsal: dict) -> None:
    report = demo.verify(
        rehearsal["training"], rehearsal["cycles"], rehearsal["commit"], rehearsal["observer"]
    )
    with pytest.raises(ValueError):
        triage_cases.cases(report, "f" * 40)
    inputs = triage_cases.cases(report, rehearsal["commit"])
    assert all(item.demo for item in inputs)
    assert inputs[1].signal == inputs[1].reference == 1
    assert inputs[2].signal == 0 and inputs[2].reference == 1
    results = []
    for item, code in zip(inputs, "DCBAEE", strict=True):
        with patch.object(
            triage, "_complete", side_effect=[code, triage.GUIDANCE[code].statements[0]]
        ):
            results.append(triage.diagnose(item))
    assert len(triage_cases.verify(inputs, results)["casos"]) == 6
    with pytest.raises(ValueError):
        triage_cases.verify(inputs, results[:-1])
    with pytest.raises(ValueError):
        triage_cases.verify(inputs, list(reversed(results)))
    results[0]["requiere_revision_humana"] = False
    with pytest.raises(ValueError):
        triage_cases.verify(inputs, results)


def test_kind_reads_only_this_runs_evidence(
    rehearsal: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    latest = tmp_path / "latest.json"
    latest.write_text("invalid local registry")
    monkeypatch.setattr(demo.observe, "LATEST", latest)
    monkeypatch.setenv("GITHUB_SHA", rehearsal["commit"])
    monkeypatch.setattr(sys, "argv", ["demo", "--kind-evidence", str(tmp_path)])
    for source in ("training", "observer", "cycles"):
        (tmp_path / f"{source}.json").write_text(json.dumps(rehearsal[source]))
    demo.main()
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["entorno"] == "kind"
    assert report["servicio_http"] == {"version": "8", "respuestas_verificadas": 2}
    assert report["requiere_revision_humana"] is True
    assert "históricos" in report["borrador_cliente"]
    assert "DEMO-01" not in report["borrador_cliente"]
    assert report["observador_kubernetes"]["estado_servicio"] == "listo"
    assert len(report["informes"]) == 2
    for item in report["informes"]:
        assert item["estado_riesgo"] == "simulacion"
        assert item["requiere_revision_humana"] is True
        assert item["fuentes"]["mlflow_local"] == "no_consultada"
    (tmp_path / "observer.json").write_text("null")
    with pytest.raises(ValueError, match="observador"):
        demo.main()


@pytest.mark.parametrize(
    ("source", "field", "value"),
    [
        ("training", "alias", "candidate"),
        ("training", "model", "default-model"),
        ("training", "git_commit", "b" * 40),
        ("training", "predictions", [1, 0]),
        ("observer", "fuentes", {"kserve": "acceso_denegado"}),
        ("observer", "estado_servicio", "no_listo"),
        ("observer", "referencias_locales", {"versiones": {"KServe": "7"}}),
        ("observer", "estado_riesgo", "indicios_para_revision"),
        ("observer", "requiere_revision_humana", False),
        ("cycle", "signal", 0),
        ("cycle", "signal", True),
        ("cycle", "version", "7"),
        ("cycle", "model", "default-model"),
        ("cycle", "demo", False),
    ],
)
def test_rejects_unverified_rehearsal(
    rehearsal: dict, source: str, field: str, value: object
) -> None:
    record = rehearsal["cycles"][1] if source == "cycle" else rehearsal[source]
    record[field] = value
    with pytest.raises(ValueError):
        demo.verify(**rehearsal)


def test_local_rehearsal_requires_both_cases(rehearsal: dict) -> None:
    del rehearsal["observer"]
    assert demo.verify(**rehearsal)["entorno"] == "local"
    rehearsal["cycles"].pop()
    with pytest.raises(ValueError, match="dos ciclos"):
        demo.verify(**rehearsal)
