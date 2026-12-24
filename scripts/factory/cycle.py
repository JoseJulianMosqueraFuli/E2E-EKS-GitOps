import difflib
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from scripts.factory import flow

ROOT = Path(__file__).resolve().parents[2]
MODEL = Path("products/pump-leak/model.yaml")
ISSUE = MODEL.with_name("factory-issue.md")
CHANGE = {
    "path": MODEL.as_posix(),
    "old": "hyperparameters:\n",
    "new": "hyperparameters:\n  class_weight: balanced\n",
}


def prepare(root: Path, work: Path) -> tuple[str, str]:
    body = (root / ISSUE).read_text(encoding="utf-8")
    spec = flow.parse_spec(body)
    if spec["files"] != [CHANGE["path"]] or spec["verification"] != "make test-products":
        raise ValueError("La orden de mantenimiento cambió de alcance.")
    for name in ("model.yaml", "requests.json", "cycles.csv"):
        path = MODEL.with_name(name)
        if (root / path).resolve() != root / path:
            raise ValueError("Se requiere una entrada local sin enlaces.")
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / path, work / path)
    original = (work / MODEL).read_text()
    configured = yaml.safe_load(original)["hyperparameters"]
    if "class_weight" in configured:
        raise ValueError("La base ya configura pesos de clase. Revisa la orden.")
    flow.materialize(work, spec, [CHANGE])
    changed = (work / MODEL).read_text()
    patch = difflib.unified_diff(
        original.splitlines(True), changed.splitlines(True), f"a/{MODEL}", f"b/{MODEL}"
    )
    return flow.fingerprint(body), "".join(patch)


def compare(base: dict, candidate: dict) -> dict:
    if (
        base["dataset_sha256"] != candidate["dataset_sha256"]
        or base["metric"] != candidate["metric"]
        or base["version"] == candidate["version"]
        or base["predictions"] != [0, 1]
        or candidate["predictions"] != [0, 1]
    ):
        raise ValueError("La comparación de versiones o las señales de referencia no coinciden.")
    keys = ("score", "positive_recall", "positive_precision")
    delta = {key: candidate[key] - base[key] for key in keys}
    return {
        "base": {k: base[k] for k in (*keys, "version")},
        "candidato": {k: candidate[k] for k in (*keys, "version")},
        "diferencia": delta,
        "sensibilidad": (
            "empate"
            if delta["positive_recall"] == 0
            else "mejora" if delta["positive_recall"] > 0 else "retroceso"
        ),
    }


def rehearse(root: Path, work: Path) -> dict:
    fingerprint, patch = prepare(root, work)
    registry = work / "registry"
    registry.mkdir()
    uri = f"sqlite:///{registry / 'mlflow.db'}"
    os.environ.update(MLFLOW_TRACKING_URI=uri, MLFLOW_REGISTRY_URI=uri)
    import mlflow
    from fastapi.testclient import TestClient
    from src.pipelines import product, serving

    spec = work / MODEL
    base = product.run_product(root / MODEL, registry)
    candidate = product.run_product(spec, registry)
    comparison = compare(base, candidate)
    config = yaml.safe_load(spec.read_text())
    config["evaluation"]["min_improvement"] = 0.01
    spec.write_text(yaml.safe_dump(config))
    try:
        product.run_product(spec, registry)
    except ValueError as error:
        if not str(error).startswith("Evaluation rejected:") or "champion" not in str(error):
            raise
    else:
        raise ValueError("Se esperaba un rechazo al exigir una mejora adicional.")
    client = mlflow.MlflowClient()
    champion = client.get_model_version_by_alias("pump-leak", "champion")
    app, version = serving.build_app("pump-leak")
    if champion.run_id != candidate["run_id"] or version != candidate["version"]:
        raise ValueError("El rechazo cambió el campeón.")
    inputs = json.loads(spec.with_name("requests.json").read_text())
    with TestClient(app) as http:
        response = http.post("/invocations", json={"dataframe_records": inputs})
        response.raise_for_status()
    if (
        response.json()["predictions"] != [0, 1]
        or response.headers["X-Model-Version"] != version
        or response.headers["X-Model-Name"] != "pump-leak"
    ):
        raise ValueError("El servicio no confirmó las señales y versión de referencia.")
    return {
        "orden": fingerprint,
        "git_base": os.environ["GIT_COMMIT"],
        "dataset_sha256": base["dataset_sha256"],
        "propuesta": "ejemplo local sin llamadas a IA",
        "parche": patch,
        "comparacion": comparison,
        "repeticion_rechazada": True,
        "champion_temporal": version,
        "predicciones_http": response.json()["predictions"],
        "requiere_revision_humana": True,
    }


def main() -> None:
    with TemporaryDirectory() as directory:
        result = rehearse(ROOT, Path(directory).resolve())
    output = ROOT / ".cache/factory/cycle.json"
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result["comparacion"], indent=2, ensure_ascii=False))
    print(f"Repetición rechazada. Campeón temporal v{result['champion_temporal']}.")
    print(f"Predicciones HTTP {result['predicciones_http']}. Evidencia en {output}")


if __name__ == "__main__":
    main()
