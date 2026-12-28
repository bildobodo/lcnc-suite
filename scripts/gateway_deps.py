"""gateway_deps.py: the gateway's names as a graph (refactoring R0).

Who needs whom, over every part of the gateway (`gateway_source`), the part a
name lives in left aside: a move alone changes no number here. What the
gateway hands over while it is imported (lambdas, registrations at module
level) does not count — a function's own use does.

Two questions:
- `writers_ring`: every value has to live with the functions that rebind it
  (`global`). Which names hang together then? This is the knot; an operation
  at a value's owner unties it, and it may only become smaller. Asked twice:
  for the values rebound, and with what is changed inside them too (`x[k] = …`,
  `x.field = …`, `x.clear()`) — the second is the whole of it.
- `edges`: which part uses which.

It sees names. A value changed under another name (`box = x; box[k] = …`), by
a method of its own class, a function handed over as a value, and what a
string names it does not see.

    python3 -I scripts/gateway_deps.py            # the numbers, the knot
"""
from __future__ import annotations

import ast
import collections
import importlib.util
import json
import sys
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Set

GATEWAY = Path(__file__).resolve().parents[1] / "lcnc-gateway"
_Fn = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
Graph = Dict[str, Set[str]]
#: what changes a list, a dict, a set or a deque in place
_CHANGES = {"add", "append", "appendleft", "clear", "difference_update", "discard", "extend", "insert", "pop", "popitem",
            "popleft", "remove", "reverse", "rotate", "setdefault", "sort", "update"}


def _inside(node: ast.AST) -> Optional[ast.expr]:
    """The value `node` changes the inside of, None: it changes none."""
    if isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(node.ctx, (ast.Store, ast.Del)):
        at: ast.expr = node.value
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _CHANGES:
        at = node.func.value
    else:
        return None
    while isinstance(at, (ast.Subscript, ast.Attribute)):
        at = at.value
    return at


def _source():
    if "gateway_source" in sys.modules:
        return sys.modules["gateway_source"]
    spec = importlib.util.spec_from_file_location("gateway_source", GATEWAY / "gateway_source.py")
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    sys.modules["gateway_source"] = m
    spec.loader.exec_module(m)
    return m


def rings(graph: Graph) -> List[List[str]]:
    """The strongly connected groups of more than one name, the biggest
    first; the same for any order of the input (Tarjan, without recursion)."""
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    stack: List[str] = []
    on: Set[str] = set()
    out: List[List[str]] = []
    for root in sorted(graph):
        if root in index:
            continue
        work = [(root, iter(sorted(graph[root])))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on.add(root)
        while work:
            v, rest = work[-1]
            for w in rest:
                if w not in index:
                    index[w] = low[w] = len(index)
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(graph[w]))))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    group = []
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        group.append(w)
                        if w == v:
                            break
                    if len(group) > 1:
                        out.append(sorted(group))
    return sorted(out, key=lambda g: (-len(g), g))


class Ring(NamedTuple):
    names: List[str]
    lines: int


class Deps:
    def __init__(self, files: Optional[Dict[str, str]] = None) -> None:
        self.joined = _source().Joined(files)
        self.part = {n: by[0] for n, by in self.joined.owners().items()}
        self.at: Dict[str, ast.stmt] = {}
        for stmt in self.joined.tree.body:
            for name in _source().bound(stmt):
                self.at.setdefault(name, stmt)
        self.functions = {n for n, s in self.at.items() if isinstance(s, _Fn)}
        self.uses: Graph = {n: self._uses(s) - {n} if n in self.functions else set() for n, s in self.at.items()}
        writers: Dict[str, Set[str]] = collections.defaultdict(set)
        for f in self.functions:
            for n in ast.walk(self.at[f]):
                if isinstance(n, ast.Global):
                    for v in n.names:
                        if v in self.at:
                            writers[v].add(f)
        #: a value and the functions that rebind it
        self.writers: Graph = {v: set(writers[v]) for v in sorted(writers)}
        # a local of the same name is not the value
        ours = {id(n) for n in _source().of_the_module(self.joined.tree)}
        for f in self.functions:
            for n in ast.walk(self.at[f]):
                to = _inside(n)
                if isinstance(to, ast.Name) and id(to) in ours and to.id in self.at and to.id not in self.functions:
                    writers[to.id].add(f)
        #: … or change what is in it
        self.changers: Graph = {v: writers[v] for v in sorted(writers)}

    def _uses(self, stmt: ast.stmt) -> Set[str]:
        out: Set[str] = set()
        for n in ast.walk(stmt):
            if isinstance(n, ast.Name) and n.id in self.at:
                out.add(n.id)
            elif isinstance(n, ast.Global):
                out |= {g for g in n.names if g in self.at}
        return out

    def lines(self, names: Iterable[str]) -> int:
        return sum((self.at[n].end_lineno or 0) - self.at[n].lineno + 1 for n in names if n in self.functions)

    def writers_ring(self, given: Iterable[str] = (), by_what: Optional[Graph] = None) -> Ring:
        """The biggest ring when each value lives with its writers (or with
        those in `by_what`); those `given` have an operation of their own
        already."""
        free = set(given)
        up = {n: n for n in self.at}

        def find(n: str) -> str:
            while up[n] != n:
                up[n] = up[up[n]]
                n = up[n]
            return n
        for value, by in (self.writers if by_what is None else by_what).items():
            if value not in free:
                for f in sorted(by):
                    up[find(f)] = find(value)
        units: Dict[str, Set[str]] = collections.defaultdict(set)
        for n in self.at:
            units[find(n)].add(n)
        graph = {u: {find(w) for n in m for w in self.uses[n]} - {u} for u, m in units.items()}
        found = [set().union(*(units[u] for u in ring)) for ring in rings(graph)]
        if not found:
            return Ring([], 0)
        names = max(found, key=lambda m: (len(m), sorted(m)))
        return Ring(sorted(names), self.lines(names))

    def enough(self, size: int = 8) -> List[str]:
        """Values whose own operation leaves no ring above `size` names: one
        possible choice, taken by name where two are as good."""
        cut = {v for v, by in self.writers.items() if len(by) > 1}
        while True:
            ring = self.writers_ring(cut)
            left = sorted(v for v in self.writers if v in ring.names and v not in cut)
            if len(ring.names) <= size or not left:
                break
            cut.add(min(left, key=lambda v: (self.writers_ring(cut | {v}).lines, v)))
        for v in sorted(cut):
            if len(self.writers_ring(cut - {v}).names) <= max(size, len(self.writers_ring(cut).names)):
                cut.discard(v)
        return sorted(cut)

    def edges(self) -> Dict[str, Dict[str, List[str]]]:
        """{part: {part it uses: the names}}."""
        out: Dict[str, Dict[str, Set[str]]] = {}
        for n, used in self.uses.items():
            for w in used:
                a, b = self.part[n], self.part[w]
                if a != b:
                    out.setdefault(a, {}).setdefault(b, set()).add(w)
        return {a: {b: sorted(names) for b, names in sorted(to.items())} for a, to in sorted(out.items())}

    def numbers(self) -> Dict[str, int]:
        ring, whole = self.writers_ring(), self.writers_ring(by_what=self.changers)
        plain = rings(self.uses)
        return {"names": len(self.at), "ring_names": len(ring.names), "ring_lines": ring.lines,
                "whole_ring_names": len(whole.names), "whole_ring_lines": whole.lines,
                "plain_rings": len(plain), "plain_ring_names": sum(map(len, plain)),
                "values_with_several_writers": sum(len(b) > 1 for b in self.writers.values()),
                "values_with_several_changers": sum(len(b) > 1 for b in self.changers.values())}


def main() -> int:
    d = Deps()
    for fault in d.joined.faults():
        print("FAULT", fault)
    print(json.dumps(d.numbers(), indent=1))
    choice = d.enough()
    left = d.writers_ring(choice)
    print(f"{len(choice)} operations leave {len(left.names)} names, {left.lines} lines: {' '.join(choice)}")
    for a, to in d.edges().items():
        for b, names in to.items():
            print(f"{a} -> {b}: {len(names)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
