"""Verify that the offline report preserves evidence and isolates untrusted text."""

import base64
import hashlib
import json
import re

import pytest

from prcrew.evidence import Trace
from prcrew.viewer import render


def payload(html):
    return json.loads(
        html.split('type="application/json">', maxsplit=1)[1].split("</script>", maxsplit=1)[0]
    )


def test_offline_csp_and_arbitrary_evidence(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    trace = Trace(run)
    attack = '</script><img src="x" onerror="alert(1)">'
    trace("supervisor", "start", issue=attack, authorization="private-value")
    trace(
        "scout",
        "retrieval",
        graph={"nodes": 19},
        hits=[{"symbol": "x", "path": "src/x.py", "score": 3.5}],
    )
    digest = trace("supervisor", "finish", accepted=True, paths=["src/x.py"])
    (run / "change.patch").write_text("+++ b/src/x.py\n+<script>alert(1)</script>\n+sk-" + "x" * 36)
    (run / "evaluation.json").write_text('{"passed":false}')
    result = render(run, tmp_path / "report.html")
    html = result.read_text()
    assert attack not in html and "private-value" not in html and "x" * 36 not in html
    assert "<script>alert" not in html and "innerHTML" not in html and "fetch(" not in html
    assert 'lang="fa" dir="rtl"' in html and "connect-src 'none'" in html
    code = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    integrity = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
    assert "script-src 'sha256-" + integrity + "'" in html
    [record] = payload(html)
    assert record["chain"] and record["digest"] == digest
    assert record["events"][0]["data"]["issue"] == attack
    assert record["result"]["accepted"] is True
    assert record["evaluation"]["passed"] is False
    assert record["events"][1]["data"]["graph"]["nodes"] == 19
    with pytest.raises(FileExistsError):
        render(run, result)


def test_multiple_runs_broken_chain_and_symlink_boundary(tmp_path):
    tree = tmp_path / "runs"
    tree.mkdir()
    for name in ("issue-02", "issue-01", "repo", "hidden_tests", ".git"):
        folder = tree / name
        folder.mkdir()
        Trace(folder)("supervisor", "start", issue=name)
    (tree / "issue-01/result.json").write_text('{"status":"blocked"}')
    (tree / "issue-02/evaluation.json").write_text('{"incomplete"')
    (tree / "issue-01/change.patch").symlink_to(tree / "issue-02/trace.jsonl")
    (tree / "outside").symlink_to(tree / "issue-01", target_is_directory=True)
    with (tree / "issue-02/trace.jsonl").open("a") as f:
        f.write('{"id":2,"prev":"wrong","data":{}}\n{')
    data = payload(render(tree, tmp_path / "report.html").read_text())
    assert [r["name"] for r in data] == ["issue-01", "issue-02"]
    assert data[0]["patch"] == "" and data[0]["result"]["status"] == "blocked"
    assert data[0]["chain"] and not data[1]["chain"]
    assert len(data[1]["warnings"]) == 2


def test_missing_trace_does_not_create_report(tmp_path):
    with pytest.raises(ValueError, match="trace.jsonl"):
        render(tmp_path, tmp_path / "report.html")
    assert not (tmp_path / "report.html").exists()
