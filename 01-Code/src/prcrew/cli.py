"""Command-line entry points. All output directories for repair runs must be new."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from .evidence import save, verify_trace
from .retrieval import CodeIndex


def emit(data):
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def parser():
    p = argparse.ArgumentParser(prog="prcrew", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def new(name, help):
        return sub.add_parser(name, help=help)

    for cmd, expl in [
        ("search", "Hybrid source search"),
        ("navigate", "Definitions and references"),
        ("bench", "Measure ranking on annotated queries"),
        ("solve", "Investigate and repair an issue"),
        ("compare", "Repeated graph-on vs graph-off repairs with optional external scoring"),
    ]:
        q = new(cmd, expl)
        q.add_argument("--repo", type=Path, default=Path("target_repo"))
        q.add_argument("--cache-dir", type=Path, default=Path(".cache/prcrew"))
        q.add_argument("--embeddings", choices=["auto", "required", "off"], default="auto")
        if cmd != "compare":
            q.add_argument("--no-graph", action="store_true")
        if cmd in ("search", "navigate"):
            q.add_argument("query")
            q.add_argument("--limit", type=int, default=8)
            if cmd == "search":
                q.add_argument(
                    "--expand",
                    action="store_true",
                    help="Send only query text to model for English expansion",
                )
        elif cmd == "bench":
            q.add_argument("--labels", type=Path, default=Path("benchmarks/symptoms.json"))
        else:
            issue = q.add_mutually_exclusive_group(required=True)
            issue.add_argument("--issue-file", type=Path)
            issue.add_argument("--text")
            issue.add_argument("--github-issue", metavar="OWNER/REPO#NUMBER")
            q.add_argument("--out", type=Path, required=True)
            q.add_argument("--sandbox", choices=["auto", "docker", "macos"], default="auto")
            q.add_argument("--rounds", type=int, default=3)
            q.add_argument("--max-tokens", type=int, default=90000)
            q.add_argument("--max-calls", type=int, default=12)
            q.add_argument("--probe", type=Path)
            q.add_argument("--model")
            q.add_argument("--local-dir", type=Path)
            q.add_argument("--no-git-mcp", action="store_true")
            q.add_argument(
                "--expect",
                action="append",
                default=[],
                help="File path for scoring only. May repeat.",
            )
            if cmd == "compare":
                q.add_argument("--repeats", type=int, default=3)
                q.add_argument("--oracle-dir", type=Path)
                q.add_argument("--number", type=int, choices=range(1, 8))
    q = new("report", "Build a self-contained offline trace explorer")
    q.add_argument("run", type=Path)
    q.add_argument("--out", type=Path, required=True)
    q = new("replay", "Check a saved patch with no model calls")
    q.add_argument("run", type=Path)
    q.add_argument("--repo", type=Path, default=Path("target_repo"))
    q.add_argument("--out", type=Path, required=True)
    q.add_argument("--sandbox", choices=["auto", "macos", "docker"], default="auto")
    q.add_argument("--number", type=int, choices=range(1, 8))
    q.add_argument("--oracle-dir", type=Path)
    new("doctor", "Check isolated test backend")
    q = new("check-trace", "Verify event chain and final digest")
    q.add_argument("run", type=Path)
    q = new("grade", "Isolated post-run evaluation, pass/fail only")
    q.add_argument("--repo", type=Path, required=True)
    q.add_argument("--oracle-dir", type=Path, required=True)
    q.add_argument("--number", type=int, choices=range(1, 8), required=True)
    q.add_argument("--sandbox", default="auto", choices=["auto", "macos", "docker"])
    q = new("stage", "Apply a reviewed patch to a new local clone preserving upstream history")
    for flag in ["--base", "--patch", "--out"]:
        q.add_argument(flag, type=Path, required=True)
    q = new("publish", "Preview or explicitly publish a reviewed draft PR on an owned fork")
    q.add_argument("--repo", type=Path, required=True)
    q.add_argument("--fork", required=True)
    q.add_argument("--base", default="main")
    q.add_argument("--number", type=int, required=True)
    q.add_argument("--confirm", action="store_true")
    return p


def run(a):
    from .tooling import sandbox_status, run_oracle

    if a.cmd == "report":
        from .viewer import render

        if a.out.exists():
            raise ValueError("Choose a new report path")
        render(a.run, a.out)
        return 0
    if a.cmd == "replay":
        from .replay import replay

        report = replay(a.repo, a.run, a.out, a.sandbox, a.oracle_dir, a.number)
        emit(report)
        return int(not report["passed"])
    if a.cmd == "doctor":
        result = sandbox_status()
        emit(result)
        return int(not result["available"])
    if a.cmd == "check-trace":
        digest = verify_trace(a.run / "trace.jsonl")
        if digest != json.loads((a.run / "result.json").read_text())["trace_sha256"]:
            raise ValueError("final digest mismatch")
        emit({"verified": True, "digest": digest})
        return 0
    if a.cmd == "grade":
        verdict = run_oracle(a.repo, a.oracle_dir, a.number, a.sandbox)
        emit(verdict)
        return int(not verdict["passed"])
    if a.cmd == "stage":
        from .workspace import stage

        emit({"commit": stage(a.base, a.patch, a.out)})
        return 0
    if a.cmd == "publish":
        from .publish import publish_pr

        emit(publish_pr(a.repo, a.number, fork=a.fork, base=a.base, confirm=a.confirm))
        return 0
    opts = dict(
        cache_dir=a.cache_dir, embeddings=a.embeddings, use_graph=not getattr(a, "no_graph", False)
    )
    if a.cmd == "bench":
        from .benchmark import benchmark

        emit(benchmark(a.repo, a.labels, **opts))
        return 0
    if a.cmd in ("search", "navigate"):
        engine = CodeIndex(a.repo, **opts)
        if a.cmd == "navigate":
            emit(
                {
                    "definitions": engine.definition(a.query),
                    "references": engine.references(a.query)[: a.limit],
                }
            )
        else:
            from .discovery import expand, fuse

            variants, usage = asyncio.run(expand(a.query)) if a.expand else ([], [])
            groups = [engine.search(q, limit=max(16, a.limit)) for q in [a.query, *variants]]
            if variants and not a.query.isascii():
                groups = groups[1:] + [groups[0][:3]]
            emit(
                dict(
                    graph=engine.graph_summary(),
                    variants=variants,
                    usage=usage,
                    hits=fuse(groups, a.limit),
                )
            )
        return 0
    from .crew import solve

    if a.github_issue:
        from .publish import fetch_issue

        fork, number = a.github_issue.rsplit("#", 1)
        issue = fetch_issue(fork, int(number))
    else:
        issue = a.text or a.issue_file.read_text(encoding="utf-8")
    opts.update(
        sandbox=a.sandbox,
        rounds=a.rounds,
        model_name=a.model,
        local_dir=a.local_dir,
        token_limit=a.max_tokens,
        calls=a.max_calls,
        probe=a.probe.read_text() if a.probe else None,
        expected_paths=a.expect,
        git_mcp=not a.no_git_mcp,
    )
    if a.cmd == "solve":
        info = asyncio.run(solve(a.repo, issue, a.out, **opts))
        emit(info)
        return int(not info["accepted"])
    from .experiments import compare

    if not (1 <= a.repeats <= 10) or bool(a.number) != bool(a.oracle_dir):
        raise ValueError("Use 1..10 repeats. Supply both --number and --oracle-dir to grade.")
    if a.out.resolve().is_relative_to(a.repo.resolve()):
        raise ValueError("Choose an output outside the repository")
    a.out.mkdir(parents=True, exist_ok=False)

    def trial(label, i):
        folder = f"{label}-{i}"
        options = dict(opts, use_graph=(label == "graph"))
        result = asyncio.run(solve(a.repo, issue, a.out / folder, **options))
        return dict(result, repo=folder + "/repo", trace=folder + "/trace.jsonl")

    def grade(result):
        return run_oracle(a.out / result["repo"], a.oracle_dir, a.number, a.sandbox)["passed"]

    result = compare(
        trial,
        configurations=("graph", "no-graph"),
        repeats=a.repeats,
        oracle=grade if a.oracle_dir else None,
    )
    save(a.out / "comparison.json", result)
    emit(result)
    return 0


def main():
    try:
        code = run(parser().parse_args())
    except (ValueError, OSError, RuntimeError) as e:
        print(f"prcrew: {e}", file=sys.stderr)
        code = 2
    raise SystemExit(code)
