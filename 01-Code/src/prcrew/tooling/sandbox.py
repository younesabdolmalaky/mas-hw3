"""Run pytest on a filtered, disposable snapshot. Never invoke pytest on the host."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import uuid
from pathlib import Path

from .files import Workspace

IMAGE = "prcrew-sandbox:1.0"
_SEATBELT = "/usr/bin/sandbox-exec"
_PROFILE = """
(version 1)
(deny default)
(allow process-exec (literal (param "INTERPRETER")))
(allow file-map-executable file-read*
    (literal "/") (literal (param "INTERPRETER"))
    (subpath "/System/Library") (subpath "/usr/lib")
    (subpath (param "BASE")) (subpath (param "SITE")))
(allow file-read* (literal "/dev/urandom") (literal "/dev/random")
    (literal "/dev/null") (subpath "/private/var/db/timezone") (subpath "/usr/share/terminfo")
    (subpath (param "STAGE")))
(allow file-read* file-write* (subpath (param "TMP")))
(allow file-write* (literal "/dev/null"))
"""
# Do not expand PYTHONPATH, sitecustomize, user .pth files or pytest plugins.
# Import the trusted pytest runner before adding the candidate source paths.
_RUNNER = """
import os, resource, sys
from pathlib import Path
cpu = int(sys.argv.pop(1))
site = sys.argv.pop(1)
for k,n in [(resource.RLIMIT_CORE,0), (resource.RLIMIT_CPU,cpu),
            (resource.RLIMIT_FSIZE,16*1024*1024), (resource.RLIMIT_NOFILE,128)]:
    top = resource.getrlimit(k)[1]
    n = min(n,top) if top != resource.RLIM_INFINITY else n
    resource.setrlimit(k,(n,n))
if site:
    sys.path.append(site)
import pytest
if sys.argv[1:] == ['--probe']:
    print("isolated-pytest",pytest.__version__)
else:
    sys.path[:0]=[str(Path.cwd() / 'src'),str(Path.cwd())]
    root = '..' if Path(sys.argv[1]).is_absolute() else '.'
    raise SystemExit(pytest.main(['-q','--tb=short','-p','no:cacheprovider',
                                  '--color=no','--maxfail=8','--disable-warnings',
                                  '-c','/dev/null',f'--rootdir={root}',f'--confcutdir={root}', *sys.argv[1:]]))
"""


class SandboxUnavailable(RuntimeError):
    pass


def _mac_cmd(stage: Path, tmp: Path, timeout: int, args: list[str]) -> list[str]:
    exe = Path(sys.executable).resolve()
    site = Path(sysconfig.get_path("purelib")).resolve()
    params = {
        "INTERPRETER": exe,
        "BASE": Path(sys.base_prefix).resolve() / "lib",
        "SITE": site,
        "STAGE": stage,
        "TMP": tmp,
    }
    # Python and pytest resolve the ancestors of the interpreter, environment
    # and snapshot. Allow stat on those directories only. Parameters keep even
    # unusual paths out of the policy source.
    profile = _PROFILE
    ancestors = sorted({parent for path in params.values() for parent in path.parents})
    for i, parent in enumerate(ancestors):
        key = f"ANCESTOR{i}"
        params[key] = parent
        profile += f'\n(allow file-read-metadata (literal (param "{key}")))'
    cmd = [_SEATBELT]
    for key, path in params.items():
        cmd.extend(["-D", f"{key}={path}"])
    return [
        *cmd,
        "-p",
        profile,
        str(exe),
        "-I",
        "-S",
        "-B",
        "-c",
        _RUNNER,
        str(timeout),
        str(site),
        *args,
    ]


def _docker_cmd(stage: Path, timeout: int, args: list[str], name: str) -> list[str]:
    if "," in str(stage):
        raise ValueError("Docker mount paths cannot contain commas")
    return [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=64",
        "--memory=512m",
        "--memory-swap=512m",
        "--cpus=1",
        "--ipc=none",
        "--log-driver=none",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777",
        "--mount",
        f"type=bind,src={stage},dst=/workspace,readonly",
        "--workdir",
        "/workspace",
        IMAGE,
        "python",
        "-I",
        "-B",
        "-c",
        _RUNNER,
        str(timeout),
        "",
        *args,
    ]


def _mac_env(tmp: Path) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp),
        "TMPDIR": str(tmp),
        "LC_CTYPE": "UTF-8",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }


def _docker_env() -> dict[str, str]:
    return {
        key: os.environ[key]
        for key in ("HOME", "PATH", "DOCKER_HOST", "DOCKER_CONTEXT")
        if key in os.environ
    }


def sandbox_status(sandbox: str = "auto") -> dict:
    """Verify the requested backend without touching a candidate repository."""
    if sandbox not in {"auto", "docker", "macos"}:
        raise ValueError("sandbox must be auto, docker or macos")
    details = []
    if sandbox in {"docker", "auto"}:
        if shutil.which("docker"):
            try:
                cp = subprocess.run(
                    ["docker", "image", "inspect", IMAGE],
                    timeout=5,
                    env=_docker_env(),
                    capture_output=True,
                )
                if cp.returncode == 0:
                    return {"available": True, "backend": "docker", "detail": IMAGE}
            except (OSError, subprocess.TimeoutExpired):
                pass
        details.append(f"Need a Docker daemon and docker build -t {IMAGE} sandbox/")
    if sandbox in {"macos", "auto"} and sys.platform == "darwin" and Path(_SEATBELT).is_file():
        with tempfile.TemporaryDirectory(prefix="crew-probe-") as name:
            stage = Path(name).resolve()
            tmp = stage / "tmp"
            tmp.mkdir()
            try:
                cp = subprocess.run(
                    _mac_cmd(stage, tmp, 6, ["--probe"]),
                    env=_mac_env(tmp),
                    cwd=stage,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                if cp.returncode == 0 and cp.stdout.startswith("isolated-pytest "):
                    return {"available": True, "backend": "macos", "detail": cp.stdout.strip()}
                details.append(
                    f"macOS Seatbelt probe failed ({cp.returncode}): {cp.stderr.strip()[-300:]}"
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                details.append(f"macOS Seatbelt unavailable ({type(exc).__name__})")
    return {
        "available": False,
        "backend": None,
        "detail": ". ".join(details) or "macOS sandbox unavailable",
    }


def _backend(sandbox: str) -> str:
    result = sandbox_status(sandbox)
    if not result["available"]:
        raise SandboxUnavailable(result["detail"])
    return result["backend"]


def _execute(
    stage: Path,
    tmp: Path,
    backend: str,
    timeout: int,
    args: list[str],
    *,
    read_root: Path | None = None,
) -> dict:
    """Read a bounded tail as the process runs. Terminate the group on timeout."""
    name = "prcrew-" + uuid.uuid4().hex
    if backend == "docker":
        cmd, env = _docker_cmd(stage, timeout, args, name), _docker_env()
    elif backend == "macos":
        cmd, env = _mac_cmd(read_root or stage, tmp, timeout, args), _mac_env(tmp)
    else:
        raise SandboxUnavailable("no unconfined execution path")
    started = time.monotonic()
    output = bytearray()

    def drain(stream):
        for chunk in iter(lambda: stream.read(8192), b""):
            output.extend(chunk)
            del output[:-32768]

    with subprocess.Popen(
        cmd,
        cwd=stage,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    ) as proc:
        reader = threading.Thread(target=drain, args=(proc.stdout,), daemon=True)
        reader.start()
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if backend == "docker":
                subprocess.run(
                    ["docker", "rm", "-f", name], capture_output=True, timeout=10, env=env
                )
            proc.wait()
            rc = 124
        reader.join(timeout=3)
    text = (
        output.decode("utf-8", "replace").replace(str(stage), "<repo>").replace(str(tmp), "<tmp>")
    )
    for path, label in (
        (sys.prefix, "<python>"),
        (sys.base_prefix, "<runtime>"),
        (str(Path.home()), "<home>"),
    ):
        if len(path) > 4:
            text = text.replace(path, label)
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    if rc == 124:
        text += f"\nSandbox timeout after {timeout}s"
    if backend == "docker" and rc in (125, 126, 127):
        raise SandboxUnavailable(text[-500:])
    # An early exit before the pytest summary, including sys.exit(0), is not a pass.
    counts = {
        key: int(n)
        for n, key in re.findall(r"\b(\d+) (passed|failed|skipped|errors?)\b", text[-300:])
    }
    return {
        "passed": rc == 0 and counts.get("passed", 0) > 0,
        "returncode": rc,
        "output": text,
        "counts": counts,
        "sandbox": backend,
        "duration_s": round(time.monotonic() - started, 3),
    }


def _snapshot(root: Path, stage: Path) -> None:
    stage.mkdir(mode=0o755)
    for name, data in Workspace(root).files():
        dest = stage / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        dest.chmod(0o644)
    # The Docker process deliberately runs as nobody, even on a host with umask 077.
    for base, _, _ in os.walk(stage):
        Path(base).chmod(0o755)


def _targets(stage: Path, targets: list[str] | None) -> list[str]:
    if not targets:
        return ["tests"] if (stage / "tests").is_dir() else ["."]
    if isinstance(targets, str) or len(targets) > 40:
        raise ValueError("expected a list of at most 40 public test paths")
    for spec in targets:
        name, *nodes = spec.split("::")
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*(?:/[a-zA-Z0-9_.-]+)*", name):
            raise ValueError("invalid pytest target")
        if any(part in {".", ".."} for part in name.split("/")) or any(
            not re.fullmatch(r"[a-zA-Z0-9_]+", part) for part in nodes
        ):
            raise ValueError("invalid pytest target")
        path = stage / name
        if not path.is_dir() and not (path.is_file() and path.suffix == ".py"):
            raise ValueError(f"missing public test target: {name}")
    return list(targets)


def run_tests(
    root: Path,
    targets: list[str] | None = None,
    sandbox: str = "auto",
    timeout: int = 90,
    regression_test: str | None = None,
) -> dict:
    """Run only in the selected isolation boundary, with no live checkout mount."""
    timeout = min(max(int(timeout), 1), 300)
    backend = _backend(sandbox)
    with tempfile.TemporaryDirectory(prefix="prcrew-") as name:
        parent = Path(name).resolve()
        stage, tmp = parent / "repo", parent / "tmp"
        tmp.mkdir()
        _snapshot(root, stage)
        args = _targets(stage, targets)
        if regression_test:
            if len(regression_test) > 24000:
                raise ValueError("regression test too long")
            test = stage / f"test_prcrew_{uuid.uuid4().hex[:10]}.py"
            test.write_text(regression_test, encoding="utf-8")
            test.chmod(0o644)
            if "." not in args:
                args.append(test.name)
        return _execute(stage, tmp, backend, timeout, args)


def run_oracle(
    repo: Path, oracle_dir: Path, issue: int, sandbox: str = "auto", timeout: int = 120
) -> dict:
    """Post-run scoring only. Never export test contents, names, errors or private logs.

    Use the documented starter grader in Docker. On macOS, fork/exec is denied
    inside the profile, so invoke the selected pytest module in the same isolated
    process. This is intentionally not a command accepted by the MCP server.
    """
    if type(issue) is not int or not 1 <= issue <= 7:
        raise ValueError("expected starter issue number 1..7")
    oracle = Path(oracle_dir).resolve(strict=True)
    repo = Path(repo).resolve(strict=True)
    if not oracle.is_dir() or repo.is_relative_to(oracle) or oracle.is_relative_to(repo):
        raise ValueError("evaluation must be outside the agent checkout")
    backend = _backend(sandbox)
    started = time.monotonic()
    timeout = min(max(int(timeout), 1), 300)
    with tempfile.TemporaryDirectory(prefix="crew-score-") as name:
        base = Path(name).resolve()
        stage, private, tmp = base / "target_repo", base / "hidden_tests", base / "tmp"
        tmp.mkdir()
        _snapshot(repo, stage)
        _snapshot(oracle, private)
        if backend == "docker":
            from prcrew.experiments import docker_oracle

            command = ["python", "hidden_tests/run_eval.py", "--issue", str(issue)]
            passed = docker_oracle(stage, private, command, timeout=timeout)
        else:
            # Match only one numbered issue group. Do not run other issues or
            # silently convert a missing module / collection error into a failure.
            pattern = re.compile(rf"(?:^|[/_-])(?:issue[_-]?)?0*{issue}(?:[._/-]|$)", re.I)
            selected = [
                str(path)
                for path in sorted(private.rglob("test*.py"))
                if pattern.search(path.relative_to(private).as_posix())
            ]
            if not selected:
                raise RuntimeError("no matching oracle module, use the Docker evaluator")
            result = _execute(stage, tmp, backend, timeout, selected, read_root=base)
            if not (
                result["passed"] or (result["returncode"] == 1 and result["counts"].get("failed"))
            ):
                raise RuntimeError(f"external evaluator inconclusive (exit {result['returncode']})")
            passed = result["passed"]
    return {
        "passed": passed,
        "output": "passed" if passed else "failed",
        "sandbox": backend,
        "returncode": 0 if passed else 1,
        "duration_s": round(time.monotonic() - started, 3),
    }
