# Running tests in isolation

Build the trusted image from the project root. Its build context excludes candidate files. Install any reviewed, pinned third-party dependencies in a derivative image before working on a project that needs them. TaskFlow needs only the supplied packages.

```sh
docker build -t prcrew-sandbox:1.0 sandbox/
python -c 'from prcrew.tooling import sandbox_status; print(sandbox_status("docker"))'
python -m pytest -q tests/test_tooling.py
```

Use `sandbox="docker"` for an explicit Docker requirement. The automatic choice checks for the local image, then probes the macOS profile if available. If neither is available, the runner stops. A surrounding application sandbox may prevent a macOS profile from starting.

| Boundary | Docker | macOS |
| --- | --- | --- |
| Source | Filtered read-only snapshot | Filtered read-only snapshot |
| Scratch files | 64 MiB temporary filesystem | Private temporary directory |
| Network | Docker network disabled | Seatbelt denies network operations |
| Processes | User 65534, no capabilities, 64 PID limit | No fork, only the designated interpreter may execute |
| Resources | 1 CPU and 512 MiB memory | CPU and wall time, no hard RAM quota |
| Runtime | Image dependencies | Current interpreter's standard library and environment packages |

Both runners bound wall time, CPU time, open descriptors, per-file writes and captured output. The macOS profile needs a dedicated, trusted Python environment without secrets or unrelated packages. Prefer Docker for unfamiliar code and for a fixed dependency set. The macOS profile depends on the system-provided `sandbox-exec` utility and may be unavailable on some installations.

## What can reach a test

The runner copies supported text files only. It filters hidden paths, symlinks, hardlinks, directories reserved for private tests, common credential names and recognizable key formats. It rejects source snapshots larger than 64 MiB and skips files larger than 512 KiB. This filter is a precaution. Provide a clean repository and review whether the selected files may be sent to the configured model.

The test process receives a new environment. Pytest plugin auto-discovery, persistent caching and candidate configuration are disabled. Project imports resolve from `src/` and the repository root. The default suite runs `tests/` when present. A supplied regression lives only in the disposable copy. The score helper runs separately after the agent finishes and returns a verdict without test output. The MCP server has no grading tool.

## Inspect the integration

The [Python MCP SDK](https://github.com/modelcontextprotocol/python-sdk) starts a per-run stdio service for file reads, code search, navigation, edits, test execution and patch extraction. The [reference Git server](https://github.com/modelcontextprotocol/servers/tree/main/src/git) uses another connection. Its only client operation is reading status in a checkout initialized by the supervisor. Never point that operation at an arbitrary pre-existing Git configuration.

Use the [Docker run reference](https://docs.docker.com/reference/cli/docker/container/run/) to review isolation flags in `src/prcrew/tooling/sandbox.py`. The tests cover command construction on every platform. Live backend checks run only when their respective probes succeed. Look for skipped tests before interpreting an all-green report.
