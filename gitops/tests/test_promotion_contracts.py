from pathlib import Path
from urllib.parse import urlparse

import pytest

from .test_model_serving import by_name, render, templates_of

ROOT = Path(__file__).resolve().parents[2]
APPS = ROOT / "gitops/applications/apps"
ENVIRONMENTS = {"dev": "dev", "staging": "staging", "production": "prod"}
PROMOTERS = {
    "ml-pipeline-template",
    "model-training-template",
    "model-deployment-template",
    "model-retraining-template",
}


@pytest.fixture(params=ENVIRONMENTS)
def environment(request):
    name = request.param
    resources = render(APPS / "argo-workflows/overlays" / name)
    workflows = {
        resource["metadata"]["name"]: resource
        for resource in resources
        if resource["kind"] == "WorkflowTemplate"
    }
    return name, workflows


def test_promoters_share_one_workflow_lock_per_model(environment):
    _, workflows = environment
    locks = set()
    for name in PROMOTERS:
        spec = workflows[name]["spec"]
        assert any(p["name"] == "model-name" for p in spec["arguments"]["parameters"])
        mutexes = spec["synchronization"]["mutexes"]
        assert len(mutexes) == 1
        locks.add(mutexes[0]["name"])
        assert not any("synchronization" in template for template in spec["templates"])
    assert locks == {"model-{{workflow.parameters.model-name}}"}


def test_default_tracking_urls_resolve_to_the_environment_service(environment):
    name, workflows = environment
    resources = render(APPS / "mlflow/overlays" / name)
    prefix = ENVIRONMENTS[name]
    service = by_name(resources, "Service", f"{prefix}-mlflow-server")
    expected_host = f"{service['metadata']['name']}.{service['metadata']['namespace']}"
    urls = [by_name(resources, "ConfigMap", f"{prefix}-mlflow-config")["data"]["tracking_uri"]]
    for workflow_name in PROMOTERS:
        urls.extend(
            parameter["value"]
            for parameter in workflows[workflow_name]["spec"]["arguments"]["parameters"]
            if parameter["name"] == "mlflow-tracking-uri"
        )
    deploy = templates_of(workflows["model-deployment-template"])["model-deployment"]
    urls.extend(
        parameter["default"]
        for parameter in deploy["inputs"]["parameters"]
        if parameter["name"] == "mlflow-tracking-uri"
    )
    assert len(urls) == 6
    assert all(urlparse(url).hostname == expected_host for url in urls)
    assert all(urlparse(url).port == service["spec"]["ports"][0]["port"] for url in urls)


def test_stale_deployments_cannot_start_a_rollout_or_restore_a_newer_alias(environment):
    _, workflows = environment
    templates = templates_of(workflows["model-deployment-template"])
    tasks = {task["name"]: task for task in templates["model-deployment"]["dag"]["tasks"]}
    assert tasks["roll-out"]["depends"] == "check-champion"
    assert tasks["check-champion"]["template"] == "check-alias-step"
    checker = templates["check-alias-step"]["container"]
    assert checker["args"] == [
        "step",
        "check-alias",
        "--model-name",
        "{{inputs.parameters.model-name}}",
        "--version",
        "{{inputs.parameters.model-version}}",
    ]
    restore = templates["set-alias-step"]["container"]
    assert restore["args"][-2:] == ["--expected-version", "{{inputs.parameters.expected-version}}"]
    arguments = {p["name"]: p["value"] for p in tasks["restore-champion"]["arguments"]["parameters"]}
    assert arguments["expected-version"] == "{{inputs.parameters.model-version}}"
    assert "check-champion" not in tasks["restore-champion"]["depends"]
    assert checker["image"] == restore["image"]
    assert "AWS_ACCOUNT_ID" not in checker["image"]
