"""Supervisor with role-specific, short-lived model contexts and a finite repair loop."""

import ast
import os
from . import regions
import re
from pathlib import Path
from . import prompts
from .context import locate, assemble
from .evidence import INJECTION, SECRET, sanitize, save, Trace
from .gateway import Gateway, Limit
from .workspace import fresh, git
from .tooling import ToolClient, ToolError


def proposals(answer, context, hashes):
    allowed = {row["path"] for row in context["files"]}
    batch = answer.get("edits", [])
    if not isinstance(batch, list) or not 1 <= len(batch) <= 24:
        raise ValueError("expected a nonempty edits array of at most 24 changes")
    changes = []
    for edit in batch:
        if not isinstance(edit, dict) or not all(
            isinstance(edit.get(k), str) for k in ("path", "old", "new")
        ):
            raise ValueError("each edit must have path, old and new strings")
        name, old, new = edit["path"], edit["old"], edit["new"]
        if (
            name not in allowed
            or not old.strip()
            or len(new) > 16000
            or INJECTION.search(new)
            or SECRET.search(new)
        ):
            raise ValueError("edit blocked by source or content policy")
        if not any(
            s["path"] == name and old.rstrip("\n") in s["content"] for s in context["files"]
        ):
            raise ValueError(f"Copy exact old source from {name}, including whitespace")
        if re.search(
            r"(?i)\b(?:eval|exec|__import__|os\.system|os\.popen|subprocess\.\w+)\s*\(|os\.environ|\b(?:socket|requests|httpx|urllib)\.",
            new,
        ):
            raise ValueError("unsafe new runtime operation")
        changes.append(dict(path=name, old=old, new=new, sha256=hashes[name]))
    return changes


def diagnostic(result):
    return sanitize(result["output"])[-2500:]


async def run_checks(tools, trace, stage, test=None):
    r = await tools.call("run_tests", regression_test=test)
    trace(
        "tester",
        stage,
        **{k: r.get(k) for k in ("passed", "sandbox", "counts", "duration_s", "returncode")},
        diagnostic=diagnostic(r)[-600:] if not r["passed"] else "",
    )
    return r


async def reproduce(tools, model, trace, issue, plan, context, hits, out, provided):
    if provided:
        test = provided
    else:
        examples = [sanitize(h["snippet"])[:1200] for h in hits if "test_" in h["path"]][:2]
        try:
            response = await model.ask(
                "tester",
                prompts.TESTER,
                dict(issue=issue, plan=plan, files=context["files"][:3], public_tests=examples),
                1100,
            )
        except ValueError:
            trace(
                "tester",
                "invalid_reproducer",
                reason="no valid JSON; require independent evaluation",
            )
            return None
        test = str(response.get("test", ""))
    try:
        tree = ast.parse(test)
        if not any(
            isinstance(f, ast.FunctionDef) and f.name.startswith("test_") for f in tree.body
        ):
            raise ValueError("no pytest function")
        if (
            not any(isinstance(f, ast.Assert) for f in ast.walk(tree))
            or INJECTION.search(test)
            or SECRET.search(test)
        ):
            raise ValueError("unusable test")
    except (SyntaxError, ValueError):
        trace("tester", "invalid_reproducer")
        return None
    (out / "reproducer.py").write_text(test, encoding="utf-8")
    result = await run_checks(tools, trace, "reproduce", test)
    if (
        result["returncode"] == 1
        and result["counts"].get("failed")
        and re.search(r"AssertionError|assert |DID NOT RAISE", result["output"])
    ):
        return test
    trace("tester", "unconfirmed_reproducer", reason="no assertion failure on baseline")
    return None


async def solve(
    repo,
    issue,
    out,
    *,
    sandbox="auto",
    rounds=3,
    probe=None,
    embeddings="auto",
    use_graph=True,
    local_dir=None,
    cache_dir=None,
    token_limit=90000,
    calls=12,
    model_factory=Gateway,
    model_name=None,
    git_mcp=True,
    expected_paths=(),
):
    if not issue.strip() or len(issue) > 24000 or not 1 <= rounds <= 6:
        raise ValueError("Expected a 1..24000 character issue and 1..6 rounds")
    out = Path(out).resolve()
    target = fresh(repo, out)
    trace = Trace(out)
    result = dict(
        located=False,
        valid_patch=False,
        public_passed=False,
        oracle_passed=None,
        reproduced=False,
        accepted=False,
        trace="trace.jsonl",
        repo="repo",
        status="incomplete",
        rounds=0,
        paths=[],
    )
    model = model_factory(trace, token_limit=token_limit, calls=calls, model=model_name)
    trace(
        "supervisor",
        "start",
        issue=sanitize(issue.strip().splitlines()[0])[:160],
        graph=use_graph,
        embeddings=embeddings,
        rounds=rounds,
        sandbox=sandbox,
    )
    issue = sanitize(issue.strip())
    try:
        async with ToolClient(
            target,
            sandbox=sandbox,
            cache_dir=cache_dir,
            index_options=dict(use_graph=use_graph, embeddings=embeddings),
            trace=lambda row: trace("tools", "mcp", **row),
        ) as tools:
            baseline = await run_checks(tools, trace, "baseline")
            if baseline["returncode"] not in (0, 1):
                raise RuntimeError("Baseline tests unavailable. Verify dependencies and isolation.")
            plan, hits, refs = await locate(tools, model, trace, issue, local_dir)
            result["candidates"] = plan["paths"]
            result["located"] = bool(plan["paths"]) and set(expected_paths).issubset(plan["paths"])
            result["location_check"] = "labeled" if expected_paths else "candidate_only"
            context, hashes = await assemble(tools, trace, plan, hits, refs)
            test = await reproduce(tools, model, trace, issue, plan, context, hits, out, probe)
            result["reproduced"] = bool(test)
            if probe and not test:
                raise RuntimeError("Supplied regression did not reproduce on baseline")
            feedback = ""
            for turn in range(1, rounds + 1):
                result["rounds"] = turn
                if turn > 1:
                    context, hashes = await assemble(tools, trace, plan, hits, refs)
                task = dict(
                    issue=issue, plan=plan, **context, reproducer=test, last_diagnostic=feedback
                )
                try:
                    mode = regions.choose_format(task, os.getenv("PRCREW_PATCH_FORMAT", "auto"))
                    trace("supervisor", "edit_mode", mode=mode, turn=turn)
                    if mode == "modules":
                        patch = await regions.modules(model, task, trace)
                    elif mode == "lines":
                        patch = await regions.propose(model, task, trace)
                    else:
                        patch = await model.ask("editor", prompts.EDITOR, task, 3800)
                    edits = proposals(patch, context, hashes)
                    change = await tools.call("edit_code", edits=edits)
                except (ToolError, ValueError) as error:
                    feedback = sanitize(str(error))[:900]
                    trace("supervisor", "rejected_edit", turn=turn, reason=feedback)
                    continue
                (out / "candidate.patch").write_text(change["diff"], encoding="utf-8")
                result["paths"] = sorted(set(result["paths"] + change["paths"]))
                trace("editor", "applied", turn=turn, files=change["paths"], edits=len(edits))
                result["valid_patch"] = bool(change["diff"])
                result["public_passed"] = False
                if not result["valid_patch"]:
                    feedback = "No net difference. Produce a change that fixes the behavior."
                    continue
                public = await run_checks(tools, trace, "public")
                result["public_passed"] = public["passed"]
                checked = (
                    await run_checks(tools, trace, "regression", test)
                    if test and public["passed"]
                    else public
                )
                if not checked["passed"]:
                    feedback = diagnostic(checked)
                    trace("supervisor", "rework", turn=turn, trigger="pytest")
                    continue
                review = await model.ask(
                    "reviewer",
                    prompts.REVIEW,
                    dict(
                        issue=issue,
                        diff=sanitize(change["diff"])[:18000],
                        public=public["counts"],
                        reproducer=test,
                        passed=checked["passed"],
                    ),
                    800,
                )
                feedback = sanitize(str(review.get("finding", "")))[:800]
                trace("reviewer", "review", accept=review.get("accept") is True, finding=feedback)
                if review.get("accept") is not True:
                    trace("supervisor", "rework", turn=turn, trigger="review")
                    continue
                result.update(
                    accepted=True,
                    status="verified" if test else "public_only",
                    title=(
                        sanitize(str(patch.get("title") or "")).strip() or "Repair reported issue"
                    ).splitlines()[0][:100],
                )
                break
            if git_mcp:
                status = await tools.git_status()
                trace("reviewer", "git_status", characters=len(status))
            diff = (await tools.call("git_diff"))["diff"]
            if result["accepted"] and diff:
                git(target, "add", "--update")
                git(target, "commit", "-qm", result["title"])
                result["commit"] = git(target, "rev-parse", "HEAD")
                (out / "change.patch").write_text(diff, encoding="utf-8")
                (out / "PR.md").write_text(
                    "# "
                    + result["title"]
                    + "\n\n"
                    + plan["cause"]
                    + "\n\n"
                    + "Review: "
                    + feedback
                    + "\n\nVerification: "
                    + result["status"]
                    + "\n",
                    encoding="utf-8",
                )
            elif diff:
                (out / "unverified.patch").write_text(diff, encoding="utf-8")
    except (Limit, ToolError, ValueError, RuntimeError) as error:
        result.update(status="blocked", accepted=False, error=sanitize(str(error))[:400])
        trace("supervisor", "blocked", reason=result["error"])
    finally:
        result.update(tokens=model.tokens, calls=model.calls)
        result["trace_sha256"] = trace("supervisor", "finish", **result)
        save(out / "result.json", result)
    return result
