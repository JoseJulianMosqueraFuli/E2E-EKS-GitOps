import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from application_config import generate_applications, load_application
from validate_applications import validate_applications

ALL_APPLICATIONS = frozenset(
    {
        "mlflow",
        "kubeflow",
        "kserve",
        "model-serving",
        "monitoring",
        "argo-workflows",
        "feast",
        "external-secrets",
        "gatekeeper",
        "istio",
        "chaos",
    }
)
DEV_APPLICATIONS = frozenset(
    {"mlflow", "kserve", "model-serving", "argo-workflows", "external-secrets"}
)
ENVIRONMENT_APPLICATIONS = {
    "dev": DEV_APPLICATIONS,
    "staging": ALL_APPLICATIONS,
    "production": ALL_APPLICATIONS,
}


def generated_combinations(applications, environments):
    return [
        (app, env)
        for env in environments
        for app in applications
        if app in ENVIRONMENT_APPLICATIONS[env]
    ]
