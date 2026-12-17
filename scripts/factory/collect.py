import json
import os
import re
import ssl
import subprocess
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
from pathlib import Path

SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")

RUN_STATES = ("requested", "waiting", "pending", "queued", "in_progress", "completed")
CONCLUSIONS = (
    "success",
    "failure",
    "skipped",
    "cancelled",
    "neutral",
    "timed_out",
    "action_required",
    "stale",
    "startup_failure",
)


def _get(data: object, *keys: str) -> object:
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _sha(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) else None


def _number(value: object) -> bool:
    return type(value) is int and 0 < value < 2**63


def _github(path: str) -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "factory-evidence"}
    if token := os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    try:
        with closing(HTTPSConnection("api.github.com", timeout=10)) as connection:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            if response.status != 200:
                return {}
            data = json.loads(response.read(8_000_000))
    except (OSError, HTTPException, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _runs(base: str, head: str | None, unavailable: list[str]) -> list[dict]:
    page = _github(f"{base}/actions/runs?head_sha={head}&per_page=100") if head else {}
    raw = page.get("workflow_runs")
    if not isinstance(raw, list) or not raw:
        unavailable.append("runs")
        return []
    runs = []
    for run in raw[:100]:
        if not isinstance(run, dict) or run.get("head_sha") != head:
            continue
        status, conclusion = run.get("status"), run.get("conclusion")
        if not _number(run.get("id")) or not _number(run.get("workflow_id")):
            continue
        if status not in RUN_STATES or (status == "completed" and conclusion not in CONCLUSIONS):
            continue
        runs.append(
            {
                "id": run["id"],
                "workflow_id": run["workflow_id"],
                "head_sha": head,
                "status": status,
                "conclusion": conclusion if status == "completed" else None,
            }
        )
    if len(runs) != len(raw) or page.get("total_count", len(raw)) != len(raw):
        unavailable.append("runs")
    return runs


def github_evidence(repo: str, issue: int, pr: int) -> dict:
    if not isinstance(repo, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/(?!\.{1,2}$)[a-zA-Z0-9._-]{1,100}", repo
    ):
        raise ValueError("Expected a GitHub owner/repository")
    if not _number(issue) or not _number(pr):
        raise ValueError("Expected positive issue and PR numbers")
    base = f"/repos/{repo}"
    unavailable = []
    ticket = _github(f"{base}/issues/{issue}")
    if ticket.get("number") != issue or "pull_request" in ticket:
        ticket = {}
    change = _github(f"{base}/pulls/{pr}")
    if change.get("number") != pr:
        change = {}
    issue_state = ticket.get("state")
    pr_state = change.get("state")
    head = _sha(_get(change, "head", "sha"))
    merged = change.get("merged") if isinstance(change.get("merged"), bool) else None
    merge_sha = _sha(change.get("merge_commit_sha")) if merged else None
    if issue_state not in ("open", "closed"):
        unavailable.append("issue")
        issue_state = None
    if pr_state not in ("open", "closed"):
        pr_state = None
    if pr_state is None or not head or merged is None or (merged and not merge_sha):
        unavailable.append("pr")
    return {
        "repo": repo,
        "issue": {"number": issue, "state": issue_state},
        "pr": {
            "number": pr,
            "state": pr_state,
            "head_sha": head,
            "merged": merged,
            "merge_commit_sha": merge_sha,
        },
        "runs": _runs(base, head, unavailable),
        "unavailable": unavailable,
    }


def _resource(context: str, resource: str, name: str, namespace: str) -> tuple[dict, str]:
    try:
        result = subprocess.run(
            ["kubectl", "--context", context, "get", resource, name, "-n", namespace, "-o", "json"],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
        )
    except FileNotFoundError:
        return {}, "kubectl_ausente"
    except subprocess.TimeoutExpired:
        return {}, "tiempo_agotado"
    except subprocess.CalledProcessError as exc:
        message = (
            exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else exc.stderr
        )
        for reason, code in (
            ("Forbidden", "acceso_denegado"),
            ("Unauthorized", "autenticacion_rechazada"),
            ("NotFound", "recurso_no_encontrado"),
        ):
            if message and message.startswith(f"Error from server ({reason})"):
                return {}, code
        return {}, "error_kubectl"
    except (OSError, subprocess.SubprocessError):
        return {}, "error_kubectl"
    return _resource_json(result.stdout)


def _resource_json(raw: bytes) -> tuple[dict, str]:
    if len(raw) > 2_000_000:
        return {}, "respuesta_invalida"
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {}, "respuesta_invalida"
    if not isinstance(data, dict) or not isinstance(data.get("spec"), dict):
        return {}, "respuesta_invalida"
    return data, "consultada"


def _in_cluster_service() -> tuple[dict, str]:
    path = "/apis/serving.kserve.io/v1beta1/namespaces/models/inferenceservices/pump-leak"
    try:
        token = (SERVICE_ACCOUNT / "token").read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return {}, "credenciales_ausentes"
    if not token or not token.isprintable() or " " in token:
        return {}, "credenciales_ausentes"
    try:
        tls = ssl.create_default_context(cafile=str(SERVICE_ACCOUNT / "ca.crt"))
    except (OSError, ValueError):
        return {}, "error_tls"
    try:
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        with closing(HTTPSConnection("kubernetes.default.svc", timeout=10, context=tls)) as conn:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                return {}, {
                    401: "autenticacion_rechazada",
                    403: "acceso_denegado",
                    404: "recurso_no_encontrado",
                }.get(response.status, "error_http")
            return _resource_json(response.read(2_000_001))
    except TimeoutError:
        return {}, "tiempo_agotado"
    except ssl.SSLError:
        return {}, "error_tls"
    except (OSError, HTTPException, ValueError):
        return {}, "error_conexion"


def cluster_evidence(context: str) -> dict:
    if not isinstance(context, str) or not re.fullmatch(r"[\w][\w.:/@+-]{0,511}", context):
        raise ValueError("An explicit Kubernetes context is required")
    if context == "in-cluster":
        service, service_source = _in_cluster_service()
        app: dict = {}
        app_source = "no_consultada"
    else:
        service, service_source = _resource(
            context, "inferenceservices.serving.kserve.io", "pump-leak", "models"
        )
        app, app_source = _resource(
            context, "applications.argoproj.io", "model-serving-dev", "argocd"
        )
    if service and not isinstance(_get(service, "spec", "predictor"), dict):
        service, service_source = {}, "respuesta_invalida"
    conditions = _get(service, "status", "conditions")
    ready = None
    if isinstance(conditions, list):
        for condition in conditions:
            if _get(condition, "type") == "Ready":
                ready = _get(condition, "status")
                break
    version = _get(service, "spec", "predictor", "annotations", "mlops-platform/model-version")
    sync = _get(app, "status", "sync", "status")
    health = _get(app, "status", "health", "status")
    states = ("Healthy", "Progressing", "Degraded", "Suspended", "Missing", "Unknown")
    inference_service = {
        "ready": ready if ready in ("True", "False", "Unknown") else None,
        "model_version": (
            version
            if isinstance(version, str) and re.fullmatch(r"[1-9][0-9]{0,18}", version)
            else None
        ),
    }
    application = {
        "sync": sync if sync in ("Synced", "OutOfSync", "Unknown") else None,
        "health": health if health in states else None,
        "revision": _sha(_get(app, "status", "sync", "revision")),
    }
    unavailable = []
    if None in inference_service.values():
        unavailable.append("inference_service")
    if app_source != "no_consultada" and None in application.values():
        unavailable.append("application")
    return {
        "inference_service": inference_service,
        "application": application,
        "sources": {"kserve": service_source, "argocd": app_source},
        "unavailable": unavailable,
    }
