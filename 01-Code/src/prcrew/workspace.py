"""Work only in a fresh filtered copy. A published patch can be staged against a trusted clone."""

import os
import subprocess
from pathlib import Path
from .tooling.files import Workspace


def git(repo, *args):
    env = dict(
        PATH=os.environ["PATH"],
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="file",
        GIT_NO_LAZY_FETCH="1",
    )
    result = subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "user.name=PR Crew",
            "-c",
            "user.email=prcrew@localhost",
            *args,
        ],
        env=env,
        cwd=repo,
        text=True,
        capture_output=True,
        timeout=60,
    )
    if result.returncode:
        raise ValueError("Git " + args[0] + " failed. Check patch, base revision, and checkout.")
    return result.stdout.strip()


def fresh(repo, out):
    repo, out = Path(repo).resolve(strict=True), Path(out).resolve()
    if out.is_relative_to(repo):
        raise ValueError("Output must be outside the target repository")
    out.mkdir(parents=True, exist_ok=False)
    target = out / "repo"
    target.mkdir()
    files = []
    for path, data in Workspace(repo).files():
        f = target / path
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes(data)
        files.append(path)
    if not files:
        raise ValueError("Empty target snapshot")
    git(target, "init", "-q", "-b", "main")
    git(target, "add", "--all")
    git(target, "commit", "-qm", "Snapshot public project files")
    git(target, "switch", "-qc", "prcrew/repair")
    return target


def stage(base, patch, out):
    base = Path(base).resolve(strict=True)
    patch = Path(patch).resolve(strict=True)
    out = Path(out).resolve()
    if out.exists() or out.is_relative_to(base) or not (base / ".git").is_dir():
        raise ValueError("Supply a trusted clone and a new external directory")
    git(base.parent, "clone", "--no-local", "--no-hardlinks", "--", str(base), str(out))
    git(out, "switch", "-qc", "prcrew/repair")
    git(out, "apply", "--index", "--check", str(patch))
    git(out, "apply", "--index", str(patch))
    git(out, "commit", "-qm", "Apply reviewed PR Crew change")
    return git(out, "rev-parse", "HEAD")
