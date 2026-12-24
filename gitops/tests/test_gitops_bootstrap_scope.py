import copy
import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from .application_helpers import (
    ENVIRONMENT_APPLICATIONS,
    generate_applications,
    validate_applications,
)

ROOT = Path(__file__).resolve().parents[2]
GITOPS = ROOT / "gitops"
LOCAL_SERVER = "https://kubernetes.default.svc"
DEV_LAYERS = (
    "infrastructure-controllers",
    "infrastructure-security",
    "infrastructure-addons",
    "infrastructure-networking",
)


def build(path: Path) -> list[dict]:
    output = subprocess.check_output(["kustomize", "build", str(path)], text=True)
    return [resource for resource in yaml.safe_load_all(output) if resource]


@pytest.fixture(scope="module")
def bootstraps() -> dict[str, dict[str, dict]]:
    return {
        environment: {
            resource["kind"]: resource
            for resource in build(GITOPS / "applications/bootstrap" / environment)
        }
        for environment in ENVIRONMENT_APPLICATIONS
    }


@pytest.mark.parametrize("environment", ENVIRONMENT_APPLICATIONS)
def test_bootstrap_generates_only_selected_environment_on_local_cluster(bootstraps, environment):
    resources = bootstraps[environment]
    assert set(resources) == {"AppProject", "ApplicationSet"}
    applications = generate_applications(application_set=resources["ApplicationSet"])
    assert {app["metadata"]["labels"]["environment"] for app in applications} == {environment}
    assert {app["metadata"]["labels"]["app.kubernetes.io/name"] for app in applications} == (
        ENVIRONMENT_APPLICATIONS[environment]
    )
    for application in applications:
        destination = application["spec"]["destination"]
        assert destination == {"server": LOCAL_SERVER, "namespace": destination["namespace"]}
        assert application["spec"]["source"]["plugin"]["name"] == "platform-kustomize"


@pytest.mark.parametrize("environment", ENVIRONMENT_APPLICATIONS)
def test_bootstrap_applications_render_within_their_project_permissions(bootstraps, environment):
    resources = bootstraps[environment]
    count, errors = validate_applications(
        application_set=resources["ApplicationSet"], app_project=resources["AppProject"]
    )
    assert count == len(ENVIRONMENT_APPLICATIONS[environment])
    assert not errors, "\n".join(errors)
    destinations = resources["AppProject"]["spec"]["destinations"]
    assert all(destination["server"] == LOCAL_SERVER for destination in destinations)
    assert all(
        "name" not in destination and destination["namespace"] != "*"
        for destination in destinations
    )


def test_dev_project_cannot_target_optional_namespaces(bootstraps):
    destinations = bootstraps["dev"]["AppProject"]["spec"]["destinations"]
    assert {destination["namespace"] for destination in destinations} == {
        "argo-workflows",
        "external-secrets",
        "kserve",
        "mlflow",
        "models",
    }


def test_server_destination_must_match_the_project(bootstraps):
    project = copy.deepcopy(bootstraps["dev"]["AppProject"])
    for destination in project["spec"]["destinations"]:
        destination["server"] = "https://unregistered.invalid"
    _, errors = validate_applications(
        application_set=bootstraps["dev"]["ApplicationSet"], app_project=project
    )
    assert errors
    assert all("unauthorized namespace" in error for error in errors)


def test_dev_flux_and_applications_use_main(bootstraps):
    resources = build(GITOPS / "infrastructure/clusters/dev")
    sources = [resource for resource in resources if resource["kind"] == "GitRepository"]
    assert sources
    assert all(source["spec"]["ref"]["branch"] == "main" for source in sources)
    applications = generate_applications(application_set=bootstraps["dev"]["ApplicationSet"])
    assert all(app["spec"]["source"]["targetRevision"] == "main" for app in applications)


def test_default_controller_bootstrap_omits_unconfigured_ingress():
    controller = GITOPS / "infrastructure/controllers/argocd"
    config = yaml.safe_load((controller / "kustomization.yaml").read_text())
    for resource in config["resources"]:
        path = controller / resource
        if path.is_file():
            documents = list(yaml.safe_load_all(path.read_text()))
            assert all(document["kind"] != "Ingress" for document in documents)
    assert (controller / "ingress.yaml").is_file()


def test_argocd_server_patch_replaces_upstream_configmap_references(tmp_path: Path) -> None:
    controller = GITOPS / "infrastructure/controllers/argocd"
    patch = controller / "argocd-server-patch.yaml"
    (tmp_path / patch.name).write_text(patch.read_text())
    (tmp_path / "kustomization.yaml").write_text(
        yaml.safe_dump({"resources": ["server.yaml"], "patches": [{"path": patch.name}]})
    )
    (tmp_path / "server.yaml").write_text("""apiVersion: apps/v1
kind: Deployment
metadata:
  name: argocd-server
spec:
  template:
    spec:
      containers:
        - name: argocd-server
          env:
            - name: ARGOCD_SERVER_INSECURE
              valueFrom:
                configMapKeyRef: {name: argocd-cmd-params-cm, key: server.insecure}
            - name: ARGOCD_SERVER_ROOTPATH
              valueFrom:
                configMapKeyRef: {name: argocd-cmd-params-cm, key: server.rootpath}
            - name: ARGOCD_SERVER_BASEHREF
              valueFrom:
                configMapKeyRef: {name: argocd-cmd-params-cm, key: server.basehref}
""")
    (deployment,) = build(tmp_path)
    server = deployment["spec"]["template"]["spec"]["containers"][0]
    env = {entry["name"]: entry for entry in server["env"]}
    assert all(not ("value" in entry and "valueFrom" in entry) for entry in env.values())
    assert env["ARGOCD_SERVER_INSECURE"]["value"] == "true"
    assert env["ARGOCD_SERVER_ROOTPATH"]["value"] == "/argocd"
    assert "valueFrom" in env["ARGOCD_SERVER_BASEHREF"]


@pytest.fixture
def fake_kubectl(tmp_path):
    executable = tmp_path / "kubectl"
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "with open(os.environ['KUBECTL_LOG'], 'a') as stream:\n"
        "    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if os.environ.get('FAIL_ROLLOUT') and 'rollout' in sys.argv:\n"
        "    sys.exit(1)\n"
        "if os.environ.get('FAIL_RESOURCE') in sys.argv:\n"
        "    sys.exit(1)\n"
    )
    executable.chmod(0o755)
    log = tmp_path / "kubectl.jsonl"
    config = tmp_path / "aws.env"
    config.write_text(f"AWS_ACCOUNT_ID={'1' * 12}\nAWS_REGION=us-east-1\n")
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "KUBECTL_LOG": str(log),
        "KUBE_CONTEXT": "test-eks-context",
        "AWS_CONFIG_FILE": str(config),
    }
    return environment, log


@pytest.mark.parametrize(
    "environment,overlay", [("dev", "dev"), ("staging", "staging"), ("prod", "production")]
)
def test_applications_action_applies_only_selected_bootstrap(fake_kubectl, environment, overlay):
    variables, log = fake_kubectl
    subprocess.run(
        ["bash", str(GITOPS / "scripts/install-gitops-controllers.sh"), "applications"],
        env={**variables, "ENVIRONMENT": environment},
        check=True,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert all(call[:2] == ["--context", "test-eks-context"] for call in calls)
    checks = [
        [
            "-n",
            "flux-system",
            "wait",
            "--for=condition=Ready",
            f"kustomization/{layer}",
            "--timeout=900s",
        ]
        for layer in DEV_LAYERS
    ]
    checks.append(["get", "storageclass", "gp3"])
    assert [call[2:] for call in calls if "wait" in call or "get" in call] == (
        checks if environment == "dev" else []
    )
    assert "apply" in calls[-1]
    assert [call for call in calls if "apply" in call] == [
        [
            "--context",
            "test-eks-context",
            "apply",
            "-k",
            str(GITOPS / "applications/bootstrap" / overlay),
        ]
    ]


def test_install_does_not_enable_applications_or_legacy_helm_projects(fake_kubectl):
    variables, log = fake_kubectl
    subprocess.run(
        ["bash", str(GITOPS / "scripts/install-gitops-controllers.sh"), "install"],
        env={**variables, "ENVIRONMENT": "dev"},
        check=True,
        capture_output=True,
        text=True,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    applied_paths = [call[call.index("-k") + 1] for call in calls if "-k" in call]
    assert applied_paths == [
        str(GITOPS / "infrastructure/controllers/flux-system"),
        str(GITOPS / "infrastructure/controllers/argocd"),
    ]


def test_applications_action_stops_before_apply_if_controllers_are_unhealthy(fake_kubectl):
    variables, log = fake_kubectl
    result = subprocess.run(
        ["bash", str(GITOPS / "scripts/install-gitops-controllers.sh"), "applications"],
        env={**variables, "ENVIRONMENT": "dev", "FAIL_ROLLOUT": "1"},
        check=False,
    )
    assert result.returncode != 0
    assert not any("apply" in json.loads(line) for line in log.read_text().splitlines())


@pytest.mark.parametrize("missing", [*(f"kustomization/{layer}" for layer in DEV_LAYERS), "gp3"])
def test_applications_action_blocks_dev_if_infrastructure_is_not_ready(
    fake_kubectl: tuple[dict[str, str], Path], missing: str
) -> None:
    variables, log = fake_kubectl
    result = subprocess.run(
        ["bash", str(GITOPS / "scripts/install-gitops-controllers.sh"), "applications"],
        env={**variables, "ENVIRONMENT": "dev", "FAIL_RESOURCE": missing},
        check=False,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert result.returncode != 0
    assert missing in calls[-1]
    assert not any("apply" in call for call in calls)
