import argparse
import json
import os
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.factory import observe

ROOT = Path(__file__).resolve().parents[2]
PRODUCT = ROOT / "products/pump-leak"


def verify(training: dict, cycles: list[dict], commit: str, observer: dict | None = None) -> dict:
    version = training["version"]
    if (
        training["model"] != "pump-leak"
        or training["alias"] != "champion"
        or not re.fullmatch("[1-9][0-9]{0,18}", version)
        or not re.fullmatch("[a-f0-9]{40}", commit)
        or training["git_commit"] != commit
        or training["predictions"] != [0, 1]
        or any(type(signal) is not int for signal in training["predictions"])
    ):
        raise ValueError("Revisa el modelo, el SHA y los casos de referencia del entrenamiento.")
    if len(cycles) != 2:
        raise ValueError("Se requieren los dos ciclos de referencia.")
    for expected, cycle in enumerate(cycles):
        if (
            cycle["model"] != "pump-leak"
            or cycle["version"] != version
            or cycle["demo"] is not True
            or type(cycle["signal"]) is not int
            or cycle["signal"] != expected
        ):
            raise ValueError(
                f"El servicio no confirmó la versión o señal del ciclo {expected + 1}."
            )
    if observer is not None and (
        observer["fuentes"]["kserve"] != "consultada"
        or observer["estado_servicio"] != "listo"
        or observer["referencias_locales"]["versiones"].get("KServe") != version
        or observer["estado_riesgo"] != "sin_lectura"
        or observer["requiere_revision_humana"] is not True
    ):
        raise ValueError("El observador no confirmó el servicio o dedujo riesgo sin una lectura.")
    return {
        "entorno": "kind" if observer is not None else "local",
        "entrenamiento": training,
        "servicio_http": {"version": version, "respuestas_verificadas": len(cycles)},
        "ciclos_historicos": cycles,
        "observador_kubernetes": observer,
        "borrador_cliente": (
            "Probamos el sistema con dos ciclos históricos de una bomba hidráulica. "
            "Identificó indicios de fuga interna solo en el segundo, tal como se esperaba. "
            "Para evaluar su equipo necesitamos una lectura reciente y la revisión "
            "de mantenimiento."
        ),
        "requiere_revision_humana": True,
    }


def _local(work: Path) -> dict:
    import mlflow
    import uvicorn
    from src.pipelines import inspection, product, serving

    uri = f"sqlite:///{work / 'mlflow.db'}"
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    training = product.run_product(PRODUCT / "model.yaml", work)
    records = json.loads((PRODUCT / "requests.json").read_text())
    app, _ = serving.build_app("pump-leak")
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="none"))
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/invocations"
        task = pool.submit(server.run, sockets=[listener])
        try:
            cycles = [
                inspection.inspect_pump(url, "DEMO-01", row, None, demo=True) for row in records
            ]
        finally:
            server.should_exit = True
            task.result()
    return verify(training, cycles, os.environ["GIT_COMMIT"])


def _kind(folder: Path) -> dict:
    observer = json.loads((folder / "observer.json").read_text())
    if not isinstance(observer, dict):
        raise ValueError("Falta el informe del observador de Kubernetes.")
    return verify(
        json.loads((folder / "training.json").read_text()),
        json.loads((folder / "cycles.json").read_text()),
        os.environ["GITHUB_SHA"],
        observer,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Ensayar pump-leak con dos ciclos históricos")
    parser.add_argument("--kind-evidence", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        if args.kind_evidence:
            result = _kind(args.kind_evidence)
            output = args.kind_evidence / "report.json"
        else:
            result = _local(work)
            output = ROOT / "ml-platform/.cache/products/demo-factory.json"
        reports = [
            observe.report(
                cycle,
                None,
                None,
                latest_path=work / "pump-leak/latest.json",
                in_cluster=bool(args.kind_evidence),
            )
            for cycle in result["ciclos_historicos"]
        ]
    result["informes"] = reports
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    print(f"Ensayo {result['entorno']} de pump-leak@champion v{result['entrenamiento']['version']}")
    print("El predictor respondió por HTTP con la versión registrada en ambos ciclos.")
    for index, report in enumerate(reports, start=1):
        print(f"{index}. {report['hechos'][0]}")
    print("Borrador para revisión humana")
    print(result["borrador_cliente"])
    print(f"Evidencia en {output}")


if __name__ == "__main__":
    main()
