"""Fielded lexical retrieval and query-conditioned graph propagation."""

from __future__ import annotations

import math
import ast
from collections import Counter, defaultdict
from pathlib import Path
import re

from .graph import diffuse


_ATOM = re.compile(r"[^\W\d]\w*", re.UNICODE)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|_+")
_STOP = set(
    """
the any are and this that there when what then these those can cannot how why should would other
in into if not but one than at is no to all as or on it its only from by after must file code
for with while also be been an of do does have has was were will add new inside update changes
value values example including expected behavior currently instead given test tests bug user issue
please support get set def class none true false self return import raises
""".split()
)


def _stem(token):
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def terms(text):
    for word in _ATOM.findall(text):
        parts = _CAMEL.split(word)
        if len(parts) > 1 and word.strip("_"):
            yield word.casefold()
        for part in parts:
            token = part.casefold()
            if len(token) > 1 and token not in _STOP:
                yield _stem(token)


class Lexical:
    """BM25F-style weighted term saturation over path, symbol and passage."""

    def __init__(self, chunks):
        self.postings = defaultdict(list)
        self.size = len(chunks)
        fields = [
            (Counter(terms(c.path)), Counter(terms(c.symbol)), Counter(terms(c.snippet)))
            for c in chunks
        ]
        means = [
            sum(sum(field.values()) for field in column) / self.size for column in zip(*fields)
        ]
        for i, doc in enumerate(fields):
            weighted = Counter()
            for field, boost, b, mean in zip(doc, (2.0, 4.0, 1.0), (0.2, 0.25, 0.65), means):
                norm = (1 - b) + b * sum(field.values()) / max(mean, 1)
                for term, freq in field.items():
                    weighted[term] += boost * freq / norm
            for term, freq in weighted.items():
                self.postings[term].append((i, freq))

    def scores(self, query):
        bm25, why = Counter(), defaultdict(Counter)
        for token, repeat in Counter(terms(query)).most_common(512):
            posting = self.postings.get(token)
            if not posting:
                continue
            idf = math.log(1 + (self.size - len(posting) + 0.5) / (len(posting) + 0.5))
            boost = (1 + 0.3 * math.log(repeat)) * (1.4 if "_" in token else 1)
            for i, freq in posting:
                score = idf * boost * freq * 2.4 / (freq + 1.4)
                why[i][token] = score
                bm25[i] += score
        return bm25, why


def error_literals(tree):
    """Constant sections of exceptions, including placeholders in f-strings."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call):
            continue
        for arg in node.exc.args:
            pieces = arg.values if isinstance(arg, ast.JoinedStr) else [arg]
            for piece in pieces:
                if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
                    words = " ".join(_ATOM.findall(piece.value.casefold()))
                    if len(words) >= 12 and " " in words:
                        yield piece.lineno, words


def _anchor(c, lower, identifiers, backticks, paths, traceback, raised):
    """Strong exact matches for paths, dotted names, and quoted symbols."""
    bonus, why = 0.0, []
    if Path(c.path).name.casefold() in paths:
        bonus += 0.46
        why.append("explicit path")
    if any(c.start <= line <= c.end for line in traceback.get(Path(c.path).name.casefold(), ())):
        bonus += 1.3
        why.append("traceback location")
    if raised:
        bonus += 1.15
        why.append("exception text")
    if c.kind in ("class", "function", "method"):
        fq = c.symbol.casefold()
        leaf = fq.split(".")[-1]
        if "." in fq and fq in lower and re.search(r"(?<!\w)" + re.escape(fq) + r"(?!\w)", lower):
            bonus += 0.95
            why.append("qualified name")
        elif leaf in identifiers and (leaf not in _STOP or leaf in backticks):
            bonus += 0.55 if ("_" in leaf or leaf in backticks) else 0.26
            why.append("symbol")
    return bonus, why


def _fuse(channel, weight, output, sharp=False):
    """Blend strength with reciprocal rank to keep score scales comparable."""
    ordered = sorted(channel, key=lambda i: (-channel[i], i))[:80]
    if not ordered or channel[ordered[0]] <= 0:
        return
    peak = channel[ordered[0]]
    for rank, i in enumerate(ordered):
        if channel[i] <= 0:
            continue
        if sharp:
            output[i] += weight * (0.45 * (channel[i] / peak) ** 2 + 0.55 * 3 / (3 + rank))
        else:
            output[i] += weight * (0.6 * channel[i] / peak + 0.4 * 9 / (9 + rank))


def split_intents(query):
    """Optional multi-vector retrieval for short descriptions of multiple symptoms."""
    if len(query) > 600 or re.search(r"`|\.py\b|\b\w+_\w+|[a-z][A-Z]", query):
        return []
    pieces = re.split(
        r"[,;؟،؛\n]+\s*|\s+(?:and|or|after|before|without|then|و|یا|سپس)\s+",
        query,
        flags=re.I,
    )
    if len(pieces) < 2:
        return []
    return [part.strip() for part in pieces if len(part.split()) >= 4][:4]


def rank(chunks, lexical, dense, graph, labels, query, limit, exceptions, intents):
    lower = query.casefold()
    identifiers = set(_ATOM.findall(lower))
    backticks = set(re.findall(r"`([\w]+)`", lower))
    paths = set(re.findall(r"[\w-]+\.(?:pyi?|tfw|md|rst)\b", lower))
    traceback = defaultdict(list)
    for name, line in re.findall(r"""([\w-]+\.py)(?:["']?,\s*line\s+|:)(\d{1,8})""", lower):
        traceback[name].append(int(line))
    normalized = " ".join(_ATOM.findall(lower))
    hits = defaultdict(list)
    for path, literals in exceptions.items():
        for line, phrase in literals:
            if phrase in normalized:
                hits[path].append(line)
    tests_first = bool(
        re.search(r"\b(?:test_\w+|pytest|unit tests?|tests/\w+|regression tests?)\b", lower)
    )
    sparse, matched = lexical.scores(query)
    base, reasons = Counter(), defaultdict(list)
    # Error messages, paths and concrete API names are high-precision anchors.
    # In symptom-only descriptions lexical overlap can be accidental.
    descriptive = bool(
        dense
        and not (paths or backticks or hits or re.search(r"\b\w+_\w+|[a-z][A-Z]|\w+\.\w+\(", query))
    )
    _fuse(sparse, 0.43 if descriptive else 0.86, base)
    if dense:
        _fuse(dense, 1.18 if descriptive else 0.68, base, sharp=descriptive)
    if descriptive and intents:
        # Late interaction: preserve specialized matches to a single clause.
        # A long issue should not overwhelm the original query's score.
        boosts = Counter()
        for n, intent in enumerate(intents, 1):
            for position, (i, score) in enumerate(intent.items()):
                if position >= 8:
                    break
                boost = 0.72 * 2 / (position + 2)
                if boost > boosts[i]:
                    boosts[i] = boost
                    reasons[i] = [f"clause {n} cosine {score:.3f}"]
        base.update(boosts)
    factors = {}
    for i, c in enumerate(chunks):
        raised = any(c.start <= line <= c.end for line in hits.get(c.path, ()))
        bonus, why = _anchor(c, lower, identifiers, backticks, paths, traceback, raised)
        reasons[i].extend(why)
        explicit = "explicit path" in why
        if not explicit and c.kind in ("document", "workflow"):
            factor = 0.48
        elif (
            not explicit
            and not tests_first
            and ("tests" in c.path.split("/") or Path(c.path).name.startswith("test_"))
        ):
            factor = 0.63
        else:
            factor = 0.85 if c.kind == "module" else 1.0
        factors[i] = factor
        if i in base or bonus:
            base[i] = (base[i] + bonus) * factor
            if matched[i]:
                reasons[i].append("BM25F: " + ", ".join(t for t, _ in matched[i].most_common(4)))
            if i in dense:
                reasons[i].append(f"cosine {dense[i]:.3f}")
    final = base.copy()
    if graph and base:
        # A failing fixture may share the vocabulary of the report even when
        # its handling code contains only DSL fields and string operations.
        boosts = Counter()
        for i, value in sparse.most_common(6):
            if chunks[i].kind == "workflow" and not (hits or traceback):
                for j, weight in graph.get(i, {}).items():
                    if labels[i][j] == "format":
                        confidence = min(1.0, 2 * value / max(sparse.values()))
                        signal = min(1.0, (confidence + base[i]) * weight)
                        if signal > boosts[j]:
                            final[j] += signal - boosts[j]
                            boosts[j] = signal
                            reasons[j].append(f"format fields in {chunks[i].path}")
        # Relevant tests often name the owning module and exercise its surface
        # via an integration entry point. Use both signals for localization.
        if not tests_first:
            for test, value in base.most_common(10):
                stem = Path(chunks[test].path).stem
                if not stem.startswith("test_"):
                    continue
                module = stem.removeprefix("test_")
                for i in graph.get(test, {}):
                    if labels[test][i] == "call" and Path(chunks[i].path).stem == module:
                        final[i] += 0.35 * value
                        reasons[i].append(f"called by test {chunks[test].symbol}")
        seeds = {i: v**2 for i, v in base.most_common(10)}
        walk = diffuse(graph, seeds)
        # Separate the initial seed mass from votes received via neighbors.
        total = sum(seeds.values())
        peak = max(base.values())
        votes = {i: v - 0.35 * seeds.get(i, 0) / total for i, v in walk.items()}
        best = max(votes.values(), default=0)
        incoming = defaultdict(list)
        for j in walk:
            for i, weight in graph.get(j, {}).items():
                incoming[i].append((walk[j] * weight, j))
        for i, vote in votes.items():
            if vote <= 0 or best <= 0 or not incoming[i]:
                continue
            final[i] += 0.34 * peak * (vote / best) ** 0.6 * factors[i]
            _, j = max(incoming[i])
            reasons[i].append(f"{labels[j][i]} from {chunks[j].path}:{chunks[j].symbol}")
    # Diminishing returns on redundant fragments, not a hard cap per file.
    repeats, owners = Counter(), Counter()
    result = []
    while final and len(result) < limit:

        def adjusted(i):
            c = chunks[i]
            return final[i] / (1 + 0.11 * repeats[c.path] + 0.14 * owners[c.path, c.symbol])

        i = max(final, key=lambda j: (adjusted(j), -j))
        c = chunks[i]
        result.append(
            dict(
                path=c.path,
                start=c.start,
                end=c.end,
                kind=c.kind,
                symbol=c.symbol,
                snippet=c.snippet,
                context=c.context,
                score=round(adjusted(i), 6),
                reasons=reasons[i],
            )
        )
        repeats[c.path] += 1
        owners[c.path, c.symbol] += 1
        del final[i]
    return result
