"""Project-local source retrieval with no network activity or target execution."""

from __future__ import annotations

import ast
from collections import Counter
import os
from pathlib import Path

from .graph import adjacency, build_graph
from .ranking import Lexical, error_literals, rank, split_intents
from .structure import Splitter, sources


class CodeIndex:
    """A read-only snapshot. Recreate after edits; unchanged embeddings are reused."""

    def __init__(
        self,
        root: Path,
        cache_dir: Path | None = None,
        *,
        use_graph: bool = True,
        embeddings: str = "auto",
        model_dir: Path | None = None,
        max_chars: int = 5200,
    ):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir() or max_chars < 64:
            raise ValueError("Expected a project directory and max_chars >= 64")
        if embeddings not in ("off", "auto", "required"):
            raise ValueError("embeddings must be off, auto or required")
        self.use_graph = use_graph
        self.chunks, self.parse_errors = [], []
        trees = {}
        for path, text in sources(self.root):
            splitter = Splitter(path, text, max_chars)
            if path.lower().endswith((".py", ".pyi")):
                try:
                    trees[path] = ast.parse(text, filename=path)
                    self.chunks.extend(splitter.python(trees[path]))
                except (SyntaxError, ValueError, RecursionError):
                    self.parse_errors.append(path)
                    self.chunks.extend(splitter.document("unparsed"))
            else:
                self.chunks.extend(
                    splitter.document("workflow" if path.endswith(".tfw") else "document")
                )
        self.definitions, self.edges = build_graph(trees)
        self._exceptions = {path: list(error_literals(tree)) for path, tree in trees.items()}
        self.graph, self.labels = (
            adjacency(self.chunks, self.definitions, self.edges) if use_graph else ({}, {})
        )
        self.lexical = Lexical(self.chunks)
        self._dense = None
        self._required = embeddings == "required"
        self._fallback = "disabled" if embeddings == "off" else None
        if embeddings != "off" and self.chunks:
            directory = model_dir or os.getenv("PRCREW_EMBED_DIR")
            if directory is None and cache_dir is not None:
                directory = Path(cache_dir) / "jina-v2-code"
            if not directory or not Path(directory).is_dir():
                self._fallback = "Missing local weights. Set PRCREW_EMBED_DIR."
                if self._required:
                    raise FileNotFoundError(self._fallback)
            else:
                try:
                    from .dense import Dense

                    self._dense = Dense(Path(directory), cache_dir, self.chunks)
                except Exception as exc:
                    self._degrade(exc)

    def _degrade(self, exc):
        if self._required:
            raise RuntimeError("Required local code embeddings failed") from exc
        self._dense = None
        self._fallback = f"{type(exc).__name__}: check pinned ONNX weights, extras and cache"

    def search(self, query: str, limit: int = 8) -> list[dict]:
        if not query.strip() or limit < 1:
            return []
        query = query[:32000]
        dense = {}
        intents = []
        if self._dense is not None:
            try:
                dense = self._dense.scores(query)
                intents = [self._dense.scores(q) for q in split_intents(query)]
            except Exception as exc:
                dense = {}
                self._degrade(exc)
        return rank(
            self.chunks,
            self.lexical,
            dense,
            self.graph,
            self.labels,
            query,
            limit,
            self._exceptions,
            intents,
        )

    def references(self, symbol: str) -> list[dict]:
        """All statically resolved use sites for a dotted name or name suffix."""
        return [
            dict(
                path=e.source.path,
                line=e.source.line,
                symbol=e.source.symbol,
                kind=e.kind,
                target=e.target,
            )
            for e in self.edges
            if e.target == symbol or e.target.endswith("." + symbol)
        ]

    def definition(self, symbol: str) -> list[dict]:
        return [
            dict(path=site.path, line=site.line, symbol=name)
            for name, site in self.definitions.items()
            if name == symbol or name.endswith("." + symbol)
        ]

    def graph_summary(self) -> dict:
        return dict(
            files=len({c.path for c in self.chunks}),
            nodes=len(self.definitions),
            edges=len(self.edges),
            chunks=len(self.chunks),
            graph_enabled=self.use_graph,
            edge_types=dict(Counter(edge.kind for edge in self.edges)),
            parse_errors=self.parse_errors,
            embeddings_active=self._dense is not None,
            fallback=self._fallback,
            embedding_stats=self._dense.stats if self._dense else {},
        )
