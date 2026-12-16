"""Score independent runs using the assignment's four cumulative milestones."""

from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from collections.abc import Callable, Mapping, Sequence
from math import comb
from pathlib import Path
from typing import Any

Result = Mapping[str, Any]


def pass_at_k(n: int, c: int, k: int) -> float:
    """Probability that at least one of k trials drawn without replacement passed."""
    if not (0 <= c <= n and 1 <= k <= n):
        raise ValueError("expected 0 <= c <= n and 1 <= k <= n")
    return 1.0 - comb(n - c, k) / comb(n, k)


def progress_level(
    located: bool,
    syntax_ok: bool,
    regression_ok: bool,
    oracle_ok: bool | None = None,
) -> int:
    """A later success cannot compensate for a missed earlier milestone."""
    for level, milestone in enumerate((located, syntax_ok, regression_ok, oracle_ok)):
        if milestone is not True:
            return level
    return 4


def compare(
    run: Callable[[str, int], Result],
    *,
    configurations: Sequence[str] = ("A", "B"),
    repeats: int = 3,
    ks: Sequence[int] | None = None,
    oracle: Callable[[Result], bool] | None = None,
) -> dict:
    """Compare exactly two configurations on one issue, alternating trial order.

    The runner must start every trial in a fresh checkout and keep it available
    until the comparison returns. The grading callback never runs during inference.
    Unknown oracle outcomes are distinct from failures. A trial that missed an
    earlier milestone already failed the cumulative fourth level.
    """
    if len(configurations) != 2 or len(set(configurations)) != 2 or not all(configurations):
        raise ValueError("two distinct configuration names are required")
    if type(repeats) is not int or repeats < 1:
        raise ValueError("repeats must be positive")
    ks = sorted(set([1, repeats] if ks is None else ks))
    if not ks or any(type(k) is not int or not 1 <= k <= repeats for k in ks):
        raise ValueError("k must be between 1 and repeats")
    records: dict[str, list[dict]] = {name: [] for name in configurations}
    for i in range(1, repeats + 1):
        for name in configurations if i % 2 else reversed(configurations):
            result = dict(run(name, i))
            for key in ("located", "valid_patch", "public_passed"):
                if type(result.get(key)) is not bool:
                    raise ValueError(f"run must supply a boolean {key}")
            records[name].append(result)

    def rates(c: int) -> dict[str, float]:
        return {str(k): pass_at_k(repeats, c, k) for k in ks}

    summary: dict[str, dict] = {}
    for name, results in records.items():
        trials = []
        for i, result in enumerate(results, 1):
            flags = {key: result[key] for key in ("located", "valid_patch", "public_passed")}
            grade = result.get("oracle_passed")
            if oracle is not None and all(flags.values()):
                grade = oracle(result)
            if grade is not None and type(grade) is not bool:
                raise ValueError("oracle_passed must be a boolean or None")
            row = {
                "trial": i,
                **flags,
                "oracle_passed": grade,
                "level": progress_level(*flags.values(), grade),
            }
            for field in ("trace", "location_check"):
                if result.get(field) is not None:
                    row[field] = str(result[field])
            for field in ("reproduced", "accepted", "rounds"):
                if isinstance(result.get(field), (bool, int)):
                    row[field] = result[field]
            trials.append(row)
        levels = [trial["level"] for trial in trials]
        graded = oracle is not None or any(t["oracle_passed"] is not None for t in trials)
        complete = graded and all(t["level"] < 3 or t["oracle_passed"] is not None for t in trials)
        summary[name] = {
            "trials": trials,
            "progress_histogram": {str(i): levels.count(i) for i in range(5)},
            "public_pass_at_k": rates(sum(level >= 3 for level in levels)),
            "oracle_pass_at_k": rates(levels.count(4)) if complete else None,
        }
    return {"repeats": repeats, "ks": ks, "configurations": summary}


def docker_oracle(
    repo: Path,
    oracle_dir: Path,
    command: Sequence[str],
    *,
    image: str = "prcrew-sandbox:1.0",
    timeout: int = 120,
) -> bool:
    """Run a trusted post-inference grader without returning any grader output.

    The external grader follows the starter's sibling-directory layout inside
    the container. Its explicit exit-code contract is 0=pass, 1=failed tests.
    Other exits indicate infrastructure errors and must not lower Pass@k.
    """
    repo, oracle_dir = Path(repo).resolve(), Path(oracle_dir).resolve()
    if not all(p.is_dir() and "," not in str(p) and p.parent != p for p in (repo, oracle_dir)):
        raise ValueError("supply two existing, mountable directories")
    if repo.is_relative_to(oracle_dir) or oracle_dir.is_relative_to(repo):
        raise ValueError("oracle and candidate must be separate directories")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/:@-]*", image):
        raise ValueError("invalid Docker image name")
    if not command or isinstance(command, str) or timeout <= 0:
        raise ValueError("provide an argument list and a positive timeout")
    docker = shutil.which("docker")
    if not docker:
        raise RuntimeError("the external evaluator requires Docker")
    name = f"prcrew-grade-{uuid.uuid4().hex}"
    args = [
        docker,
        "run",
        "--name",
        name,
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=64",
        "--cpus=1",
        "--memory=512m",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777",
        "--mount",
        f"type=bind,src={repo},dst=/eval/target_repo,readonly",
        "--mount",
        f"type=bind,src={oracle_dir},dst=/eval/hidden_tests,readonly",
        "--workdir=/eval",
        "--env=PYTHONPATH=/eval/target_repo/src",
        "--env=PYTHONDONTWRITEBYTECODE=1",
        "--env=PYTEST_ADDOPTS=-p no:cacheprovider",
        image,
        *command,
    ]
    try:
        result = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        # Killing just the client may leave the daemon's container running.
        subprocess.run(
            [docker, "rm", "-f", name],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        raise RuntimeError("external evaluator timed out") from exc
    if result.returncode not in (0, 1):
        raise RuntimeError(f"external evaluator exited {result.returncode}")
    return result.returncode == 0
