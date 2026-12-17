import re
import subprocess
from functools import lru_cache
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
APPS = ROOT / "gitops/applications/apps"
INFRA = ROOT / "gitops/infrastructure"
ENVIRONMENTS = ("dev", "staging", "production")


@lru_cache(maxsize=None)
def render(path):
    result = subprocess.run(
        ["kustomize", "build", str(path)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return [resource for resource in yaml.safe_load_all(result.stdout) if resource]


def matches(selector, labels):
    return selector.get("matchLabels", {}).items() <= labels.items()


def allows_ingress(policy, namespace, port):
    return any(
        any(p.get("protocol", "TCP") == "TCP" and p["port"] == port for p in rule["ports"])
        and any(
            matches(peer["namespaceSelector"], {"kubernetes.io/metadata.name": namespace})
            for peer in rule["from"]
            if "namespaceSelector" in peer
        )
        for rule in policy["ingress"]
    )


@pytest.mark.parametrize("env", ENVIRONMENTS)
def test_mlflow_policy_covers_actual_server_storage_and_backup_pods(env):
    resources = render(APPS / "mlflow/overlays" / env)
    policies = [r for r in resources if r["kind"] == "NetworkPolicy"]
    assert len(policies) == 1
    policy = policies[0]["spec"]
    assert set(policy["policyTypes"]) == {"Ingress", "Egress"}
    for resource in resources:
        if resource["kind"] in {"Deployment", "StatefulSet"}:
            template = resource["spec"]["template"]
        elif resource["kind"] == "CronJob":
            template = resource["spec"]["jobTemplate"]["spec"]["template"]
        else:
            continue
        assert matches(policy["podSelector"], template["metadata"]["labels"])
    for namespace in ("models", "argo-workflows"):
        assert allows_ingress(policy, namespace, 5000)
        assert allows_ingress(policy, namespace, 9000)
        assert not allows_ingress(policy, namespace, 5432)
    assert not allows_ingress(policy, "untrusted", 5000)

    egress = policy["egress"]
    ports = {(p.get("protocol", "TCP"), p["port"]) for rule in egress for p in rule["ports"]}
    assert ports == {("TCP", 5432), ("TCP", 9000), ("TCP", 443), ("TCP", 53), ("UDP", 53)}
    for app, port in (("mlflow-postgresql", 5432), ("mlflow-minio", 9000)):
        assert any(
            {"protocol": "TCP", "port": port} in rule["ports"]
            and {"podSelector": {"matchLabels": {"app": app}}} in rule["to"]
            for rule in egress
        )
    dns_peer = {
        "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
        "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
    }
    assert any(
        dns_peer in rule["to"] and {"protocol": "UDP", "port": 53} in rule["ports"]
        for rule in egress
    )
    assert any(
        {"ipBlock": {"cidr": "10.0.0.0/8"}} in rule["to"]
        and {"protocol": "TCP", "port": 443} in rule["ports"]
        for rule in egress
    )


@pytest.mark.parametrize("layer", ("networking", "security"))
def test_flux_does_not_own_application_namespaces_or_mlflow_policies(layer):
    application_namespaces = {"mlflow", "kubeflow", "kserve", "monitoring"}
    for resource in render(INFRA / layer):
        assert not (
            resource["kind"] == "Namespace"
            and resource["metadata"]["name"] in application_namespaces
        )
        assert not (
            resource["kind"] == "NetworkPolicy"
            and resource["metadata"].get("namespace") == "mlflow"
        )


@pytest.mark.parametrize("env", ENVIRONMENTS)
@pytest.mark.parametrize("app", ("mlflow", "monitoring"))
def test_applications_do_not_require_absent_prometheus_operator(app, env):
    assert all(
        resource["kind"] not in {"ServiceMonitor", "PodMonitor", "PrometheusRule"}
        for resource in render(APPS / app / "overlays" / env)
    )


def test_kind_uses_the_same_operator_free_mlflow_resources():
    assert all(
        resource["kind"] not in {"ServiceMonitor", "PrometheusRule"}
        for resource in render(ROOT / "scripts/e2e/kind/mlflow")
    )
    patches = yaml.safe_load((ROOT / "scripts/e2e/kind/mlflow/kustomization.yaml").read_text())
    assert all(
        patch["target"].get("group") != "monitoring.coreos.com" for patch in patches["patches"]
    )


def test_ebs_managed_addon_is_the_only_driver_owner_with_flux_gp3():
    addons = render(INFRA / "addons")
    assert not any(
        resource["kind"] == "HelmRelease"
        and resource["spec"]["chart"]["spec"]["chart"] == "aws-ebs-csi-driver"
        for resource in addons
    )
    assert not any(
        resource["kind"] == "ServiceAccount"
        and resource["metadata"]["name"] == "ebs-csi-controller-sa"
        for resource in render(INFRA / "security")
    )
    classes = [resource for resource in addons if resource["kind"] == "StorageClass"]
    assert len(classes) == 1
    storage = classes[0]
    assert storage["metadata"]["name"] == "gp3"
    assert (
        storage["metadata"]["annotations"]["storageclass.kubernetes.io/is-default-class"] == "true"
    )
    assert storage["provisioner"] == "ebs.csi.aws.com"
    assert storage["parameters"] == {"type": "gp3", "encrypted": "true"}
    assert storage["volumeBindingMode"] == "WaitForFirstConsumer"
    assert storage["allowVolumeExpansion"] is True
    eks = (ROOT / "infra/modules/eks/main.tf").read_text()
    assert len(re.findall(r'resource "aws_eks_addon" "ebs_csi_driver"', eks)) == 1
    assert "service_account_role_arn    = aws_iam_role.ebs_csi_driver.arn" in eks


def test_s3_uploads_use_default_kms_encryption_without_requiring_headers():
    module = (ROOT / "infra/modules/s3/main.tf").read_text()
    assert 'sse_algorithm     = "aws:kms"' in module
    assert "kms_master_key_id = var.kms_key_arn" in module
    assert '"s3:x-amz-server-side-encryption"' not in module
    assert 'Sid       = "DenyInsecureConnections"' in module
    assert '"aws:SecureTransport" = "false"' in module
