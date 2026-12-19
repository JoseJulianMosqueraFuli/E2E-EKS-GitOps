import argparse
import json
import os
from dataclasses import asdict, replace
from pathlib import Path

from scripts.factory import demo, triage

EXPECTED = (
    ("ciclo_historico_2181", "sin_alerta"),
    ("ciclo_historico_2094", "maquina"),
    ("falso_negativo_simulado", "modelo"),
    ("servicio_no_listo_simulado", "plataforma"),
    ("observador_sin_lectura", "insuficiente"),
    ("version_distinta_simulada", "insuficiente"),
)


def cases(report: dict, commit: str) -> list[triage.Evidence]:
    observer = report["observador_kubernetes"]
    readings = report["ciclos_historicos"]
    if report["entorno"] != "kind" or not isinstance(observer, dict):
        raise ValueError("Se requiere el informe del observador de kind")
    demo.verify(report["entrenamiento"], readings, commit, observer)
    normal, leak = [
        triage.Evidence.from_observer(observer, reading, reference)
        for reference, reading in enumerate(readings)
    ]
    missing = replace(triage.Evidence.from_observer(observer, None), demo=True)
    return [
        normal,
        leak,
        replace(leak, signal=0),
        replace(missing, service="no_listo"),
        missing,
        replace(leak, same_version=False),
    ]


def verify(inputs: list[triage.Evidence], results: list[dict]) -> dict:
    verified = []
    for (name, expected), evidence, answer in zip(EXPECTED, inputs, results, strict=True):
        guidance = next(item for item in triage.GUIDANCE.values() if item.origin == expected)
        if (
            answer["origen_a_revisar"] != expected
            or answer["requiere_revision_humana"] is not True
            or answer["siguiente_paso"] != guidance.next_step
            or answer["borrador_cliente"]
            not in [triage.DEMO_PREFIX + text for text in guidance.statements]
        ):
            raise ValueError(f"El triaje no superó el caso {name}")
        verified.append({"caso": name, "evidencia": asdict(evidence), **answer})
    return {
        "entorno": "kind",
        "simulacion": True,
        "requiere_revision_humana": True,
        "casos": verified,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "verify"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    folder = args.directory
    inputs = cases(json.loads((folder / "report.json").read_text()), os.environ["GITHUB_SHA"])
    if args.action == "prepare":
        (folder / "cases.json").write_text(json.dumps([asdict(item) for item in inputs]))
        return
    report = verify(inputs, json.loads((folder / "answers.json").read_text()))
    (folder / "triage.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    for case in report["casos"]:
        print(case["caso"], case["origen_a_revisar"])


if __name__ == "__main__":
    main()
