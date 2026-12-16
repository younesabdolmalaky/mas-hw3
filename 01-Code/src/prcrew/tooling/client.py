"""Typed MCP transport for the private tool service and optional reference Git server."""

from __future__ import annotations

import json
import os
import sys
import time
from contextlib import AsyncExitStack
from datetime import timedelta
from pathlib import Path
from typing import Callable

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ToolError(RuntimeError):
    pass


async def _session(
    stack: AsyncExitStack, args: list[str], timeout: int, extra_env: dict | None = None
) -> ClientSession:
    # Use an absolute executable and trusted working directory. Never import a
    # target's mcp.py, sitecustomize.py, etc. The SDK only inherits its safe list.
    env = {
        "PYTHONNOUSERSITE": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        **(extra_env or {}),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-B", *args],
        env=env,
        cwd=str(Path(__file__).resolve().parent),
    )
    read, write = await stack.enter_async_context(stdio_client(params))
    session = await stack.enter_async_context(
        ClientSession(read, write, read_timeout_seconds=timedelta(seconds=timeout + 30))
    )
    await session.initialize()
    return session


def _text(result) -> str:
    return "\n".join(block.text for block in result.content if block.type == "text")


class ToolClient:
    def __init__(
        self,
        root: Path,
        sandbox: str = "auto",
        cache_dir: Path | None = None,
        index_options: dict | None = None,
        timeout: int = 90,
        trace: Callable[[dict], None] | None = None,
    ):
        self.root = Path(root).resolve(strict=True)
        self.timeout = min(max(int(timeout), 1), 300)
        opts = dict(index_options or {})
        if not opts.get("model_dir") and os.getenv("PRCREW_EMBED_DIR"):
            opts["model_dir"] = os.environ["PRCREW_EMBED_DIR"]
        if opts.get("model_dir"):
            opts["model_dir"] = str(Path(opts["model_dir"]).resolve())
        self._config = {
            "root": str(self.root),
            "sandbox": sandbox,
            "index_options": opts,
            "cache_dir": str(Path(cache_dir).resolve()) if cache_dir else None,
            "timeout": self.timeout,
        }
        self.trace = trace
        self.names: list[str] = []
        self._stack = AsyncExitStack()
        self._client = None

    async def __aenter__(self):
        src = str(Path(__file__).resolve().parents[2])
        bootstrap = (
            "import sys; sys.path.insert(0,sys.argv.pop(1)); "
            "from prcrew.tooling.server import main; main()"
        )
        try:
            self._client = await _session(
                self._stack,
                ["-c", bootstrap, src, json.dumps(self._config)],
                self.timeout,
            )
            self.names = [tool.name for tool in (await self._client.list_tools()).tools]
        except BaseException:
            await self._stack.aclose()
            raise
        return self

    async def __aexit__(self, *_exc):
        self._client = None
        await self._stack.aclose()

    def _record(self, name: str, started: float, ok: bool, **metadata) -> None:
        if self.trace:
            self.trace(
                {
                    "tool": name,
                    "transport": "mcp/stdio",
                    "ok": ok,
                    "duration_s": round(time.monotonic() - started, 3),
                    **metadata,
                }
            )

    async def call(self, name: str, **kwargs) -> dict:
        started = time.monotonic()
        if not self._client or name not in self.names:
            raise ToolError(f"unavailable MCP tool: {name}")
        try:
            result = await self._client.call_tool(name, arguments=kwargs)
            if result.isError:
                raise ToolError(_text(result)[:1200])
            data = result.structuredContent
            if data is None:
                data = json.loads(_text(result))
            if not isinstance(data, dict):
                raise ToolError("invalid MCP response")
        except Exception as exc:
            self._record(name, started, False, error=type(exc).__name__)
            if isinstance(exc, ToolError):
                raise
            raise ToolError(f"{name} failed: {str(exc)[:600]}") from exc
        self._record(name, started, True, fields=sorted(data.keys()))
        return data

    async def git_status(self) -> str:
        """Read status through the official Git MCP for a runner-created checkout.

        The only callable tool is git_status and the repository is fixed at
        construction. Use this integration only for a Git directory initialized
        by the runner, never for an externally supplied .git configuration.
        """
        started = time.monotonic()
        env = {
            "GIT_CONFIG_COUNT": "3",
            "GIT_CONFIG_KEY_0": "core.fsmonitor",
            "GIT_CONFIG_VALUE_0": "false",
            "GIT_CONFIG_KEY_1": "core.hooksPath",
            "GIT_CONFIG_VALUE_1": os.devnull,
            "GIT_CONFIG_KEY_2": "submodule.recurse",
            "GIT_CONFIG_VALUE_2": "false",
        }
        try:
            async with AsyncExitStack() as stack:
                args = ["-m", "mcp_server_git", "--repository", str(self.root)]
                session = await _session(stack, args, self.timeout, env)
                if "git_status" not in {t.name for t in (await session.list_tools()).tools}:
                    raise ToolError("reference Git MCP lacks git_status")
                result = await session.call_tool(
                    "git_status", arguments={"repo_path": str(self.root)}
                )
            if result.isError:
                raise ToolError("reference Git MCP could not read checkout")
        except Exception as exc:
            self._record("git_status", started, False, error=type(exc).__name__)
            raise ToolError(f"Git MCP failed: {str(exc)[:500]}") from exc
        self._record("git_status", started, True, server="mcp-server-git")
        return _text(result)[:8192]
