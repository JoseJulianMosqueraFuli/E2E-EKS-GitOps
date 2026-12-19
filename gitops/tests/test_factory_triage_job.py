import hashlib
import io
import re
import runpy
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

TRIAGE = Path(__file__).resolve().parents[2] / "scripts/e2e/kind/pump-triage"
URL = "https://huggingface.co/example/model.gguf"
WEIGHTS = b"weights"
DIGEST = "sha256:" + hashlib.sha256(WEIGHTS).hexdigest()


class Response(io.BytesIO):
    url = URL


def test_download_retries_truncated_response_before_publishing(tmp_path: Path) -> None:
    target = tmp_path / "model.gguf"
    responses = [Response(WEIGHTS[:2]), Response(WEIGHTS)]
    with patch("urllib.request.urlopen", side_effect=responses), patch("time.sleep"):
        runpy.run_path(str(TRIAGE / "download.py"))["download"](URL, target, len(WEIGHTS), DIGEST)
    assert target.read_bytes() == WEIGHTS
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize(
    ("data", "error", "attempts"),
    [(b"corrupt", ValueError, 1), (WEIGHTS + b"x", ValueError, 1), (b"short", SystemExit, 3)],
)
def test_download_rejects_unverified_weights(
    tmp_path: Path, data: bytes, error: type[BaseException], attempts: int
) -> None:
    responses = [Response(data) for _ in range(attempts)]
    with patch("urllib.request.urlopen", side_effect=responses) as request, patch("time.sleep"):
        download = runpy.run_path(str(TRIAGE / "download.py"))["download"]
        with pytest.raises(error):
            download(URL, tmp_path / "model.gguf", len(WEIGHTS), DIGEST)
    assert request.call_count == attempts
    assert not list(tmp_path.iterdir())


def test_triage_job_isolates_the_model_and_runs_without_api_credentials() -> None:
    job = yaml.safe_load((TRIAGE / "job.yaml").read_text())
    assert job["kind"] == "Job" and job["metadata"]["namespace"] == "models"
    pod = job["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False and "serviceAccountName" not in pod
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    download, llama = pod["initContainers"]
    (triage,) = pod["containers"]
    assert [download["name"], llama["name"], triage["name"]] == ["download", "llama", "triage"]
    for container in (download, llama, triage):
        security = container["securityContext"]
        assert security["allowPrivilegeEscalation"] is False
        assert security["readOnlyRootFilesystem"] is True
        assert security["capabilities"]["drop"] == ["ALL"]
    for worker in (download, triage):
        assert worker["imagePullPolicy"] == "Never"
        assert re.fullmatch(r"mlops-platform:\d+\.\d+\.\d+", worker["image"])
    inputs = {item["name"]: item["value"] for item in download["env"]}
    assert re.search(r"/resolve/[a-f0-9]{40}/", inputs["MODEL_URL"])
    assert re.fullmatch(r"sha256:[a-f0-9]{64}", inputs["MODEL_DIGEST"])
    model_bytes = int(inputs["MODEL_BYTES"])
    reserved = int(download["resources"]["requests"]["memory"].removesuffix("Mi")) * 2**20
    limit = int(download["resources"]["limits"]["memory"].removesuffix("Mi")) * 2**20
    assert model_bytes <= reserved <= limit
    assert limit >= model_bytes + 256 * 2**20
    assert llama["restartPolicy"] == "Always"
    assert llama["imagePullPolicy"] == "Never"
    runtime = (TRIAGE / "Dockerfile").read_text()
    assert re.search(r"FROM debian:\S+@sha256:[a-f0-9]{64} AS base", runtime)
    assert re.search(r"ADD --checksum=sha256:[a-f0-9]{64} https://github.com/", runtime)
    build = llama["image"].split(":")[1]
    assert f"releases/download/{build}/llama-{build}-bin-ubuntu-x64.tar.gz" in runtime
    args = llama["args"]
    assert "--offline" in args and args[args.index("--host") + 1] == "127.0.0.1"
    assert {m["name"] for m in download["volumeMounts"]} == {"download-code", "weights"}
    mounts = {m["name"]: m for m in llama["volumeMounts"]}
    assert set(mounts) == {"weights", "runtime"} and mounts["weights"]["readOnly"] is True
    assert {m["name"] for m in triage["volumeMounts"]} == {"triage-code", "cases"}
    assert all(m["readOnly"] for m in triage["volumeMounts"])
    volumes = {v["name"]: v for v in pod["volumes"]}
    volume = volumes["weights"]["emptyDir"]
    assert int(volume["sizeLimit"].removesuffix("Mi")) * 2**20 >= model_bytes
    for name, key in (
        ("download-code", "download.py"),
        ("triage-code", "triage.py"),
        ("cases", "cases.json"),
    ):
        assert volumes[name]["configMap"]["items"] == [{"key": key, "path": key}]
