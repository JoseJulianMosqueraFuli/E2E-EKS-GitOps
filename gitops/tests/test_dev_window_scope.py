import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
INFRASTRUCTURE = ROOT / "gitops/infrastructure"


def build(path):
    output = subprocess.check_output(
        ["kustomize", "build", str(path)], text=True, stderr=subprocess.DEVNULL
    )
    return [doc for doc in yaml.safe_load_all(output) if doc]


def flux_layers(environment):
    return {
        doc["metadata"]["name"]: doc["spec"]
        for doc in build(INFRASTRUCTURE / "clusters" / environment / "infrastructure")
        if doc["kind"] == "Kustomization"
    }


def test_dev_addons_layer_only_installs_cert_manager_and_storage():
    spec = flux_layers("dev")["infrastructure-addons"]
    layer = build(ROOT / spec["path"])
    assert {(doc["kind"], doc["metadata"]["name"]) for doc in layer} == {
        ("HelmRelease", "cert-manager"),
        ("StorageClass", "gp3"),
    }
    assert {(check["kind"], check["name"]) for check in spec["healthChecks"]} == {
        ("HelmRelease", "cert-manager"),
        ("Deployment", "ebs-csi-controller"),
    }


def test_dev_networking_layer_excludes_istio_and_ingress():
    spec = flux_layers("dev")["infrastructure-networking"]
    kinds = {doc["kind"] for doc in build(ROOT / spec["path"])}
    assert kinds == {"NetworkPolicy"}
    assert "healthChecks" not in spec


def test_staging_and_production_keep_the_full_layers():
    for environment in ["staging", "production"]:
        layers = flux_layers(environment)
        assert layers["infrastructure-addons"]["path"] == "./gitops/infrastructure/addons"
        assert layers["infrastructure-networking"]["path"] == "./gitops/infrastructure/networking"


def test_gp3_storage_class_is_declared_for_every_environment():
    classes = [doc for doc in build(INFRASTRUCTURE / "addons") if doc["kind"] == "StorageClass"]
    assert len(classes) == 1
    storage_class = classes[0]
    assert storage_class["metadata"]["name"] == "gp3"
    assert storage_class["provisioner"] == "ebs.csi.aws.com"
    assert storage_class["parameters"] == {"type": "gp3", "encrypted": "true"}
    assert storage_class["reclaimPolicy"] == "Delete"
    assert storage_class["volumeBindingMode"] == "WaitForFirstConsumer"


def test_dev_external_secrets_only_installs_the_operator():
    resources = build(ROOT / "gitops/applications/apps/external-secrets/overlays/dev")
    assert {doc["kind"] for doc in resources} == {"Namespace", "HelmRepository", "HelmRelease"}
    namespaces = {doc["metadata"].get("namespace") for doc in resources} - {None}
    assert namespaces == {"external-secrets"}


def test_ebs_csi_role_uses_the_documented_managed_policy():
    module = (ROOT / "infra/modules/eks/main.tf").read_text()
    assert (
        'policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"' in module
    )
