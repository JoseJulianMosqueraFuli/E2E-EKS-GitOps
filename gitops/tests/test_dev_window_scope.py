import re
import subprocess
from pathlib import Path

import yaml

from .application_helpers import DEV_APPLICATIONS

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
    assert spec["wait"] is True
    assert "healthChecks" not in spec


def test_dev_networking_layer_is_empty():
    spec = flux_layers("dev")["infrastructure-networking"]
    assert build(ROOT / spec["path"]) == []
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
    assert 'policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"' in module


def test_external_secrets_uses_the_supported_chart_and_v1_api():
    operator = yaml.safe_load_all(
        (
            ROOT / "gitops/applications/apps/external-secrets/base/external-secrets-operator.yaml"
        ).read_text()
    )
    release = next(doc for doc in operator if doc["kind"] == "HelmRelease")
    assert release["spec"]["chart"]["spec"]["version"] == "2.15.0"
    for path in [ROOT / "gitops", ROOT / "scripts", ROOT / "k8s"]:
        for manifest in path.rglob("*.yaml"):
            assert "external-secrets.io/v1beta1" not in manifest.read_text(), manifest


def test_dev_cluster_toggle_only_covers_cluster_modules():
    main = (ROOT / "infra/environments/dev/main.tf").read_text()
    toggle = r'\n  source\s+= "[^"]+"\n  count\s+= var\.cluster_enabled \? 1 : 0'
    toggled = set(re.findall(r'module "([a-z_]+)" \{' + toggle, main))
    assert toggled == {"vpc", "eks", "workload_identity", "glue"}
    for persistent in ["s3", "ecr", "ecr_publisher"]:
        block = re.search(rf'module "{persistent}" \{{(.*?)\n\}}', main, re.S).group(1)
        assert "cluster_enabled" not in block
    assert 'resource "aws_kms_key" "main"' in main


def test_kind_bootstrap_expects_the_dev_applications():
    script = (ROOT / "scripts/e2e/kind-bootstrap.sh").read_text()
    expected = re.search(r'EXPECTED_APPS="([^"]+)"', script).group(1).split()
    assert expected == sorted(f"{app}-dev" for app in DEV_APPLICATIONS)
