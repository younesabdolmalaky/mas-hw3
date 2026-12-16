"""Search contract and regression tests. No target code is ever imported."""

import os
from pathlib import Path

import pytest

from prcrew.retrieval import CodeIndex
from prcrew.retrieval.download import verify


def write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_code_boundaries_and_decorator(tmp_path):
    source = """class Logger:
    # Retain the header a reader needs
    @staticmethod
    async def post(message):
        if message:
            return await handle(message)
        return None

    def flush(self):
        return []
"""
    write(tmp_path, "log.py", source)
    idx = CodeIndex(tmp_path, embeddings="off")
    hit = idx.search("Logger.post")[0]
    assert (hit["symbol"], hit["start"], hit["end"]) == ("Logger.post", 2, 7)
    assert hit["snippet"] == "\n".join(source.splitlines()[1:7])
    assert hit["context"] == "class Logger:"
    assert "flush" not in hit["snippet"]


def test_large_definition_keeps_atomic_statements(tmp_path):
    code = """def calculate_products(input_rows):
    products = [
        amount * quantity
        for amount, quantity in input_rows
    ]
    while len(products) > 50:
        products.pop()
    return sum(products)
"""
    write(tmp_path, "main.py", code)
    idx = CodeIndex(tmp_path, embeddings="off", max_chars=70)
    assert len(idx.chunks) > 1
    assert [c.symbol for c in idx.chunks] == ["calculate_products"] * len(idx.chunks)
    assert "\n".join(c.snippet for c in idx.chunks) == code.rstrip()
    assert all(c.context.startswith("def calculate") for c in idx.chunks[1:])
    assert any("products = [" in c.snippet and "]" in c.snippet for c in idx.chunks)
    assert any("while len" in c.snippet and "products.pop()" in c.snippet for c in idx.chunks)


def test_aliases_references_and_disambiguation(tmp_path):
    write(tmp_path, "src/pkg/__init__.py", "from .cart import Store\n")
    write(tmp_path, "src/pkg/cart.py", "class Store:\n    def load(self): return 1\n")
    write(tmp_path, "src/pkg/unrelated.py", "class Store:\n    def load(self): return 2\n")
    write(
        tmp_path,
        "src/pkg/run.py",
        """from . import Store as Vault
from .cart import Store as Cart

class Client(Cart):
    def __init__(self, source: Vault):
        self.source = source

    def fetch(self):
        return self.source.load()

def process():
    alt = Cart()
    return alt.load()

def unrelated(obj):
    return obj.load()
""",
    )
    idx = CodeIndex(tmp_path, embeddings="off")
    calls = [r for r in idx.references("pkg.cart.Store.load") if r["kind"] == "call"]
    assert [(r["symbol"], r["line"]) for r in calls] == [("Client.fetch", 9), ("process", 13)]
    assert not idx.references("pkg.unrelated.Store.load")
    assert len(idx.definition("Store.load")) == 2
    assert any(edge["kind"] == "inherits" for edge in idx.references("pkg.cart.Store"))
    assert idx.graph_summary()["edge_types"]["call"] >= 3


def test_graph_expands_to_callers(tmp_path):
    write(tmp_path, "lib.py", "def normalize(value):\n    return value.strip()\n")
    write(
        tmp_path,
        "client.py",
        "from lib import normalize as trim\n\ndef checkout(t):\n    return trim(t)\n",
    )
    off = CodeIndex(tmp_path, embeddings="off", use_graph=False)
    on = CodeIndex(tmp_path, embeddings="off")
    assert all(h["symbol"] != "checkout" for h in off.search("normalize"))
    checkout = next(h for h in on.search("normalize") if h["symbol"] == "checkout")
    assert any("inverse-call" in reason for reason in checkout["reasons"])


def test_traceback_exception_and_syntax_error_fallback(tmp_path):
    write(
        tmp_path,
        "core.py",
        """def parse(name):
    raise ValueError(f"Unknown entity name '{name}'")

def decode():
    pass
""",
    )
    write(tmp_path, "bad.py", "def broken_yaml(:\n")
    idx = CodeIndex(tmp_path, embeddings="off")
    hit = idx.search("Unknown entity name 'foobar'")[0]
    assert hit["symbol"] == "parse" and "exception text" in hit["reasons"]
    assert idx.search('File "/project/core.py", line 5, in object')[0]["symbol"] == "decode"
    assert idx.search("core.py:5")[0]["symbol"] == "decode"
    assert idx.search("broken_yaml")[0]["kind"] == "unparsed"
    assert idx.graph_summary()["parse_errors"] == ["bad.py"]


def test_ignores_secrets_symlinks_grader_and_nontext(tmp_path):
    root = tmp_path / "project"
    for rel in [
        "hidden_tests/example.py",
        ".env.py",
        "secret.py",
        "a/.canary.md",
        ".git/config.py",
        "private/bad.md",
        "ai_chats.md",
        "token.py",
    ]:
        write(root, rel, "forbidden_marker = True")
    hidden = write(tmp_path, "external.py", "forbidden_marker = True")
    (root / "linked.py").symlink_to(hidden)
    (root / "hardlink.py").hardlink_to(hidden)
    (root / "bad.py").write_bytes(b"\x00forbidden_marker")
    write(root, "entry.py", 'raise AssertionError("never import the target")')
    idx = CodeIndex(root, embeddings="off")
    assert idx.graph_summary()["files"] == 1
    assert idx.search("forbidden_marker") == []


def test_public_docs_and_workflow_are_searchable(tmp_path):
    write(tmp_path, "docs/setup.md", "# Setup\n\nUse the spectrogram cache.\n")
    write(tmp_path, "checks/audit.tfw", "workflow: audit\ntask ship:\n  command: sign\n")
    write(tmp_path, "tests/test_entry.py", "def test_payment_rules(): pass")
    idx = CodeIndex(tmp_path, embeddings="off")
    assert idx.search("spectrogram")[0]["kind"] == "document"
    assert idx.search("audit.tfw")[0]["kind"] == "workflow"
    assert idx.search("test_payment_rules")[0]["path"] == "tests/test_entry.py"


def test_missing_model_is_visible_and_optional(tmp_path):
    write(tmp_path, "a.py", "def multiply(x, y): return x*y")
    absent = tmp_path / "absent"
    idx = CodeIndex(tmp_path, model_dir=absent)
    assert idx.search("multiply")[0]["symbol"] == "multiply"
    assert not idx.graph_summary()["embeddings_active"]
    assert idx.graph_summary()["fallback"]
    with pytest.raises(FileNotFoundError):
        CodeIndex(tmp_path, model_dir=absent, embeddings="required")
    with pytest.raises(ValueError, match="SHA-256"):
        verify(write(tmp_path, "model.onnx", "x"), 1, "abc")


def test_real_local_embeddings_and_incremental_cache(tmp_path):
    if not os.environ.get("PRCREW_EMBED_DIR"):
        pytest.skip("Install the pinned ONNX files to exercise real CPU inference")
    repo, cache = tmp_path / "source", tmp_path / "cache"
    write(repo, "a.py", "def plus(x, y): return x + y")
    write(repo, "b.py", "def lower(s): return s.lower()")
    initial = CodeIndex(repo, cache, embeddings="required")
    assert initial.graph_summary()["embedding_stats"]["computed"] == 2
    results = initial.search("add two numbers")
    assert results[0]["symbol"] == "plus"
    assert any("cosine" in r for r in results[0]["reasons"])
    write(repo, "a.py", "def plus(x, y): return y + x")
    new = CodeIndex(repo, cache, embeddings="required")
    stats = new.graph_summary()["embedding_stats"]
    assert (stats["computed"], stats["cache_hits"]) == (1, 1)
    assert b"def plus" not in Path(cache, "embeddings.sqlite3").read_bytes()


def test_fixture_fields_lead_to_code_but_comment_names_do_not(tmp_path):
    write(
        tmp_path,
        "sample.tfw",
        "workflow: dispatch\ntask alpha:\n  command: spectral_evidence\n# x: y\n",
    )
    write(
        tmp_path,
        "format.py",
        '''def decode(line):
    """Read .tfw syntax."""
    return line.startswith("workflow:") or line.startswith("task ")

def unrelated(line):
    """Read .tfw syntax."""
    return line.startswith("x:") or line.startswith("y:")
''',
    )
    idx = CodeIndex(tmp_path, embeddings="off")
    hits = idx.search("spectral_evidence")
    assert any(
        h["symbol"] == "decode" and "format fields in sample.tfw" in h["reasons"] for h in hits
    )
    assert all(h["symbol"] != "unrelated" for h in hits)


def test_search_empty_and_unicode(tmp_path):
    idx = CodeIndex(tmp_path, embeddings="off")
    assert idx.search("a") == []
    write(
        tmp_path,
        "billing.py",
        'def حساب(مبلغ):\n    """محاسبه هزینه ماهانه"""\n    return مبلغ * 12\n',
    )
    idx = CodeIndex(tmp_path, embeddings="off")
    assert idx.search("هزینه ماهانه")[0]["symbol"] == "حساب"
    assert not idx.search("هزینه", limit=0)
    assert not idx.search("   ")
