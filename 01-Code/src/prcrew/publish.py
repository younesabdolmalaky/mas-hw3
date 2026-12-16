"""Opt-in publication of one reviewed commit to the signed-in user's own fork."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path, PurePosixPath

from .tooling.files import _text, allowed_part


def _validate(fork: str, issue_number: int, base: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9._-]*", fork):
        raise ValueError("expected a GitHub owner/repository pair")
    if type(issue_number) is not int or issue_number <= 0:
        raise ValueError("expected a positive issue number")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", base) or ".." in base:
        raise ValueError("supply a simple branch name such as main")


def _api(endpoint: str, payload: dict | None = None) -> dict:
    """Pass data on stdin, never in command-line arguments or local git remotes."""
    args = ["gh", "api", "--hostname", "github.com", endpoint]
    if payload is not None:
        args += ["--method", "POST", "--input", "-"]
    try:
        result = subprocess.run(
            args,
            input=json.dumps(payload) if payload is not None else "",
            text=True,
            capture_output=True,
            timeout=60,
            check=True,
            env={**os.environ, "GH_PROMPT_DISABLED": "1"},
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(
            f"gh API request to {endpoint} failed. Check gh auth and permissions."
        ) from None
    return json.loads(result.stdout)


def _verify_fork(fork: str) -> None:
    user = _api("user")
    repo = _api(f"repos/{fork}")
    if not (
        repo.get("fork") is True
        and repo.get("full_name", "").casefold() == fork.casefold()
        and user.get("id") is not None
        and repo.get("owner", {}).get("id") == user["id"]
        and repo.get("permissions", {}).get("push") is True
        and not repo.get("archived")
    ):
        raise ValueError("target must be a writable, personal fork owned by the current gh user")


def fetch_issue(fork: str, issue_number: int) -> str:
    """Fetch an issue as untrusted text. Leave interpretation to the guarded solver."""
    _validate(fork, issue_number, "main")
    _verify_fork(fork)
    issue = _api(f"repos/{fork}/issues/{issue_number}")
    if "pull_request" in issue or issue.get("number") != issue_number:
        raise ValueError("expected a GitHub issue, not a pull request")
    return f"# {issue['title']}\n\n{issue.get('body') or ''}\n"


def _read_commit(repo: Path) -> tuple[str, str, list[dict]]:
    """Read only the immutable HEAD delta. Never upload unrelated local history."""
    repo = Path(repo).resolve(strict=True)
    if not (repo / ".git").is_dir() or (repo / ".git").is_symlink():
        raise ValueError("specify the root of a trusted Git checkout")

    def git(*args: str) -> str:
        cmd = [
            "git",
            "--no-replace-objects",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ]
        env = {
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_OPTIONAL_LOCKS": "0",
        }
        result = subprocess.run(cmd, cwd=repo, timeout=30, env=env, capture_output=True)
        if result.returncode:
            raise ValueError("unable to inspect Git checkout")
        return result.stdout.decode("utf-8")

    if git("status", "--porcelain"):
        raise ValueError("review and commit changes in a clean checkout before publishing")
    lineage = git("rev-list", "--parents", "-n", "1", "HEAD").split()
    if len(lineage) != 2:
        raise ValueError("the fix must be a single non-merge commit above the base")
    head, parent = lineage
    entries = git("diff-tree", "--no-renames", "--raw", "--no-abbrev", "-r", "-z", parent, head)
    parts = entries.removesuffix("\0").split("\0")
    if not entries or len(parts) > 100 or len(parts) % 2:
        raise ValueError("expected a nonempty change affecting up to 50 files")
    tree = []
    size = 0
    for meta, path in zip(parts[::2], parts[1::2]):
        old, new, _, blob, action = meta.removeprefix(":").split()
        if not {old, new} <= {"100644", "100755", "000000"} or action not in "ADM":
            raise ValueError("only regular files can be published")
        if (
            any(not allowed_part(part) for part in PurePosixPath(path).parts)
            or not re.fullmatch(r"[\w /.-]+", path)
            or path.lower().endswith((".pem", ".key", ".env", ".p12", ".pfx"))
        ):
            raise ValueError("sensitive, hidden or unsupported file path in commit")
        item = {"path": path, "type": "blob", "mode": new if action != "D" else old}
        if action == "D":
            item["sha"] = None
        else:
            size += int(git("cat-file", "-s", blob))
            if size > 1_000_000:
                raise ValueError("review limit of 1 MB exceeded")
            item["content"] = _text(git("cat-file", "blob", blob).encode("utf-8"))
        tree.append(item)
    return head, parent, tree


def publish_pr(
    repo_dir: Path,
    issue_number: int,
    *,
    fork: str,
    base: str = "main",
    confirm: bool = False,
) -> dict:
    """Preview locally, or recreate the commit on a new fork branch and open a draft."""
    _validate(fork, issue_number, base)
    head, parent, tree = _read_commit(repo_dir)
    branch = f"prcrew/issue-{issue_number}-{head[:12]}"
    plan = {
        "fork": fork,
        "base": base,
        "branch": branch,
        "source_commit": head,
        "files": [item["path"] for item in tree],
        "published": False,
    }
    if confirm is not True:
        return plan

    _verify_fork(fork)
    repo = f"repos/{fork}"
    remote = _api(f"{repo}/branches/{base}")["commit"]
    if remote["sha"] != parent:
        raise ValueError("fix commit must sit directly above the fork's current base revision")
    title = f"Proposed fix for issue #{issue_number}"
    updated = _api(
        f"{repo}/git/trees", {"base_tree": remote["commit"]["tree"]["sha"], "tree": tree}
    )
    commit = _api(
        f"{repo}/git/commits",
        {
            "message": title,
            "parents": [parent],
            "tree": updated["sha"],
        },
    )
    # POST a fresh ref only. Never overwrite an existing branch or retry writes.
    try:
        _api(f"{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
        pr = _api(
            f"{repo}/pulls",
            {
                "title": title,
                "head": branch,
                "base": base,
                "draft": True,
                "body": f"Candidate for #{issue_number}. Review the diff and run tests before merging.",
            },
        )
    except RuntimeError as exc:
        raise RuntimeError(
            f"Check {fork} branch {branch} and open PRs before retrying. {exc}"
        ) from exc
    return {**plan, "published": True, "remote_commit": commit["sha"], "url": pr["html_url"]}
