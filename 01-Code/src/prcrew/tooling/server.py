"""Private, per-run MCP server. No shell, raw Git or external grader endpoints."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from threading import RLock

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.server import Settings
from pydantic import BaseModel, ConfigDict

from .files import Workspace
from .sandbox import run_tests as _run_tests


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    old: str
    new: str
    sha256: str | None = None


def server(
    root: str,
    sandbox: str = "auto",
    cache_dir: str | None = None,
    index_options: dict | None = None,
    timeout: int = 90,
) -> FastMCP:
    ws = Workspace(Path(root))
    cache = Path(cache_dir).resolve() if cache_dir else None
    if cache and cache.is_relative_to(ws.root):
        raise ValueError("keep index caches outside the candidate checkout")
    # mcp 1.26 declares its lifespan annotation before FastMCP is defined.
    Settings.model_rebuild()
    app = FastMCP("prcrew", log_level="WARNING")
    lock = RLock()
    index = None

    def get_index():
        nonlocal index
        if index is None:
            from prcrew.retrieval import CodeIndex

            index = CodeIndex(ws.root, cache_dir=cache, **(index_options or {}))
        return index

    @app.tool()
    def list_files() -> dict:
        """List source, public tests, text documentation and workflow files."""
        with lock:
            return {"files": [name for name, _ in ws.files()]}

    @app.tool()
    def search_code(query: str, limit: int = 8) -> dict:
        """Find relevant code definitions using lexical, semantic and reference signals."""
        with lock:
            if not query.strip() or len(query) > 24000:
                raise ValueError("expected 1 to 24000 characters")
            code = get_index()
            hits = code.search(query, limit=min(max(limit, 1), 40))
            return {"hits": hits, "graph": code.graph_summary()}

    @app.tool()
    def references(symbol: str) -> dict:
        """Resolve likely callers, imports and other references to a symbol."""
        with lock:
            code = get_index()
            return {
                "references": code.references(symbol)[:100],
                "definitions": code.definition(symbol)[:100],
                "graph": code.graph_summary(),
            }

    @app.tool()
    def read_code(path: str, start: int = 1, end: int | None = None) -> dict:
        """Read an inclusive, one-based line range plus the current file digest."""
        with lock:
            return ws.read(path, start, end)

    @app.tool()
    def edit_code(edits: list[Edit]) -> dict:
        """Apply a batch of unique exact source replacements, validated before commit."""
        nonlocal index
        with lock:
            changed = ws.edit([edit.model_dump() for edit in edits])
            index = None
            return changed

    @app.tool()
    def run_tests(targets: list[str] | None = None, regression_test: str | None = None) -> dict:
        """Run public tests plus an optional temporary regression in an isolated copy."""
        with lock:
            return _run_tests(ws.root, targets, sandbox, timeout, regression_test)

    @app.tool()
    def git_diff() -> dict:
        """Show the cumulative patch from edits in this session only."""
        with lock:
            return {"diff": ws.diff()}

    return app


def main():
    server(**json.loads(sys.argv[1])).run(transport="stdio")


if __name__ == "__main__":
    main()
