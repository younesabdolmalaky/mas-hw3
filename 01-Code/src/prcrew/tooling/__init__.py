"""Supervisor capabilities. The external grader is deliberately absent from MCP."""

from .sandbox import SandboxUnavailable, run_oracle, run_tests, sandbox_status

__all__ = [
    "ToolClient",
    "ToolError",
    "SandboxUnavailable",
    "run_tests",
    "sandbox_status",
    "run_oracle",
]


def __getattr__(name: str):
    if name in {"ToolClient", "ToolError"}:
        from .client import ToolClient, ToolError

        return {"ToolClient": ToolClient, "ToolError": ToolError}[name]
    raise AttributeError(name)
