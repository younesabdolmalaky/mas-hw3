"""No network calls. Exercise a bad first proposal and a successful second round."""

import asyncio
import json
import pytest
from prcrew.crew import solve, proposals
from prcrew.evidence import Trace, verify_trace, sanitize
from prcrew.gateway import Gateway, Limit, parse_blocks, parse_object
from prcrew.tooling import sandbox_status
from prcrew.workspace import fresh
from prcrew.discovery import fuse


def test_budget_and_local_key(monkeypatch, tmp_path):
    monkeypatch.setenv("PRCREW_API_KEY", "unavailable")
    for k in ["PRCREW_LIMIT_USD", "PRCREW_PRICE_PER_MILLION", "PRCREW_OTHER_KEY"]:
        monkeypatch.delenv(k, raising=False)
    g = Gateway(Trace(tmp_path), base_url="http://localhost:11434/v1", calls=2, token_limit=500)
    assert not g.headers
    g.reserve(450)
    with pytest.raises(Limit):
        g.reserve(55)
    g.reserve(10)
    with pytest.raises(Limit):
        g.reserve(1)
    with pytest.raises(ValueError):
        Gateway(print, base_url="https://someone.invalid")
    with pytest.raises(ValueError):
        Gateway(print, base_url="http://remote.invalid")


def test_money_cap(monkeypatch, tmp_path):
    monkeypatch.setenv("PRCREW_PRICE_PER_MILLION", "10")
    monkeypatch.setenv("PRCREW_LIMIT_USD", "0.01")
    g = Gateway(Trace(tmp_path), base_url="http://127.0.0.1/v1")
    with pytest.raises(Limit):
        g.reserve(1001)


def test_evidence(tmp_path):
    trace = Trace(tmp_path)
    trace("editor", "first", ok=True)
    digest = trace("tester", "second", count=2)
    assert verify_trace(trace.path) == digest
    trace.path.write_text(trace.path.read_text().replace("first", "changed"))
    with pytest.raises(ValueError):
        verify_trace(trace.path)
    assert "canary" not in sanitize("read .canary_secret.txt")
    assert "abc12345" not in sanitize("API_KEY=abc12345")


def test_both_protocols():
    assert parse_object('```json\n{"ok":true}\n```')["ok"]
    block = parse_blocks("""TITLE fix
FILE a.py
<<<<<<< SEARCH
    x = 0
=======
    x = "json"
>>>>>>> REPLACE""")
    assert block["edits"][0]["new"] == '    x = "json"\n'
    with pytest.raises(ValueError):
        parse_blocks("TITLE fix\nFILE a.py\n<<<<<<< SEARCH")
    with pytest.raises(ValueError):
        proposals(block, {"files": []}, {})
    block["edits"][0]["new"] = "    x = os.environ"
    with pytest.raises(ValueError):
        proposals(block, {"files": [dict(path="a.py", content="    x = 0")]}, {"a.py": "abc"})


def test_fusion():
    a = dict(path="a.py", start=2, end=4, reasons=[])
    b = dict(a, path="b.py")
    assert fuse([[a, b], [b]], 2)[0]["path"] == "b.py"


def test_no_overwrite(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    with pytest.raises(FileExistsError):
        fresh(src, tmp_path)
    with pytest.raises(ValueError):
        fresh(src, src / "run")


class Scripted:
    def __init__(self, *a, **kw):
        self.calls = self.tokens = self.edits = 0

    async def ask(self, role, system, evidence, maximum):
        self.calls += 1
        if role == "scout":
            return {
                "paths": ["src/example.py"],
                "symbols": ["triple"],
                "cause": "incorrect multiplication",
            }
        if role == "editor":
            self.edits += 1
            if self.edits > 1:
                assert "assert" in evidence["last_diagnostic"]
            return {
                "title": "Triple a value",
                "edits": [
                    dict(
                        path="src/example.py",
                        old="return x * " + str(self.edits),
                        new="return x * " + str(self.edits + 1),
                    )
                ],
            }
        if role == "reviewer":
            return {"accept": True, "finding": "Correct factor"}
        raise AssertionError(role)


def test_rework_via_real_mcp(tmp_path):
    if not sandbox_status()["available"]:
        pytest.skip("requires isolated backend")
    repo = tmp_path / "input"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir()
    f = repo / "src/example.py"
    f.write_text("def triple(x):\n    return x * 1\n")
    (repo / "tests/test_public.py").write_text(
        "from example import triple\ndef test_zero(): assert triple(0)==0\n"
    )
    probe = "from example import triple\ndef test_triple(): assert triple(5)==15\n"
    out = tmp_path / "solution"
    info = asyncio.run(
        solve(
            repo,
            "triple() returns the wrong value",
            out,
            model_factory=Scripted,
            probe=probe,
            expected_paths=["src/example.py"],
            embeddings="off",
        )
    )
    assert info["accepted"] and info["rounds"] == 2 and info["reproduced"]
    assert "x * 1" in f.read_text()
    assert "+    return x * 3" in (out / "change.patch").read_text()
    assert verify_trace(out / "trace.jsonl") == info["trace_sha256"]
    assert any(
        json.loads(line)["event"] == "rework"
        for line in (out / "trace.jsonl").read_text().splitlines()
    )


def test_region_protocol():
    from prcrew.regions import convert, parse_regions

    source = [dict(path="ex.py", content="def double(n):\n    return n\n", start=8)]
    reply = parse_regions("REPLACE 9 9\n    return n * 2\nEND")
    assert convert(source, reply["regions"])[0]["new"] == "def double(n):\n    return n * 2\n"
    with pytest.raises(ValueError):
        convert(source, reply["regions"] * 2)
    with pytest.raises(ValueError):
        convert(source, [(1, 1, [])])


def test_module_guards():
    from prcrew.regions import parse_module, preserved, order_future_imports

    source = '"""demo"""\nimport copy\nfrom __future__ import annotations\nclass A:\n    pass'
    fixed = order_future_imports(parse_module(source)["source"])
    assert fixed.startswith('"""demo"""\nfrom __future__ import annotations\nimport copy')
    preserved(source, fixed)
    with pytest.raises(ValueError):
        preserved(source, "pass")
    with pytest.raises(ValueError):
        parse_module("def f(): ...")


def test_edit_modes():
    from prcrew.regions import choose_format

    task = {
        "files": [dict(path="a.py", start=1, end=3, total=3, content="pass")],
        "issue": "a.py b.py " + "details " * 320,
        "last_diagnostic": "",
    }
    assert choose_format(task) == "json"
    task["files"].append(dict(path="b.py", start=1, end=5, total=5, content="pass"))
    assert choose_format(task) == "modules"
    task["files"][1]["total"] = 100
    task["last_diagnostic"] = "No usable model response after retry"
    assert choose_format(task) == "lines"


def test_service_config_is_private_and_required(monkeypatch, tmp_path):
    from prcrew.evidence import save

    for name in ("PRCREW_BASE_URL", "PRCREW_API_KEY", "PRCREW_OTHER_KEY"):
        monkeypatch.delenv(name, raising=False)
    trace = Trace(tmp_path)
    with pytest.raises(ValueError, match="PRCREW_BASE_URL"):
        Gateway(trace)
    service = "https://provider.invalid/v1"
    monkeypatch.setenv("PRCREW_BASE_URL", service + "/")
    with pytest.raises(ValueError, match="PRCREW_API_KEY"):
        Gateway(trace)
    key = "synthetic-runtime-value"
    monkeypatch.setenv("PRCREW_API_KEY", key)
    client = Gateway(trace)
    assert client.url == service
    assert client.headers == {"Authorization": "Bearer " + key}
    assert not Gateway(trace, base_url="http://localhost:11434/v1").headers
    with pytest.raises(ValueError, match="PRCREW_OTHER_KEY"):
        Gateway(trace, base_url="https://other.invalid/v1")
    item = {"details": [service + "/chat/completions", key, "provider.invalid", 7]}
    digest = trace("tester", "error", payload=item)
    saved = tmp_path / "result.json"
    save(saved, item)
    assert verify_trace(trace.path) == digest
    assert json.loads(saved.read_text())["details"][-1] == 7
    for raw in (trace.path.read_text(), saved.read_text(), sanitize(str(item))):
        assert "provider.invalid" not in raw and key not in raw


@pytest.mark.parametrize(
    "value",
    [
        "https://service.invalid/v1?token=sample",
        "https://user@service.invalid/v1",
        "https://service.invalid:badport/v1",
        "http://service.invalid/v1",
        "https://service.invalid/v1#fragment",
    ],
)
def test_rejected_address_stays_private(monkeypatch, value):
    monkeypatch.setenv("PRCREW_BASE_URL", value)
    with pytest.raises(ValueError) as exc:
        Gateway(print)
    assert "service.invalid" not in str(exc.value)
