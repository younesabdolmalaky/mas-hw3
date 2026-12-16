"""Measure localization independently from editing or oracle scores."""

import json
from pathlib import Path
from .retrieval import CodeIndex


def benchmark(repo, labels, **options):
    engine = CodeIndex(Path(repo), **options)
    rows = []
    for query, files, symbols in json.loads(Path(labels).read_text()):
        hits = engine.search(query, limit=30)
        paths = list(dict.fromkeys(h["path"] for h in hits))
        ranks = {
            name: next((i for i, p in enumerate(paths, 1) if p == "src/taskflow/" + name), None)
            for name in files
        }
        methods = {
            s: next((i for i, h in enumerate(hits, 1) if s in h["symbol"]), None) for s in symbols
        }
        rows.append(dict(query=query, files=ranks, symbols=methods, first_five=paths[:5]))
    f = [v for row in rows for v in row["files"].values()]
    m = [v for row in rows for v in row["symbols"].values()]

    def score(values, k):
        return sum(v is not None and v <= k for v in values)

    return dict(
        graph=engine.graph_summary(),
        files=len(f),
        file_hits_at_3=score(f, 3),
        file_hits_at_5=score(f, 5),
        symbols=len(m),
        symbol_hits_at_5=score(m, 5),
        details=rows,
    )
