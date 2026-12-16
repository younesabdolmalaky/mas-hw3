"""Static Python definition/reference graph. No target code is imported.

Binding is intentionally conservative. Follow explicit aliases, constructors,
typed parameters and self/cls fields. Leave dynamic targets unresolved.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import re

from .structure import DEFINITIONS, module_name


@dataclass(frozen=True, slots=True)
class Site:
    path: str
    symbol: str
    line: int


@dataclass(frozen=True, slots=True)
class Edge:
    source: Site
    kind: str
    target: str


def _imports(node, package):
    if isinstance(node, ast.Import):
        for alias in node.names:
            base = alias.name.split(".")[0]
            yield alias.asname or base, alias.name if alias.asname else base
    elif isinstance(node, ast.ImportFrom):
        prefix = node.module or ""
        if node.level:
            ancestors = package.split(".")
            prefix = ".".join(filter(None, ancestors[: len(ancestors) + 1 - node.level] + [prefix]))
        for alias in node.names:
            if alias.name != "*":
                yield alias.asname or alias.name, ".".join(filter(None, (prefix, alias.name)))


def _collect(nodes, prefix, path, defs):
    for node in nodes:
        if isinstance(node, DEFINITIONS):
            qual = f"{prefix}.{node.name}" if prefix else node.name
            defs[f"{module_name(path)}.{qual}"] = Site(path, qual, node.lineno)
            _collect(node.body, qual, path, defs)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    qual = f"{prefix}.{target.id}" if prefix else target.id
                    defs[f"{module_name(path)}.{qual}"] = Site(
                        path, prefix or "<module>", node.lineno
                    )


class Bindings(ast.NodeVisitor):
    def __init__(self, path, package, definitions, exports):
        self.path, self.package = path, package
        self.module = module_name(path)
        self.definitions, self.exports = definitions, exports
        self.owner = ""
        self.cls = ""
        self.aliases = {}
        self.fields = {}
        self.edges = set()

    def resolve(self, name):
        if not name:
            return ""
        # Re-export via package/__init__.py. Bound cycles cannot recurse.
        for _ in range(5):
            if name in self.definitions:
                return name
            alias = self.exports.get(name)
            if not alias:
                parent, _, leaf = name.rpartition(".")
                if parent not in self.exports:
                    break
                alias = self.exports[parent] + "." + leaf
            if alias == name:
                break
            name = alias
        return name

    def expr(self, node):
        if isinstance(node, ast.Name):
            if node.id in self.aliases:
                return self.resolve(self.aliases[node.id])
            for owner in (self.owner, ""):
                candidate = ".".join(filter(None, (self.module, owner, node.id)))
                if candidate in self.definitions:
                    return candidate
        elif isinstance(node, ast.Attribute):
            prefix = self.expr(node.value)
            if prefix:
                dotted = prefix + "." + node.attr
                return self.resolve(self.fields.get(dotted, dotted))
        elif isinstance(node, ast.Call):
            # Only assume a constructor when the target looks like a class.
            callee = self.expr(node.func)
            if callee.rsplit(".", 1)[-1][:1].isupper():
                return callee
        elif isinstance(node, ast.IfExp):
            return self.expr(node.body) or self.expr(node.orelse)
        return ""

    def annotate(self, node):
        if isinstance(node, ast.Subscript) and getattr(node.value, "id", "") in (
            "Optional",
            "Annotated",
        ):
            return self.annotate(node.slice)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.annotate(node.left) or self.annotate(node.right)
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.isidentifier()
        ):
            return self.expr(ast.Name(id=node.value))
        return self.expr(node)

    def add(self, node, target, kind):
        if target in self.definitions:
            self.edges.add(
                Edge(Site(self.path, self.owner or "<module>", node.lineno), kind, target)
            )

    def visit_Import(self, node):
        for alias, target in _imports(node, self.package):
            self.aliases[alias] = target
            self.add(node, self.resolve(target), "import")

    visit_ImportFrom = visit_Import

    def visit_ClassDef(self, node):
        saved = self.owner, self.cls, self.aliases
        self.owner = ".".join(filter(None, (self.owner, node.name)))
        self.cls = f"{self.module}.{self.owner}"
        self.aliases = self.aliases.copy()
        for base in node.bases:
            self.add(base, self.expr(base), "inherits")
        for sub in node.decorator_list + node.body:
            self.visit(sub)
        self.owner, self.cls, self.aliases = saved

    def visit_FunctionDef(self, node):
        saved = self.owner, self.aliases
        self.owner = ".".join(filter(None, (self.owner, node.name)))
        self.aliases = self.aliases.copy()
        args = node.args
        for param in args.posonlyargs + args.args + args.kwonlyargs:
            inferred = self.annotate(param.annotation)
            if param.arg in ("self", "cls") and self.cls:
                inferred = self.cls
            self.aliases[param.arg] = inferred
        self.generic_visit(node)
        self.owner, self.aliases = saved

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assign(self, node):
        self.generic_visit(node)
        inferred = self.annotate(getattr(node, "annotation", None)) or self.expr(node.value)
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
            if isinstance(target, ast.Name):
                if inferred or target.id in self.aliases:
                    self.aliases[target.id] = inferred
            if isinstance(target, ast.Attribute) and inferred:
                if self.cls and self.expr(target.value) == self.cls:
                    self.fields[self.cls + "." + target.attr] = inferred

    visit_AnnAssign = visit_Assign

    def visit_Call(self, node):
        self.add(node, self.expr(node.func), "call")
        if isinstance(node.func, ast.Attribute):
            self.visit(node.func.value)
        elif not isinstance(node.func, ast.Name):
            self.visit(node.func)
        for arg in node.args + node.keywords:
            self.visit(arg)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load) and node.id not in ("self", "cls"):
            self.add(node, self.expr(node), "read")

    def visit_Attribute(self, node):
        if isinstance(node.ctx, ast.Load):
            self.add(node, self.expr(node), "read")
        self.visit(node.value)


def build_graph(trees):
    definitions, packages, exports = {}, {}, {}
    for path, tree in trees.items():
        module = module_name(path)
        definitions[module] = Site(path, "<module>", 1)
        packages[path] = module if Path(path).stem == "__init__" else module.rpartition(".")[0]
        _collect(tree.body, "", path, definitions)
        for node in tree.body:
            for alias, name in _imports(node, packages[path]):
                exports[f"{module}.{alias}"] = name
    edges = set()
    for path, tree in trees.items():
        visitor = Bindings(path, packages[path], definitions, exports)
        visitor.visit(tree)
        edges.update(visitor.edges)
    ordered = sorted(edges, key=lambda e: (e.source.path, e.source.line, e.kind, e.target))
    return definitions, ordered


def adjacency(chunks, definitions, edges):
    """Join line-level references to passage IDs, with call and reverse edges."""
    locations = defaultdict(list)
    for i, chunk in enumerate(chunks):
        locations[chunk.path].append((chunk.start, chunk.end, i))

    def locate(site):
        return next((i for a, b, i in locations[site.path] if a <= site.line <= b), None)

    weights = defaultdict(Counter)
    labels = defaultdict(dict)

    def link(a, b, weight, label):
        if a is None or b is None or a == b:
            return
        if weight > weights[a][b]:
            weights[a][b] = weight
            labels[a][b] = label

    for edge in edges:
        a, b = locate(edge.source), locate(definitions[edge.target])
        strength = {"call": 4.0, "import": 1.0, "read": 1.2, "inherits": 2.0}[edge.kind]
        link(a, b, strength, edge.kind)
        link(b, a, strength * 0.7, "inverse-" + edge.kind)
    # Relate data examples to actual consumers of their syntax. A file format
    # mention alone is insufficient: match real field literals in code. Ignore
    # comments entirely here, including any suggested names or paths.
    fields = defaultdict(dict)
    for i, chunk in enumerate(chunks):
        if chunk.kind != "workflow":
            continue
        names = re.findall(r"^\s*([A-Za-z_]\w*)\s*(?:[:=]|\s+\w+)", chunk.snippet, re.M)
        fields[Path(chunk.path).suffix][i] = set(names)
    for suffix, examples in fields.items():
        for i, chunk in enumerate(chunks):
            if chunk.kind not in ("function", "method") or suffix not in chunk.snippet:
                continue
            literals = set(re.findall(r"""["']([A-Za-z_]\w*)[: ]?["']""", chunk.snippet))
            for j, names in examples.items():
                shared = names & literals
                if len(shared) >= 2:
                    link(j, i, len(shared), "format")
                    link(i, j, 0.4, "example")
    # Class scopes and split sibling statements form lower-weight neighborhoods.
    owners = {}
    for i, chunk in enumerate(chunks):
        if chunk.kind in ("function", "method", "class"):
            previous = owners.get((chunk.path, chunk.symbol))
            parent = owners.get((chunk.path, chunk.symbol.rpartition(".")[0]))
            for j, label, strength in [(previous, "same-scope", 2.0), (parent, "member", 0.9)]:
                link(j, i, strength, label)
                link(i, j, strength, label)
            owners[chunk.path, chunk.symbol] = i
    graph = {}
    for i, neighbors in weights.items():
        total = sum(neighbors.values())
        graph[i] = {j: w / total for j, w in neighbors.items()}
    return graph, labels


def diffuse(graph, seeds, steps=12, damping=0.65):
    """Personalized PageRank with restart at query-matching passages."""
    total = sum(seeds.values())
    if not total:
        return {}
    initial = {i: s / total for i, s in seeds.items()}
    state = initial
    for _ in range(steps):
        nxt = Counter()
        restart = 1 - damping
        for i, score in state.items():
            if i not in graph:
                restart += damping * score
            else:
                for j, weight in graph[i].items():
                    nxt[j] += damping * score * weight
        for i, score in initial.items():
            nxt[i] += restart * score
        state = nxt
    return state
