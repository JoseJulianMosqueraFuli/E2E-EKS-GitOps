import argparse
import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory


@dataclass(frozen=True)
class Image:
    name: str
    repository: str
    version: str
    revision: str
    registry: str

    @property
    def ref(self) -> str:
        return f"{self.registry}/{self.repository}"

    @property
    def commit_tag(self) -> str:
        return f"sha-{self.revision}"


@dataclass(frozen=True)
class Manifest:
    digest: str
    body: str


def mlflow_inputs() -> str:
    root = Path(__file__).resolve().parents[2] / "ml-platform"
    digest = hashlib.sha256()
    for name in ("Dockerfile.mlflow-server", "src/pipelines/mlflow_bootstrap.py"):
        digest.update(hashlib.sha256((root / name).read_bytes()).digest())
    return digest.hexdigest()


def lookup(image: Image, tag: str) -> Manifest | None:
    response = json.loads(
        subprocess.check_output(
            [
                "aws",
                "ecr",
                "batch-get-image",
                "--repository-name",
                image.repository,
                "--image-ids",
                f"imageTag={tag}",
                "--output",
                "json",
            ]
        )
    )
    matches, failures = response["images"], response["failures"]
    if not matches and len(failures) == 1:
        failure = failures[0]
        if failure["failureCode"] == "ImageNotFound" and failure["imageId"]["imageTag"] == tag:
            return None
    if failures or len(matches) != 1:
        raise ValueError(f"Could not resolve {image.repository}:{tag}: {failures}")
    item = matches[0]
    identity = item["imageId"]
    body = item["imageManifest"]
    digest = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
    if identity["imageTag"] != tag or identity["imageDigest"] != digest:
        raise ValueError(f"Invalid manifest for {image.repository}:{tag}")
    return Manifest(digest, body)


def inventory(image: Image) -> dict[str, Manifest]:
    found = {}
    for tag in (image.commit_tag, image.version):
        manifest = lookup(image, tag)
        if manifest is not None:
            found[tag] = manifest
    if len({value.digest for value in found.values()}) > 1:
        raise ValueError(f"Immutable tags disagree for {image.repository}:{image.version}")
    return found


def prepare(images: list[Image]) -> None:
    source = mlflow_inputs()
    plan = {"mlflow_inputs": source}
    for image in images:
        found = inventory(image)
        if not found:
            plan[image.name] = "build"
            continue
        digest = next(iter(found.values())).digest
        ref = f"{image.ref}@{digest}"
        subprocess.run(["docker", "pull", "--platform", "linux/amd64", ref], check=True)
        labels = json.loads(
            subprocess.check_output(
                ["docker", "image", "inspect", "--format", "{{json .Config.Labels}}", ref]
            )
        )
        key, expected = "org.opencontainers.image.revision", image.revision
        if image.name == "mlflow":
            key, expected = "io.mlops.mlflow-inputs", source
        if not isinstance(labels, dict) or labels.get(key) != expected:
            raise ValueError(
                f"Cannot reuse {ref}: missing or different {key}. Check the release version."
            )
        subprocess.run(["docker", "tag", ref, f"{image.ref}:{image.commit_tag}"], check=True)
        plan[image.name] = digest
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        for key, value in plan.items():
            print(f"{key}={value}", file=output)


def add_tag(image: Image, tag: str, manifest: Manifest) -> None:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "manifest.json"
        path.write_bytes(manifest.body.encode())
        subprocess.run(
            [
                "aws",
                "ecr",
                "put-image",
                "--repository-name",
                image.repository,
                "--image-manifest",
                f"file://{path}",
                "--image-digest",
                manifest.digest,
                "--image-tag",
                tag,
            ],
            stdout=subprocess.DEVNULL,
            check=True,
        )


def publish(images: list[Image]) -> None:
    plan = json.loads(os.environ["SCAN_PLAN"])
    current = {image: inventory(image) for image in images}
    for image, found in current.items():
        expected = next(iter(found.values())).digest if found else "build"
        if plan[image.name] != expected:
            raise ValueError(f"Tags changed during scanning for {image.repository}. Retry.")

    for image, found in current.items():
        if not found:
            subprocess.run(["docker", "push", f"{image.ref}:{image.commit_tag}"], check=True)
            uploaded = lookup(image, image.commit_tag)
            if uploaded is None:
                raise ValueError(f"Cannot verify uploaded image for {image.repository}")
            found[image.commit_tag] = uploaded
        manifest = next(iter(found.values()))
        for tag in (image.commit_tag, image.version):
            if tag not in found:
                add_tag(image, tag, manifest)
        verified = inventory(image)
        if len(verified) != 2 or verified[image.version].digest != manifest.digest:
            raise ValueError(f"Could not verify both tags for {image.repository}")
        print(f"{image.ref}:{image.version} {image.commit_tag} {manifest.digest}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "publish"])
    args = parser.parse_args()
    env = os.environ
    version = env["PLATFORM_VERSION"]
    server, server_version = env["MLFLOW_IMAGE"].split(":")
    if (
        env["GITHUB_EVENT_NAME"] != "workflow_dispatch"
        or env["DEPLOY_ENV"] != "dev"
        or not re.fullmatch(r"[0-9a-f]{40}", env["GITHUB_SHA"])
        or server != "mlflow-server"
        or not all(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v) for v in (version, server_version))
    ):
        parser.error("Expected the manual dev workflow and valid release inputs")
    images = [
        Image(name, f"mlops-dev-{repo}", tag, env["GITHUB_SHA"], env["REGISTRY"])
        for name, repo, tag in (
            ("trainer", "trainer", version),
            ("mlflow", server, server_version),
            ("monitoring", "monitoring", version),
        )
    ]
    if args.action == "prepare":
        prepare(images)
    else:
        publish(images)


if __name__ == "__main__":
    main()
