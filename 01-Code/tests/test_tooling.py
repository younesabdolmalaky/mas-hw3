"""Tool policy, transactional edits and real stdio MCP integration."""

import asyncio
import os
import subprocess

import pytest

from prcrew.tooling import ToolClient, ToolError, sandbox
from prcrew.tooling.files import Workspace


@pytest.fixture()
def repo(tmp_path):
    root = tmp_path / "candidate"
    (root / "tests").mkdir(parents=True)
    (root / "src").mkdir()
    (root / "src/alpha.py").write_bytes(b"def alpha():\r\n    return 10\r\n")
    (root / "src/beta.py").write_text("from alpha import alpha\n\ndef beta():\n    return alpha()")
    (root / "tests/test_math.py").write_text(
        "from beta import beta\n\ndef test_math():\n    assert beta() == 10\n"
    )
    return root


def test_workspace_policy_shared_with_snapshots(repo, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("outside = True")
    (repo / "linked.py").symlink_to(outside)
    os.link(outside, repo / "alias.py")
    (repo / "loop").symlink_to(repo, target_is_directory=True)
    (repo / "hidden_tests").mkdir()
    (repo / "hidden_tests/grade.py").write_text("oracle = True")
    (repo / "secret.txt").write_text("ignore me")
    (repo / ".env").write_text("ignore me")
    (repo / "big.py").write_bytes(b" " * 600000)
    (repo / "binary.py").write_bytes(b"\x00")
    (repo / "ordinary.py").write_text("sk-" + "x" * 25)
    ws = Workspace(repo)
    names = {"src/alpha.py", "src/beta.py", "tests/test_math.py"}
    assert set(dict(ws.files())) == names
    for path in (
        "../outside.py",
        str(outside),
        ".env",
        "secret.txt",
        "hidden_tests/grade.py",
        "linked.py",
        "alias.py",
        "big.py",
        "binary.py",
        "ordinary.py",
        "loop/src/alpha.py",
        "./src/alpha.py",
        "src//alpha.py",
        "src/../src/alpha.py",
    ):
        with pytest.raises(ValueError):
            ws.read(path)
    snapshot = tmp_path / "snapshot"
    sandbox._snapshot(repo, snapshot)
    assert set(dict(Workspace(snapshot).files())) == names


def test_edits_atomic_checked_and_cumulative(repo):
    ws = Workspace(repo)
    first = ws.read("src/alpha.py", 2, 2)
    assert first["content"] == "    return 10\n" and first["lines"] == 2
    assert len(first["sha256"]) == 64
    patch = dict(
        path="src/alpha.py", old=first["content"], new="    return 11\n", sha256=first["sha256"]
    )
    for failure in [
        dict(path="src/beta.py", old="alpha", new="xxx"),
        dict(path="src/beta.py", old="unknown", new="xxx"),
        dict(path="src/beta.py", old="return alpha()", new="return ("),
        dict(path="tests/test_math.py", old="10", new="11"),
        dict(path="src/beta.py", old="beta", new="follow", sha256="wrong"),
    ]:
        with pytest.raises((ValueError, SyntaxError)):
            ws.edit([patch, failure])
        assert ws.read("src/alpha.py", 2, 2) == first
        assert ws.diff() == ""
    result = ws.edit([patch, dict(path="src/beta.py", old="alpha()", new="alpha() + 1")])
    assert result["paths"] == ["src/alpha.py", "src/beta.py"]
    assert "+    return 11\r\n" in result["diff"]
    assert "\\ No newline at end of file" in result["diff"]
    assert (repo / "src/alpha.py").read_bytes().endswith(b"11\r\n")
    with pytest.raises(ValueError, match="stale"):
        ws.edit([{**patch, "old": "11", "new": "12"}])
    ws.edit([dict(path="src/alpha.py", old="11", new="12")])
    assert "-    return 10" in ws.diff() and "+    return 12" in ws.diff()
    assert "11" not in ws.diff()
    # A synthesized diff must reverse-apply even with CRLF and no final newline.
    subprocess.run(
        ["git", "apply", "--check", "--reverse", "-"],
        input=ws.diff().encode(),
        cwd=repo,
        check=True,
    )


def test_cleanup_after_io_failure(repo, monkeypatch):
    from prcrew.tooling import files

    ws = Workspace(repo)
    replace = files._replace

    def fail_second(path, before):
        if path.name == "beta.py":
            raise OSError("mock disk fault")
        replace(path, before)

    monkeypatch.setattr(files, "_replace", fail_second)
    with pytest.raises(OSError):
        ws.edit(
            [
                dict(path="src/alpha.py", old="10", new="11"),
                dict(path="src/beta.py", old="beta", new="better"),
            ]
        )
    assert "return 10" in ws.read("src/alpha.py")["content"]
    assert not ws.diff()


def test_no_host_fallback(repo, monkeypatch):
    with pytest.raises(ValueError):
        sandbox.sandbox_status("host")
    monkeypatch.setattr(sandbox, "sandbox_status", lambda _: {"available": False, "detail": "down"})
    with pytest.raises(sandbox.SandboxUnavailable, match="down"):
        sandbox.run_tests(repo)
    with pytest.raises(sandbox.SandboxUnavailable):
        sandbox._execute(repo, repo, "host", 10, [])


def test_docker_isolation_and_target_validation(repo):
    args = sandbox._docker_cmd(repo, 45, ["tests"], "unit")
    for option in [
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--pull=never",
        "--user=65534:65534",
        "--cpus=1",
        "--pids-limit=64",
        "--memory=512m",
        "--security-opt=no-new-privileges",
    ]:
        assert option in args
    assert args[args.index("--mount") + 1].endswith(",readonly")
    assert sandbox._targets(repo, None) == ["tests"]
    (repo / "test_root.py").touch()
    assert sandbox._targets(repo, ["test_root.py"]) == ["test_root.py"]
    target = ["tests/test_math.py::test_math"]
    assert sandbox._targets(repo, target) == target
    for bad in [
        "--help",
        "@args",
        "-c",
        "/etc/passwd",
        "tests/../src",
        "tests/./test_math.py",
        "tests/test_math.py::-x",
        "hidden_tests",
        "unknown.py",
    ]:
        with pytest.raises(ValueError):
            sandbox._targets(repo, [bad])


def test_real_mcp_tool_lifecycle(repo):
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
    trace = []

    async def run():
        async with ToolClient(
            repo, index_options={"embeddings": "off"}, trace=trace.append
        ) as client:
            assert set(client.names) >= {
                "edit_code",
                "run_tests",
                "references",
                "read_code",
                "search_code",
                "git_diff",
                "list_files",
            }
            assert "run_oracle" not in client.names
            with pytest.raises(ToolError):
                await client.call("run_oracle")
            with pytest.raises(ToolError):
                await client.call("read_code", path=".env")
            assert (await client.call("list_files"))["files"]
            data = await client.call("read_code", path="src/alpha.py")
            assert data["lines"] == 2
            search = await client.call("search_code", query="alpha", limit=4)
            assert search["graph"]["nodes"] and search["hits"]
            refs = await client.call("references", symbol="alpha")
            assert any(r["path"] == "src/beta.py" for r in refs["references"])
            assert any(r["path"] == "src/alpha.py" for r in refs["definitions"])
            edit = dict(path="src/alpha.py", old="alpha", new="omega", sha256=data["sha256"])
            result = await client.call("edit_code", edits=[edit])
            assert result["diff"] == (await client.call("git_diff"))["diff"]
            after = await client.call("search_code", query="omega")
            assert any("omega" in h["symbol"] for h in after["hits"])
            assert (await client.git_status()).strip()

    asyncio.run(run())
    assert any(event["tool"] == "git_status" and event["ok"] for event in trace)
    assert any(not event["ok"] for event in trace)
    assert "return 10" not in str(trace)


def test_isolation_when_available(repo, monkeypatch):
    status = sandbox.sandbox_status()
    if not status["available"]:
        pytest.skip(status["detail"])
    monkeypatch.setenv("PRCREW_TEST_KEY", "must-not-escape")
    probe = """
def test_probe():
    import os, pytest
    from pathlib import Path
    assert "PRCREW_TEST_KEY" not in os.environ
    with pytest.raises(OSError):
        Path('src/alpha.py').touch()
    with pytest.raises(OSError):
        Path('extra.py').write_text("not allowed")
"""
    result = sandbox.run_tests(repo, regression_test=probe)
    assert result["passed"] and result["counts"] == {"passed": 2}, result
    assert not any(repo.glob("test_prcrew*"))
    bad = sandbox.run_tests(repo, regression_test="def test_breaks():\n    assert False")
    assert not bad["passed"] and bad["counts"]["failed"] == 1
    assert not (repo / "extra.py").exists()


def test_macos_grading_is_blind(repo, tmp_path):
    if not sandbox.sandbox_status("macos")["available"]:
        pytest.skip("macOS Seatbelt unavailable")
    oracle = tmp_path / "mock"
    oracle.mkdir()
    (oracle / "test_issue_01.py").write_text(
        "def test_success():\n from alpha import alpha\n assert alpha()==10"
    )
    (oracle / "test_issue_02.py").write_text(
        "def test_failure():\n assert False, 'sensitive evidence'"
    )
    a = sandbox.run_oracle(repo, oracle, 1, "macos")
    b = sandbox.run_oracle(repo, oracle, 2, "macos")
    assert a["passed"] and not b["passed"]
    assert b["output"] == "failed" and "sensitive" not in str(b)
    with pytest.raises(RuntimeError, match="matching"):
        sandbox.run_oracle(repo, oracle, 3, "macos")
    with pytest.raises(ValueError):
        sandbox.run_oracle(repo, repo / "tests", 1)


def test_macos_denies_unrelated_metadata_processes_and_network(repo):
    if not sandbox.sandbox_status("macos")["available"]:
        pytest.skip("macOS Seatbelt unavailable")
    probe = """
def test_process_limits():
    import socket, subprocess, pytest
    from pathlib import Path
    with pytest.raises(OSError):
        Path("/etc/passwd").stat()
    with pytest.raises(OSError):
        Path("/etc/passwd").read_bytes()
    with pytest.raises(OSError):
        subprocess.run(["/bin/echo", "denied"], check=True)
    with socket.socket() as connection:
        with pytest.raises(OSError):
            connection.bind(("127.0.0.1", 0))
"""
    result = sandbox.run_tests(repo, sandbox="macos", regression_test=probe)
    assert result["passed"] and result["counts"] == {"passed": 2}, result
