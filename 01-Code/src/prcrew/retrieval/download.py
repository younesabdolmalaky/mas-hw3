"""Explicit setup only. Querying the index never downloads a model."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import tempfile
import urllib.request


MODEL = "jinaai/jina-embeddings-v2-base-code"
REVISION = "516f4baf13dec4ddddda8631e019b5737c8bc250"
FILES = {
    "tokenizer.json": (
        2_561_316,
        "b01c78a902aa4facb2f47f95449f48e2f7bbfea5d2472ee2f6ce92323c6f86e5",
    ),
    "onnx/model_quantized.onnx": (
        161_895_621,
        "ed45870251c9f0cf656e78aab0d37a23489066df8a222bb1c8caf8a45f2cb16d",
    ),
}


def verify(file: Path, size: int, digest: str):
    if not file.is_file() or file.is_symlink() or file.stat().st_size != size:
        raise ValueError(f"Missing or incomplete model file: {file.name}")
    with file.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise ValueError(f"SHA-256 mismatch: {file.name}")


def install(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    for name, (size, digest) in FILES.items():
        destination = directory / Path(name).name
        if destination.exists():
            verify(destination, size, digest)
            continue
        url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}"
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            staged = Path(tmp) / destination.name
            with urllib.request.urlopen(url, timeout=90) as response, staged.open("wb") as out:
                while data := response.read(1024 * 1024):
                    if out.tell() + len(data) > size:
                        raise ValueError(f"Excess data downloading {name}")
                    out.write(data)
            verify(staged, size, digest)
            staged.replace(destination)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Install pinned Jina Code ONNX files (164 MB).")
    cli.add_argument("directory", type=Path)
    args = cli.parse_args()
    install(args.directory)
    print(f"Verified {MODEL}@{REVISION} in {args.directory}")
