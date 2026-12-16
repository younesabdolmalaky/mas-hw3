"""Recheck a patch in a fresh sandbox, without a model or an API credential."""

import json
from pathlib import Path
from .workspace import fresh, git
from .evidence import save, verify_trace
from .tooling import run_tests, run_oracle


def replay(base, run, out, sandbox="auto", oracle_dir=None, number=None):
    run, out = Path(run).resolve(strict=True), Path(out).resolve()
    if bool(oracle_dir) != bool(number):
        raise ValueError("Supply both --oracle-dir and --number")
    result = json.loads((run / "result.json").read_text())
    if not result["accepted"] or verify_trace(run / "trace.jsonl") != result["trace_sha256"]:
        raise ValueError("Need an accepted repair with an intact trace")
    patch = (run / "change.patch").resolve(strict=True)
    if patch.parent != run:
        raise ValueError("Patch must be local")
    repo = fresh(base, out)
    probe = (run / "reproducer.py").read_text() if result["reproduced"] else None

    def check(test=None):
        r = run_tests(repo, sandbox=sandbox, regression_test=test)
        return {k: r[k] for k in ("counts", "passed", "returncode", "sandbox")}

    report = dict(before=check(), baseline_probe=check(probe) if probe else None)
    git(repo, "apply", "--check", str(patch))
    git(repo, "apply", str(patch))
    paths = git(repo, "diff", "--name-only").splitlines()
    if sorted(paths) != sorted(result["paths"]):
        raise ValueError("Changed paths disagree with run metadata")
    report.update(after=check(), with_probe=check(probe) if probe else None, paths=paths)
    success = report["after"]["passed"]
    if probe:
        success = (
            success
            and report["baseline_probe"]["returncode"] == 1
            and report["with_probe"]["passed"]
        )
    if oracle_dir:
        report["oracle"] = run_oracle(repo, oracle_dir, number, sandbox)
        success = success and report["oracle"]["passed"]
    report["passed"] = success
    save(out / "replay.json", report)
    return report
