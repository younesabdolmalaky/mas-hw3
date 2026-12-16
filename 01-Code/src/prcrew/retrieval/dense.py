"""CPU-only Jina v2 Code. Caches normalized vectors, never source text or queries."""

from __future__ import annotations

from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from .download import FILES, MODEL, REVISION, verify

_DIM = 768
_NS = f"{MODEL}:{REVISION}:mean-v1:"


class Dense:
    def __init__(self, directory, cache, chunks):
        for name, (size, digest) in FILES.items():
            verify(directory / Path(name).name, size, digest)
        self.tok = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tok.no_padding()
        # Keep the source chunk intact. Pool all windows for an oversized atom.
        self.tok.enable_truncation(max_length=1536, stride=0)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        options.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(
            str(directory / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.inputs = {arg.name for arg in self.session.get_inputs()}
        self.stats = {
            "model": MODEL,
            "revision": REVISION,
            "chunks": len(chunks),
            "cache_hits": 0,
            "computed": 0,
        }
        store = ":memory:"
        if cache is not None:
            Path(cache).mkdir(parents=True, exist_ok=True)
            store = Path(cache) / "embeddings.sqlite3"
            if store.is_symlink():
                raise ValueError("Symlinked vector cache")
        with closing(sqlite3.connect(store, timeout=20)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("CREATE TABLE IF NOT EXISTS vectors(digest TEXT PRIMARY KEY, vec BLOB)")
            self.matrix = self._load(db, [c.passage() for c in chunks])

    def _load(self, db, texts):
        keys = [hashlib.sha256((_NS + t).encode()).hexdigest() for t in texts]
        output = np.zeros((len(keys), _DIM), dtype=np.float32)
        missing = []
        for i, key in enumerate(keys):
            row = db.execute("SELECT vec FROM vectors WHERE digest=?", (key,)).fetchone()
            if row and isinstance(row[0], bytes) and len(row[0]) == 4 * _DIM:
                vec = np.frombuffer(row[0], dtype="<f4")
                if np.isfinite(vec).all() and abs(np.linalg.norm(vec) - 1) < 0.001:
                    output[i] = vec
                    self.stats["cache_hits"] += 1
                    continue
            missing.append(i)
        for start in range(0, len(missing), 128):
            indices = missing[start : start + 128]
            vectors = self._encode([texts[i] for i in indices])
            output[indices] = vectors
            with db:
                db.executemany(
                    "INSERT OR REPLACE INTO vectors(digest,vec) VALUES(?,?)",
                    [(keys[i], output[i].astype("<f4").tobytes()) for i in indices],
                )
        self.stats["computed"] = len(missing)
        return output

    def _encode(self, texts):
        inputs = []
        for i, text in enumerate(texts):
            enc = self.tok.encode(text)
            for part in [enc, *enc.overflowing]:
                inputs.append((i, part.ids))
        inputs.sort(key=lambda pair: len(pair[1]))
        out = np.zeros((len(texts), _DIM), dtype=np.float32)
        offset = 0
        while offset < len(inputs):
            # Length buckets reduce wasted padding and limit quadratic attention memory.
            end = offset + 1
            while (
                end < len(inputs)
                and end - offset < 8
                and len(inputs[end][1]) * (end + 1 - offset) <= 1024
            ):
                end += 1
            batch = inputs[offset:end]
            width = len(batch[-1][1])
            pad = self.tok.token_to_id("<pad>") or self.tok.token_to_id("[PAD]") or 0
            ids = np.full((len(batch), width), pad, dtype=np.int64)
            mask = np.zeros_like(ids)
            for j, (_, tokens) in enumerate(batch):
                ids[j, : len(tokens)] = tokens
                mask[j, : len(tokens)] = 1
            tensors = dict(input_ids=ids, attention_mask=mask, token_type_ids=np.zeros_like(ids))
            hidden = self.session.run(None, {k: tensors[k] for k in self.inputs})[0]
            for j, (i, tokens) in enumerate(batch):
                out[i] += hidden[j, : len(tokens)].sum(axis=0)
            offset = end
        # L2-normalized sums equal normalized mask-aware means.
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms == 0).any():
            raise ArithmeticError("Non-finite or empty model output")
        return out / norms

    def scores(self, query):
        # Avoid Accelerate/BLAS floating-point status leakage between ONNX and NumPy.
        similarities = np.einsum("ij,j->i", self.matrix, self._encode([query])[0])
        if not np.isfinite(similarities).all():
            raise ArithmeticError("Invalid similarity")
        # Suppress similarities below the project's median background.
        background = float(np.median(similarities)) if len(similarities) > 4 else 0.0
        order = np.argsort(-similarities, kind="stable")[:60]
        return {int(i): float(similarities[i]) for i in order if similarities[i] > background}
