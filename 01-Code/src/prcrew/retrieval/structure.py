"""Build source-aligned passages from definitions, suites and document sections.

No import of the target package, no subprocess, and no evaluation of annotations.
All locations are inclusive, 1-based and refer to the original file.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Iterator


DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
_EXTENSIONS = {".py", ".pyi", ".tfw", ".md", ".rst"}


@dataclass(frozen=True, slots=True)
class Chunk:
    path: str
    start: int
    end: int
    symbol: str
    kind: str
    snippet: str
    context: str = ""

    def passage(self) -> str:
        return f"{self.path} {self.symbol}\n{self.context}\n{self.snippet}"


def sources(root: Path):
    """Use the same capability and exclusions as the MCP editor and test snapshot."""
    from ..tooling.files import Workspace

    for path, data in Workspace(root).files():
        if Path(path).suffix.lower() not in _EXTENSIONS:
            continue
        if re.search(
            r"(?:^|[/_.-])(?:hidden[-_]tests?|ai_chats|oracle_tests|artifacts|env)(?:[/_.-]|$)",
            path,
            re.I,
        ):
            continue
        text = data.decode("utf-8-sig")
        if text.strip():
            yield path, text


def module_name(path: str) -> str:
    parts = list(Path(path).with_suffix("").parts)
    if len(parts) > 1 and parts[0] == "src":
        parts.pop(0)
    if len(parts) > 1 and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def first(node: ast.AST) -> int:
    decorators = getattr(node, "decorator_list", ())
    return decorators[0].lineno if decorators else node.lineno


class Splitter:
    """Keep ordinary functions intact. For long functions, pack whole statements.

    The size is a soft limit. A multiline expression or single control flow
    statement is indivisible. Parts keep their owning definition and header.
    """

    def __init__(self, path: str, text: str, max_chars: int):
        self.path = path
        self.lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if self.lines and not self.lines[-1]:
            self.lines.pop()
        self.limit = max_chars
        self.offset = [0]
        for line in self.lines:
            self.offset.append(self.offset[-1] + len(line) + 1)

    def _length(self, lo: int, hi: int) -> int:
        return self.offset[hi] - self.offset[lo - 1]

    def _text(self, lo: int, hi: int) -> str:
        return "\n".join(self.lines[lo - 1 : hi])

    def _chunk(self, lo: int, hi: int, symbol: str, kind: str, context: str = "") -> Chunk:
        return Chunk(self.path, lo, hi, symbol, kind, self._text(lo, hi), context)

    def _pack(self, lo: int, hi: int, boundaries: list[int]) -> Iterator[tuple[int, int]]:
        # Each permissible cut lies between complete siblings, never inside one.
        previous = lo
        for new in sorted(set(boundaries + [hi + 1])):
            if new <= lo or new > hi + 1:
                continue
            if previous > lo and self._length(lo, new - 1) > self.limit:
                yield lo, previous - 1
                lo = previous
            previous = new
        if lo <= hi:
            yield lo, hi

    def _comments(self, line: int, minimum: int) -> int:
        while line > minimum and self.lines[line - 2].strip().startswith("#"):
            line -= 1
        return line

    def _definition(self, node, lo: int, prefix: str, context: str):
        symbol = f"{prefix}.{node.name}" if prefix else node.name
        hi = node.end_lineno
        is_class = isinstance(node, ast.ClassDef)
        kind = "class" if is_class else ("method" if prefix else "function")
        body_start = self._comments(first(node.body[0]), node.lineno + 1)
        header = self._text(first(node), max(node.lineno, body_start - 1))
        parent = (context + "\n" + header).strip()
        if is_class:
            # A class's declaration, fields and docstring are separated from methods.
            yield from self._scope(node.body, lo, hi, symbol, parent, kind, context)
        elif self._length(lo, hi) <= self.limit:
            yield self._chunk(lo, hi, symbol, kind, context)
        else:
            cuts = [self._comments(first(stmt), lo) for stmt in node.body[1:]]
            for start, end in self._pack(lo, hi, cuts):
                yield self._chunk(start, end, symbol, kind, context if start == lo else parent)

    def _scope(self, nodes, lo, hi, symbol, parent, kind, context=""):
        cuts = []
        for node in nodes:
            if not isinstance(node, DEFINITIONS):
                cuts.append(self._comments(first(node), lo))
                continue
            start = self._comments(first(node), lo)
            if self._text(lo, start - 1).strip():
                for a, b in self._pack(lo, start - 1, cuts):
                    yield self._chunk(a, b, symbol or "<module>", kind, context)
            yield from self._definition(node, start, symbol, parent)
            lo = node.end_lineno + 1
            cuts = []
        if lo <= hi and self._text(lo, hi).strip():
            for a, b in self._pack(lo, hi, cuts):
                yield self._chunk(a, b, symbol or "<module>", kind, context)

    def python(self, tree: ast.Module):
        yield from self._scope(tree.body, 1, len(self.lines), "", "", "module")

    def document(self, kind: str):
        # Markdown fenced code examples and TaskFlow task blocks are atomic.
        fenced = None
        cuts = []
        for i, line in enumerate(self.lines, 1):
            stripped = line.strip()
            if stripped.startswith(("```", "~~~")):
                if not fenced:
                    fenced = stripped[:3]
                elif stripped.startswith(fenced):
                    fenced = None
                continue
            if fenced:
                continue
            if kind == "workflow" and line.startswith("task "):
                cuts.append(i)
            if kind == "document" and (line.startswith("#") or not stripped):
                cuts.append(i)
        for lo, hi in self._pack(1, len(self.lines), cuts):
            if self._text(lo, hi).strip():
                yield self._chunk(lo, hi, Path(self.path).name, kind)
