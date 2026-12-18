import hashlib
import os
import time
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen


def download(url: str, destination: Path, size: int, expected: str) -> None:
    if not url.startswith("https://huggingface.co/") or size <= 0:
        raise ValueError("Invalid model source")
    deadline = time.monotonic() + 360
    partial = destination.with_suffix(".part")
    try:
        for attempt in range(3):
            digest = hashlib.sha256()
            total = 0
            try:
                with urlopen(url, timeout=30) as response, partial.open("wb") as output:
                    if not response.url.startswith("https://"):
                        raise ValueError("Insecure model redirect")
                    while block := response.read(1024 * 1024):
                        total += len(block)
                        if total > size:
                            raise ValueError("Oversized model")
                        if time.monotonic() >= deadline:
                            raise TimeoutError("Model download deadline reached")
                        digest.update(block)
                        output.write(block)
                if total != size:
                    raise OSError("Incomplete model download")
                if f"sha256:{digest.hexdigest()}" != expected:
                    raise ValueError("Model checksum mismatch")
                partial.replace(destination)
                return
            except (HTTPException, OSError):
                if attempt == 2 or time.monotonic() >= deadline:
                    raise SystemExit("Unable to download the complete model") from None
                time.sleep(2 ** (attempt + 1))
    finally:
        partial.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        download(
            os.environ["MODEL_URL"],
            Path("/models/qwen.gguf"),
            int(os.environ["MODEL_BYTES"]),
            os.environ["MODEL_DIGEST"],
        )
    except (KeyError, ValueError):
        raise SystemExit("Invalid model configuration, size or SHA-256") from None
