"""Optional CPU-only search query expansion with pinned SmolLM2-135M-Instruct.

Run python -m prcrew.local DIR once to download the model. The solver
only reads verified local data. No hub SDK, remote code, or model tools.
"""

from __future__ import annotations

import hashlib
import re
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

MODEL = "HuggingFaceTB/SmolLM2-135M-Instruct"
REVISION = "a91318be21aeaf0879874faa161dcb40c68847e9"
_FILES = {
    "tokenizer.json": (
        "tokenizer.json",
        "9ca9acddb6525a194ec8ac7a87f24fbba7232a9a15ffa1af0c1224fcd888e47c",
    ),
    "model.onnx": (
        "onnx/model_quantized.onnx",
        "ecc1a19eece6494e2963cf74f78ace35916e8d0b803168ddd41db00979f18e39",
    ),
}


def _check(path: Path, digest: str) -> None:
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"unexpected checksum for {path.name}")


def download(model_dir: Path) -> None:
    """Explicit setup step. Refuse to replace existing files with bad checksums."""
    model_dir.mkdir(parents=True, exist_ok=True)
    for filename, (relative, digest) in _FILES.items():
        dest = model_dir / filename
        if dest.exists():
            _check(dest, digest)
            continue
        url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{relative}"
        with tempfile.TemporaryDirectory(dir=model_dir) as tmp:
            part = Path(tmp) / filename
            with urllib.request.urlopen(url, timeout=90) as response, part.open("wb") as out:
                while chunk := response.read(1024 * 1024):
                    out.write(chunk)
                    if out.tell() > 145_000_000:
                        raise ValueError("model data exceeds expected size")
            _check(part, digest)
            part.rename(dest)


@lru_cache(maxsize=1)
def _load(root: Path):
    for name, (_, digest) in _FILES.items():
        _check(root / name, digest)
    import onnxruntime as ort
    from tokenizers import Tokenizer

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(root / "model.onnx"), options, providers=["CPUExecutionProvider"]
    )
    return session, Tokenizer.from_file(str(root / "tokenizer.json"))


def _terms(generated: str) -> str:
    """Discard markup and command syntax. Only bounded lexical hints survive."""
    words = re.findall(r"\b[A-Za-z_][A-Za-z_0-9]{2,39}\b", generated.lower())
    ignore = {"the", "this", "that", "with", "for", "and", "keywords", "python", "issue"}
    return " ".join(list(dict.fromkeys(word for word in words if word not in ignore))[:10])


def expand_query(text: str, model_dir: Path, *, max_new_tokens: int = 32) -> str:
    """Generate terms for local retrieval using greedy decoding and a short KV cache."""
    if type(max_new_tokens) is not int or not 1 <= max_new_tokens <= 64:
        raise ValueError("max_new_tokens must be in 1..64")
    session, tokenizer = _load(Path(model_dir).resolve())
    import numpy as np

    # Strip chat delimiters and bound the untrusted input independently of token limits.
    text = text[:2400].replace("<|", " ").replace("|>", " ")
    text = re.sub(r"^#+\s*(?:[A-Z]+-\d+:\s*)?", "", text.strip().split("\n")[0])
    text = text.replace("`", "")
    prefix = (
        "<|im_start|>system\nYou are a helpful AI assistant.<|im_end|>\n"
        "<|im_start|>user\nExtract five keywords from this text: "
    )
    suffix = "<|im_end|>\n<|im_start|>assistant\nKeywords:\n-"
    prompt = (
        tokenizer.encode(prefix).ids
        + tokenizer.encode(text).ids[:96]
        + tokenizer.encode(suffix).ids
    )
    ids = np.array([prompt], dtype=np.int64)
    inputs = {node.name for node in session.get_inputs()}
    outputs = [node.name for node in session.get_outputs()]
    # In this exact ONNX graph each attention key/value has 3 heads of width 64.
    cache = {
        name: np.empty((1, 3, 0, 64), dtype=np.float32)
        for name in inputs
        if name.startswith("past_key_values.")
    }
    generated = []
    past = 0
    for _ in range(max_new_tokens):
        length = past + ids.shape[1]
        feed = dict(cache, input_ids=ids)
        if "attention_mask" in inputs:
            feed["attention_mask"] = np.ones((1, length), dtype=np.int64)
        if "position_ids" in inputs:
            feed["position_ids"] = np.arange(past, length, dtype=np.int64)[None, :]
        result = dict(zip(outputs, session.run(None, feed), strict=True))
        token = int(result["logits"][0, -1].argmax())
        if token in {1, 2}:
            break
        generated.append(token)
        cache = {name: result[name.replace("past_key_values.", "present.")] for name in cache}
        past = length
        ids = np.array([[token]], dtype=np.int64)
    return _terms(tokenizer.decode(generated))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Download and verify SmolLM2 local search files")
    parser.add_argument("directory", type=Path)
    download(parser.parse_args().directory)
