"""Query expansion, source navigation and bounded context assembly."""

import re
from pathlib import Path
from . import prompts
from .evidence import sanitize, INJECTION


def strings(obj, key, n):
    v = obj.get(key)
    return (
        [sanitize(i)[:300] for i in v if isinstance(i, str) and i.strip()][:n]
        if isinstance(v, list)
        else []
    )


def prod(path):
    return path.endswith(".py") and not re.search(r"(^|/)(?:tests?/|test_|conftest\.)", path)


def unique(items):
    return list(dict.fromkeys(items))


def excerpt(h):
    return {
        k: v for k, v in h.items() if k in ("path", "start", "end", "symbol", "score", "reasons")
    }


async def locate(tools, model, trace, issue, local_dir=None):
    inventory = (await tools.call("list_files"))["files"]
    paths = set(inventory)
    links = unique(re.findall(r"[\w/.-]+\.(?:tfw|py|md)\b", issue))
    linked = [p for p in links if p in paths][:5]
    for path in linked:
        if not prod(path):
            text = (await tools.call("read_code", path=path))["content"]
            count = len(INJECTION.findall(text))
            if count:
                trace("supervisor", "quarantine", path=path, signals=count)

    async def search(q, k):
        result = await tools.call("search_code", query=q[:16000], limit=k)
        hits = result["hits"]
        trace(
            "scout",
            "retrieval",
            query=sanitize(q.splitlines()[0])[:120],
            graph=result["graph"],
            hits=[excerpt(h) for h in hits[:10]],
        )
        return hits

    hits = await search(issue, 16)
    if re.search(r"[\u0600-\u06ff]", issue):
        from .discovery import expand, fuse

        variants, _ = await expand(issue, model)
        trace("scout", "language_expansion", queries=variants)
        if variants:
            hits = fuse([*[await search(q, 16) for q in variants], hits[:3]], 16)
    if local_dir:
        from .local import expand_query, MODEL

        terms = expand_query(issue, Path(local_dir))
        trace("scout", "local_expansion", model=MODEL, terms=terms)
        if terms:
            extra = await search(terms, 5)
            seen = set()
            hits = [
                h
                for h in hits[:3] + extra[:3] + hits[3:] + extra[3:]
                if (h["path"], h["start"]) not in seen and not seen.add((h["path"], h["start"]))
            ]
    candidates = [p for p in inventory if prod(p)]
    survey = {
        "issue": issue,
        "ranked": [excerpt(h) for h in hits[:14]],
        "source_paths": candidates[:160],
        "excerpts": [dict(path=h["path"], text=sanitize(h["snippet"])[:1500]) for h in hits[:6]],
    }
    notes = await model.ask("scout", prompts.SCOUT, survey, 950)
    chosen = [p for p in strings(notes, "paths", 4) if p in candidates]
    queries = strings(notes, "queries", 2)
    symbols = strings(notes, "symbols", 2)
    if not symbols and hits:
        symbols = [hits[0]["symbol"].split(".")[-1]]
    for q in queries:
        hits += await search(q, 5)
    refs = []
    for name in symbols:
        refs += (await tools.call("references", symbol=name))["references"][:12]
    trace("scout", "references", symbols=symbols, edges=refs[:15])
    files = unique(
        chosen
        + [p for p in linked if prod(p)]
        + [h["path"] for h in hits if prod(h["path"])]
        + [r["path"] for r in refs if prod(r["path"])]
    )[: max(3, len(chosen))]
    plan = dict(
        cause=sanitize(str(notes.get("cause", "")))[:600],
        criteria=strings(notes, "criteria", 6),
        paths=files,
    )
    trace("scout", "plan", **plan)
    return plan, hits, refs


async def assemble(tools, trace, plan, hits, refs, limit=24500):
    """Prefer complete modules, then whole ranked definitions, never partial source strings."""
    selected = []
    hashes = {}
    left = limit
    paths = plan["paths"]
    heads = {}
    for path in paths:
        try:
            heads[path] = await tools.call("read_code", path=path, start=1, end=600)
        except RuntimeError:
            heads[path] = await tools.call("read_code", path=path, start=1, end=80)
    fits = sum(len(h["content"]) for h in heads.values()) <= limit
    for i, path in enumerate(paths):
        anchors = [h for h in hits if h["path"] == path]
        allowance = left // (len(paths) - i)
        row = heads[path]
        hashes[path] = row["sha256"]
        ranges = [row]
        if (not fits and len(row["content"]) > allowance) or row["end"] != row["lines"]:
            ranges = []
            spans = []
            for h in anchors:
                start, end = h["start"], h["end"]
                if any(s <= start <= e or start <= s <= end for s, e in spans):
                    continue
                spans.append((start, end))
                chunk = await tools.call("read_code", path=path, start=start, end=end)
                if len(chunk["content"]) <= allowance or (
                    not ranges and len(chunk["content"]) <= left
                ):
                    ranges.append(chunk)
                    allowance -= len(chunk["content"])
                if len(ranges) >= 4:
                    break
            if not ranges and len(row["content"]) <= left and row["end"] == row["lines"]:
                ranges = [row]
        for part in ranges:
            text = sanitize(part["content"])
            if len(text) > left:
                continue
            selected.append(
                dict(
                    path=path,
                    start=part["start"],
                    end=part["end"],
                    total=part["lines"],
                    content=text,
                )
            )
            left -= len(text)
    trace(
        "editor",
        "context",
        chars=limit - left,
        limit=limit,
        ranges=[{k: v for k, v in s.items() if k != "content"} for s in selected],
    )
    return {"files": selected, "references": refs[:12]}, hashes
