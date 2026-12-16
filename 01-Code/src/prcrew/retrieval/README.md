# How a query reaches a source location

Create a snapshot with `CodeIndex(repo, cache_dir, embeddings="required")`. Keep the cache outside the checkout. Refresh the snapshot after edits. A change to a passage's path, signature, enclosing context or code invalidates its vector.

* `search(query, limit=8)` returns exact one-based source ranges, enclosing context, scores and evidence. Scores are relative to the query and do not represent probabilities.
* `definition(name)` and `references(name)` accept dotted names and unqualified suffixes. Use a fully qualified name to distinguish modules that declare the same leaf name.
* `graph_summary()` reports parse failures, definitions, references, graph status, actual embedding use, fallbacks and vector reuse.

## Local setup

From the project root, install the semantic extra and explicitly provision the pinned files in a directory outside the target. The download command verifies the two files before use. Search never downloads weights or imports the project.

```sh
python -m pip install -e '.[semantic]'
export PRCREW_EMBED_DIR="$PWD/.cache/jina-v2-code"
python -m prcrew.retrieval.download "$PRCREW_EMBED_DIR"
python -m pytest -q tests/test_retrieval.py
```

Use `embeddings="off"` for lexical search with graph propagation. The default `auto` falls back visibly if weights or optional packages are missing. Use `required` for experiments where a fallback would change the comparison. Set `use_graph=False` to disable propagation while retaining definition and reference lookup.

## Design and limits

1. Python AST definitions supply source-aligned passages. Classes expose their own fields and separate methods. A large function splits between complete statements with its signature carried along. One complex statement can exceed the soft limit. The encoder pools all windows of oversized inputs. This follows the structural motivation of [cAST](https://arxiv.org/abs/2506.15655). Invalid Python remains searchable as a plain-text fallback.
2. Static navigation follows [editor-style definitions and references](https://microsoft.github.io/language-server-protocol/). Explicit imports, aliases, constructors, typed parameters and common self fields connect callers to implementations. Dynamic dispatch, wildcard imports and runtime monkey-patching can leave unresolved or approximate edges. No external language server runs.
3. A fielded BM25 variant scores path, name and code separately. Dotted names, tracebacks and constant sections of error messages receive extra weight. For short natural-language requests, dense search gets a larger weight and up to four clause vectors preserve distinct intents. The [English-to-code Jina v2 model](https://huggingface.co/jinaai/jina-embeddings-v2-base-code) runs on CPU with verified ONNX weights. SQLite stores SHA-256 keys and vectors. The model is strongest on English prompts. Unicode lexical matches also work.
4. Inspired by [Aider's repository map](https://aider.chat/2023/10/22/repomap.html), a query-seeded walk promotes nearby callers, callees and related types. Relevant test calls and field overlap between workflow examples and implementation literals supply additional evidence. A diminishing per-file bonus favors a range of source locations.

The small symptom set is development data used to examine ranking choices. Its results measure localization on that project and do not estimate unseen performance or patch correctness.
