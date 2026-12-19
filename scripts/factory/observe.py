import argparse
import json
import os
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from scripts.factory import agent, collect

LATEST = Path(__file__).resolve().parents[2] / "ml-platform/.cache/products/pump-leak/latest.json"
SOURCE_ERRORS = {
    "credenciales_ausentes": "faltan credenciales válidas de la cuenta de servicio",
    "autenticacion_rechazada": "la API rechazó las credenciales",
    "acceso_denegado": "la API denegó el permiso de lectura",
    "recurso_no_encontrado": "la API no encontró el recurso solicitado",
    "tiempo_agotado": "se agotó el tiempo de espera",
    "error_tls": "falló la configuración o verificación de TLS",
    "error_conexion": "falló la conexión con la API",
    "error_http": "la API devolvió un error HTTP",
    "kubectl_ausente": "no se encontró kubectl",
    "error_kubectl": "falló la consulta mediante kubectl",
    "respuesta_invalida": "la respuesta de la API no es válida",
}
MESSAGES = {
    "sin_lectura": (
        "Solicitar una lectura con fecha, activo y versión del modelo.",
        "Falta una lectura de inspección para evaluar la señal de la bomba.",
    ),
    "simulacion": (
        "Contrastar el ejercicio con la etiqueta del ciclo histórico.",
        "Se revisó una simulación con datos históricos. No documenta un incidente actual.",
    ),
    "indicios_para_revision": (
        "Pedir a un especialista que contraste la lectura y su fecha con el historial del activo.",
        "El modelo detectó indicios compatibles con una fuga interna en la lectura analizada. "
        "La señal requiere revisión técnica y no confirma una avería.",
    ),
    "sin_indicios_en_lectura": (
        "Comprobar la fecha y la cobertura de la lectura con el responsable del activo.",
        "El modelo no detectó indicios de fuga interna en la lectura analizada. "
        "Una sola lectura no establece el estado actual de la bomba.",
    ),
}


def _load(path: Path) -> dict:
    with path.open("rb") as source:
        raw = source.read(65_537)
    if len(raw) > 65_536:
        raise ValueError("Archivo demasiado grande")
    data = json.loads(raw)
    if (
        not isinstance(data, dict)
        or data.get("model") != "pump-leak"
        or not re.fullmatch(r"[1-9][0-9]{0,18}", data.get("version", ""))
    ):
        raise ValueError("Modelo o versión inválidos")
    return data


def _inspection(reading: dict, facts: list[str], refs: dict) -> str:
    signal, demo = reading["signal"], reading["demo"]
    observed = datetime.fromisoformat(reading["observed_at"])
    if (
        type(signal) is not int
        or signal not in (0, 1)
        or type(demo) is not bool
        or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", reading["asset"])
        or observed.tzinfo is None
        or observed > datetime.now(UTC)
    ):
        raise ValueError("Lectura inválida")
    refs["activo"] = reading["asset"]
    refs["fecha_lectura"] = reading["observed_at"]
    source = "Simulación sobre un ciclo histórico" if demo else "Inspección registrada"
    result = "con indicios" if signal else "sin indicios"
    facts.append(f"{source} con pump-leak v{reading['version']}, {result} de fuga interna.")
    if demo:
        return "simulacion"
    return "indicios_para_revision" if signal else "sin_indicios_en_lectura"


def _training(latest: dict, facts: list[str], refs: dict, missing: list[str]) -> None:
    metrics = ("score", "baseline", "positive_recall", "positive_precision")
    if (
        latest["alias"] != "champion"
        or latest["metric"] != "f1_score"
        or any(type(latest[k]) not in (int, float) or not 0 <= latest[k] <= 1 for k in metrics)
        or not re.fullmatch("[a-f0-9]{32}", latest["run_id"])
        or not re.fullmatch("[a-f0-9]{64}", latest["dataset_sha256"])
    ):
        raise ValueError("Resumen de entrenamiento inválido")
    refs.update(run_id=latest["run_id"], dataset_sha256=latest["dataset_sha256"])
    if re.fullmatch("[a-f0-9]{40}", latest.get("git_commit", "")):
        refs["git_commit"] = latest["git_commit"]
    else:
        missing.append("Falta el SHA del código de entrenamiento.")
    facts.append(
        f"Último resumen de MLflow local para pump-leak@champion v{latest['version']}. "
        f"F1 ponderado {latest['score']:.4f}, referencia {latest['baseline']:.4f}, "
        f"sensibilidad {latest['positive_recall']:.4f} y precisión de la clase positiva "
        f"{latest['positive_precision']:.4f}. Las predicciones de ejemplo son de prueba."
    )


def report(
    reading: dict | None,
    github: dict | None,
    cluster: dict | None,
    *,
    latest_path: Path | None = None,
    in_cluster: bool = False,
) -> dict:
    facts: list[str] = []
    refs: dict = {}
    missing, differences, versions = [], [], {}
    risk = "sin_lectura"
    service_state = "desconocido"
    sources = dict.fromkeys(
        ("lectura", "mlflow_local", "github", "kserve", "argocd"), "no_consultada"
    )
    if reading:
        risk = _inspection(reading, facts, refs)
        versions["lectura"] = reading["version"]
        sources["lectura"] = "consultada"
    if risk in ("simulacion", "sin_lectura"):
        missing.append("Falta una lectura de inspección del activo fuera de una simulación.")
    else:
        missing.append("Falta confirmar la vigencia de la lectura y la evaluación técnica.")
    summary = LATEST if latest_path is None else latest_path
    if not in_cluster and summary.exists():
        latest = _load(summary)
        _training(latest, facts, refs, missing)
        versions["MLflow local"] = latest["version"]
        sources["mlflow_local"] = "consultada"
    elif not in_cluster:
        sources["mlflow_local"] = "archivo_ausente"
        missing.append("Falta el resumen local de MLflow para pump-leak.")

    if github:
        sources["github"] = "datos_incompletos" if github["unavailable"] else "consultada"
        issue, pr = github["issue"], github["pr"]
        refs.update(repo=github["repo"], issue=issue["number"], pr=pr["number"])
        refs.update(head_sha=pr["head_sha"], merge_commit_sha=pr["merge_commit_sha"])
        refs["ejecuciones"] = [
            {"id": run["id"], "estado": run["status"], "resultado": run["conclusion"]}
            for run in github["runs"]
        ]
        states = {"open": "abierto", "closed": "cerrado", None: "sin confirmar"}
        change = "integrado" if pr["merged"] else states[pr["state"]]
        facts.append(f"GitHub muestra el issue {states[issue['state']]} y el PR {change}.")
        outcomes = Counter(run["conclusion"] or run["status"] for run in github["runs"])
        if outcomes:
            counts = ", ".join(f"{state} ({n})" for state, n in sorted(outcomes.items()))
            facts.append(f"GitHub Actions registró {counts} para el SHA de cabecera del PR.")
        for item in github["unavailable"]:
            missing.append(f"Datos incompletos de GitHub para {item}.")
        missing.append("La selección manual del issue y del PR no prueba su vinculación.")
    else:
        missing.append("GitHub y sus ejecuciones no se consultaron.")

    if cluster:
        service, app = cluster["inference_service"], cluster["application"]
        sources.update(cluster["sources"])
        if sources["kserve"] == "consultada":
            service_state = {"True": "listo", "False": "no_listo"}.get(
                service["ready"], "desconocido"
            )
            if service["model_version"]:
                versions["KServe"] = service["model_version"]
            facts.append(
                f"KServe muestra Ready={service['ready'] or 'desconocido'} y versión anotada "
                f"{service['model_version'] or 'desconocida'}."
            )
            if "inference_service" in cluster["unavailable"]:
                missing.append("Falta la condición Ready o la versión anotada de KServe.")
        else:
            missing.append(
                f"No se pudo consultar KServe porque {SOURCE_ERRORS[sources['kserve']]}."
            )
        if sources["argocd"] == "consultada":
            refs["revision_argocd"] = app["revision"]
            facts.append(
                f"Argo CD informa {app['sync'] or 'sin sincronización conocida'} y "
                f"{app['health'] or 'salud desconocida'}."
            )
            if "application" in cluster["unavailable"]:
                missing.append("Datos incompletos de Kubernetes para la aplicación de Argo CD.")
        elif sources["argocd"] != "no_consultada":
            missing.append(
                f"No se pudo consultar Argo CD porque {SOURCE_ERRORS[sources['argocd']]}."
            )
        missing.append("Falta verificar la versión servida en una respuesta real del endpoint.")
    else:
        missing.append("KServe y Argo CD no se consultaron.")

    if len(versions) > 1:
        missing.append(
            "Falta confirmar el registro de origen de cada versión. Los números de versión "
            "por sí solos no identifican un mismo artefacto entre registros."
        )
    training, deployed = refs.get("git_commit"), refs.get("revision_argocd")
    head, merged = refs.get("head_sha"), refs.get("merge_commit_sha")
    if training and head and training not in (head, merged):
        differences.append("El SHA de entrenamiento no coincide con los SHA conocidos del PR.")
    if deployed and (merged or head) and deployed != (merged or head):
        origin = "integración" if merged else "cabecera"
        differences.append(f"La revisión de Argo CD difiere del SHA de {origin} del PR.")
    if training and deployed and training != deployed:
        differences.append("Difieren el SHA de entrenamiento y la revisión de Argo CD.")

    next_step, draft = MESSAGES[risk]
    if sources["kserve"] in SOURCE_ERRORS:
        next_step = (
            f"Revisar el acceso a KServe porque {SOURCE_ERRORS[sources['kserve']]}. " + next_step
        )
    elif cluster and service_state != "listo":
        next_step = "Revisar la condición Ready del servicio de predicción. " + next_step
    if differences:
        next_step += " Revisar también la trazabilidad de las versiones indicadas."
    return {
        "estado_riesgo": risk,
        "estado_servicio": service_state,
        "fuentes": sources,
        "hechos": facts,
        "faltantes": missing,
        "divergencias": differences,
        "referencias_locales": {**refs, "versiones": versions},
        "siguiente_paso": next_step,
        "borrador_cliente": draft,
        "requiere_revision_humana": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Observar pump-leak", allow_abbrev=False)
    parser.add_argument("--reading", type=Path, help="JSON local de una inspección")
    parser.add_argument("--repo", help="Consultar GitHub con OWNER/REPO, --issue y --pr")
    parser.add_argument("--issue", type=int)
    parser.add_argument("--pr", type=int)
    parser.add_argument("--context", help="Consultar KServe y Argo CD en este contexto")
    analysis = parser.add_mutually_exclusive_group()
    analysis.add_argument("--ask", help="Enviar la pregunta y un resumen mínimo a Anthropic")
    analysis.add_argument("--triage", action="store_true", help="Consultar el LLM local de triaje")
    parser.add_argument(
        "--reference", type=int, choices=(0, 1), help="Etiqueta del ciclo histórico"
    )
    args = parser.parse_args(argv)
    if args.reference is not None and not (args.triage and args.reading):
        parser.error("--reference requiere --triage y una lectura de simulación.")
    github_args = (args.repo, args.issue, args.pr)
    if github_args.count(None) not in (0, 3):
        parser.error("Indica --repo, --issue y --pr juntos.")
    if args.ask is not None:
        for name in ("GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_API_KEY"):
            if os.environ.get(name) and os.environ[name] in args.ask:
                parser.error("La pregunta contiene credenciales.")
    try:
        reading = _load(args.reading) if args.reading else None
        github = collect.github_evidence(*github_args) if args.repo is not None else None
        cluster = collect.cluster_evidence(args.context) if args.context is not None else None
        result = report(reading, github, cluster, in_cluster=args.context == "in-cluster")
    except (ValueError, TypeError, KeyError, OSError, RecursionError):
        parser.error("Revisa el formato de los archivos y los parámetros de consulta.")
    if args.triage:
        from scripts.factory import triage

        try:
            evidence = triage.Evidence.from_observer(result, reading, args.reference)
            result["triaje"] = triage.diagnose(evidence)
        except ValueError:
            parser.error("Solo se puede comparar una referencia con un ciclo simulado.")
        except triage.TriageError:
            result["error"] = "No se pudo validar el triaje. Se conserva el informe original."
    if args.ask is not None:
        question = args.ask
        if reading:
            question = re.sub(re.escape(reading["asset"]), "el activo", question, flags=re.I)
        fields = (
            "estado_riesgo",
            "estado_servicio",
            "fuentes",
            "hechos",
            "faltantes",
            "divergencias",
        )
        try:
            result["explicacion"] = agent.explain(question, {k: result[k] for k in fields})
        except agent.AgentError:
            result["error"] = "No se pudo generar la explicación. Se conserva el informe local."
    print(json.dumps(result, indent=2, ensure_ascii=False))
    query_failed = args.context == "in-cluster" and result["fuentes"]["kserve"] != "consultada"
    return int(query_failed or "error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
