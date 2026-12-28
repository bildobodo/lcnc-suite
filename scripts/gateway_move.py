"""gateway_move.py: moves names out of a part of the gateway into another, and
says what a move left undone (refactoring R0; plan v2 rule 3).

    python3 -I scripts/gateway_move.py move <part.py> <name…>   # writes the files
    python3 -I scripts/gateway_move.py proof <base commit>      # before ↔ the tree here

`move` cuts each name's statement with the comment above it, in the order it
had, and writes `gw_part.name` where the rest names it. What cannot go it
refuses: a moved name that needs one left behind, a value rebound (`global`)
on the other side.

`proof` compares the gateway as one text before and after (gateway_source): a
move changes no statement. Everything else is a finding, one line each."""
from __future__ import annotations

import argparse
import ast
import collections
import difflib
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gateway_deps as gd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
_Fn = (ast.FunctionDef, ast.AsyncFunctionDef)


class Refused(Exception):
    pass


# ---- whose name is it ---------------------------------------------------

# ---- the move -----------------------------------------------------------

def _span(lines: List[str], stmt: ast.stmt) -> Tuple[int, int]:
    """Its lines, decorators and the comment directly above it included."""
    first = min([stmt.lineno, *[d.lineno for d in getattr(stmt, "decorator_list", [])]]) - 1
    while first > 0 and lines[first - 1].startswith("#"):
        first -= 1
    return first, stmt.end_lineno or stmt.lineno


def _qualified(text: str, tree: ast.AST, names: Set[str], part: str) -> str:
    lines = text.splitlines(keepends=True)
    at: Dict[int, Set[int]] = {}
    for n in gd._source().of_the_module(tree):
        if n.id in names:
            at.setdefault(n.lineno, set()).add(n.col_offset)
    for line, cols in at.items():
        raw = lines[line - 1].encode()
        for c in sorted(cols, reverse=True):
            raw = raw[:c] + f"{part}.".encode() + raw[c:]
        lines[line - 1] = raw.decode()
    return "".join(lines)


def move(files: Dict[str, str], names: List[str], to: str, frm: str = "gateway.py") -> Dict[str, str]:
    gs = gd._source()
    want, text = set(names), files[frm]
    tree, lines = ast.parse(text), text.splitlines(keepends=True)
    stmts = [s for s in tree.body if set(gs.bound(s)) & want]
    found = {n for s in stmts for n in gs.bound(s)}
    if found != want:
        raise Refused(f"not defined in {frm}, or in one statement with another name: {sorted(found ^ want)}")
    here = {n for s in tree.body for n in gs.bound(s)}
    needs = sorted({n.id for s in stmts for n in gs.of_the_module(ast.Module(body=[s], type_ignores=[]))} & (here - want))
    if needs:
        raise Refused(f"needs what stays in {frm}: {', '.join(needs)}")
    for s in tree.body:
        for g in ast.walk(s):
            if isinstance(g, ast.Global):
                across = set(g.names) & (want if s not in stmts else here - want)
                if across:
                    raise Refused(f"rebound from the other side: {', '.join(sorted(across))}")
    part = to[:-3]
    spans = [_span(lines, s) for s in stmts]
    moved = "\n\n".join("".join(lines[a:b]).rstrip("\n") + "\n" for a, b in spans)
    gone = {i for a, b in spans for i in range(a, b)}
    rest = "".join(x for i, x in enumerate(lines) if i not in gone)
    rest = _qualified(rest, ast.parse(rest), want, part)
    # what the moved text takes from elsewhere
    used = {n.id for n in gs.of_the_module(ast.parse(moved))}
    imports = [_only(s, used) for s in tree.body if isinstance(s, (ast.Import, ast.ImportFrom)) and set(gs.imported(s)) & used]
    old = files.get(to, "")
    head = "\n".join(i for i in imports if i not in old)
    out = rest.splitlines(keepends=True)
    body_ = ast.parse(rest).body
    there = next((s.lineno for s in body_ if isinstance(s, ast.Import) and part in gs.imported(s)), None)
    first = min((line for line, _who, _name in _Import(rest, {part}).early), default=None)
    if there is None:
        ends = [s.end_lineno or 0 for s in body_ if isinstance(s, (ast.Import, ast.ImportFrom)) and (first is None or s.lineno < first)]
        if not ends:
            raise Refused(f"{frm}:{first} asks for it before any import")
        out.insert(max(ends), f"import {part}\n")
    elif first is not None:
        raise Refused(f"{frm}:{first} asks for it before {part} is imported in line {there}")
    if old:
        body = old.rstrip("\n") + "\n\n\n" + moved
        if head:
            body = _after_docstring(old, head) + "\n\n\n" + moved
    else:
        body = (head + "\n\n\n" if head else "") + moved
    return {**files, frm: "".join(out), to: body}


def _only(stmt: ast.stmt, used: Set[str]) -> str:
    """The import with what is used of it."""
    gs = gd._source()
    assert isinstance(stmt, (ast.Import, ast.ImportFrom))
    names = [a for a in stmt.names if (a.asname or a.name.split(".")[0]) in used]
    kept = ast.Import(names) if isinstance(stmt, ast.Import) else ast.ImportFrom(stmt.module, names, stmt.level)
    assert gs.imported(kept)
    return ast.unparse(kept)


def _after_docstring(old: str, head: str) -> str:
    lines, first = old.rstrip("\n").splitlines(), ast.parse(old).body[0]
    at = first.end_lineno if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) else 0
    return "\n".join([*lines[:at], head, *lines[at or 0:]])


# ---- what a file has when it asks ---------------------------------------

def _early(n: ast.AST) -> Iterator[ast.AST]:
    """`n` and what under it is worked out where it stands: of a function its
    defaults, decorators and annotations, not its inside."""
    yield n
    kids: List[Optional[ast.AST]] = list(ast.iter_child_nodes(n))
    if isinstance(n, (*_Fn, ast.Lambda)):
        a = n.args
        kids = [*a.defaults, *a.kw_defaults, *getattr(n, "decorator_list", []), getattr(n, "returns", None),
                *[x.annotation for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x]]
    for k in kids:
        if k is not None:
            yield from _early(k)


class _Import:
    """One file while it is imported, statement by statement: what it has, and
    what it asks for before it has it. Told from the file alone, so a fault of
    `move` shows in it like any other."""

    def __init__(self, text: str, parts: Set[str]) -> None:
        self.gs, self.parts, tree = gd._source(), parts, ast.parse(text)
        self.ours = self._bound(tree) | parts
        self.inside = {s.name: s for s in tree.body if isinstance(s, (*_Fn, ast.ClassDef))}
        self.have: Set[str] = set()
        #: (line, the statement's name, what it asks for)
        self.early: List[Tuple[int, str, str]] = []
        for s in tree.body:
            self._step(s, (self.gs.bound(s) or [_short(s)])[0], s.lineno, self.have, set())

    def _bound(self, n: ast.AST) -> Set[str]:
        return self.gs._binds(n if isinstance(n, ast.Module) else ast.Module(body=[n], type_ignores=[]))[0]

    def _step(self, s: ast.stmt, who: str, line: int, into: Set[str], hidden: Set[str]) -> None:
        """`into`: where its names go, the file or a class's inside."""
        bodies = [b for f in ("body", "orelse", "finalbody") for b in [getattr(s, f, None)] if b]
        bodies += [h.body for h in [*getattr(s, "handlers", []), *getattr(s, "cases", [])]]
        if isinstance(s, _Fn) or not bodies:
            self._ask(s, who, line, hidden)
        else:
            within = {id(x) for b in bodies for x in b}
            heads = [k for k in ast.iter_child_nodes(s) if id(k) not in within]
            for h in heads:
                self._ask(h, who, line, hidden, within)
            if isinstance(s, ast.ClassDef):
                into, outer = set(), into
                for x in s.body:
                    self._step(x, who, line, into, into)
                outer.add(s.name)
                return
            into |= {n.id for h in heads for n in ast.walk(h) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and id(n) not in within}
            into |= {h.name for h in getattr(s, "handlers", []) if h.name}
            for b in bodies:
                for x in b:
                    self._step(x, who, line, into, hidden)
        into |= self._bound(s)

    def _ask(self, n: ast.AST, who: str, line: int, hidden: Set[str], without: Iterable[int] = ()) -> None:
        nodes = [x for x in _early(n)]
        if without:                                 # a handler's or a case's own statements come later
            later = {id(y) for x in nodes if id(x) in set(without) for y in ast.walk(x)}
            nodes = [x for x in nodes if id(x) not in later]
        turns = {t.id for x in nodes if isinstance(x, ast.comprehension) for t in ast.walk(x.target) if isinstance(t, ast.Name)}
        self._names(nodes, [x for x in nodes if isinstance(x, ast.Name)], who, line, hidden | turns)
        seen: Set[str] = set()
        todo = self._called(nodes)
        while todo:
            name = todo.pop()
            if name in seen:
                continue
            seen.add(name)
            d = self.inside[name]
            runs = [d] if isinstance(d, _Fn) else [x for x in d.body if isinstance(x, _Fn) and x.name in ("__init__", "__new__", "__post_init__")]
            for fn in runs:
                all_ = list(ast.walk(fn))
                self._names(all_, self.gs.of_the_module(ast.Module(body=[fn], type_ignores=[])), who, line, set())
                todo += self._called(all_)

    def _called(self, nodes: Iterable[ast.AST]) -> List[str]:
        out: List[str] = []
        for n in nodes:
            for f in [n.func] if isinstance(n, ast.Call) else getattr(n, "decorator_list", []):
                if isinstance(f, ast.Name) and f.id in self.inside:
                    out.append(f.id)
        return out

    def _names(self, nodes: Iterable[ast.AST], names: Iterable[ast.Name], who: str, line: int, hidden: Set[str]) -> None:
        of_a_part = {id(n.value): n.attr for n in nodes if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                     and n.value.id in self.parts}
        for n in names:
            if isinstance(n.ctx, ast.Load) and n.id in self.ours and n.id not in self.have | hidden:
                self.early.append((line, who, of_a_part.get(id(n), n.id)))


def _asks_by_name(s: ast.stmt) -> Iterator[Tuple[str, Optional[str]]]:
    """`globals()`, `vars()`, `sys.modules[…]` in a statement, with the name
    asked for there when it stands there as a string."""
    up = {id(k): n for n in ast.walk(s) for k in ast.iter_child_nodes(n)}
    for n in ast.walk(s):
        table = isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("globals", "vars", "locals") and not n.args
        if not table and not (isinstance(n, ast.Name) and n.id == "__name__" and "sys.modules" in ast.unparse(up.get(id(n), n))):
            continue
        by = up.get(id(n))
        key: Optional[ast.AST] = None
        if isinstance(by, ast.Subscript):
            key = by.slice
        elif isinstance(by, ast.Compare):
            key = by.left
        elif isinstance(by, ast.Attribute) and isinstance(up.get(id(by)), ast.Call):
            key = next(iter(up[id(by)].args), None)  # type: ignore[attr-defined]
        yield ast.unparse(n), key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None


# ---- the proof ----------------------------------------------------------

def _plain(stmt: ast.stmt) -> str:
    return ast.dump(stmt)


#: makes something new of what it is given, whenever it is asked
_MAKERS = {"set", "dict", "list", "tuple", "frozenset", "object", "int", "float", "re.compile", "threading.Lock",
           "threading.RLock", "threading.Event", "asyncio.Lock", "asyncio.Event", "collections.deque", "deque",
           "ContextVar", "contextvars.ContextVar", "Path"}


def _fixed(e: Optional[ast.expr], names: Set[str]) -> bool:
    """The same whenever it is worked out: constants, new containers of them,
    and `names` that are such constants themselves."""
    if e is None or isinstance(e, ast.Constant):
        return True
    if isinstance(e, ast.Lambda):
        return all(_fixed(d, names) for d in [*e.args.defaults, *[d for d in e.args.kw_defaults if d]])
    if isinstance(e, ast.Name):
        return e.id in names
    if isinstance(e, ast.Call):
        return ast.unparse(e.func) in _MAKERS and all(_fixed(x, names) for x in [*e.args, *[k.value for k in e.keywords]])
    if isinstance(e, (ast.List, ast.Tuple, ast.Set, ast.Dict, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp)):
        return all(_fixed(x, names) for x in ast.iter_child_nodes(e) if isinstance(x, ast.expr))
    return False


def _running(body: List[ast.stmt], gs) -> List[ast.stmt]:
    """What does something, or asks something, while the gateway is imported."""
    out, names = [], set()
    times = collections.Counter(n for s in body for n in gs.bound(s))
    again = {g for s in body for x in ast.walk(s) if isinstance(x, ast.Global) for g in x.names}
    for s in body:
        if isinstance(s, (ast.Import, ast.ImportFrom)):
            continue
        if any(times[n] > 1 for n in gs.bound(s)):
            out.append(s)               # which of them a statement between meets is their order
        elif isinstance(s, (*_Fn, ast.ClassDef)):
            early = [x for f in ast.walk(s) if isinstance(f, _Fn) for x in [*f.args.defaults, *[d for d in f.args.kw_defaults if d]]]
            if s.decorator_list or not all(_fixed(x, names) for x in early) or getattr(s, "bases", ()) or getattr(
                    s, "keywords", ()) or isinstance(s, ast.ClassDef) and not all(
                    isinstance(x, (*_Fn, ast.Pass)) or _fixed(getattr(x, "value", s), names) for x in s.body):   # type: ignore[arg-type]
                out.append(s)
        elif isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant):
            continue
        elif isinstance(s, (ast.Assign, ast.AnnAssign)) and _fixed(s.value, names) and not any(
                isinstance(x, (ast.Subscript, ast.Attribute)) for t in getattr(s, "targets", ()) for x in ast.walk(t)):
            lasting = s.value is not None and not any(isinstance(x, (ast.List, ast.Set, ast.Dict, ast.Call)) for x in ast.walk(s.value))
            names |= {n for n in gs.bound(s) if lasting and times[n] == 1 and n not in again}
        else:
            out.append(s)
    return out


def _imports(j, gs) -> List[Tuple[str, str]]:
    """[(name, what it means)] of every import from outside, each once, as they run."""
    out = [(k, v) for s in j.tree.body for k, v in gs.imported(s).items() if f"{v}.py" not in j.parts]
    out += [(a.name, a.name) for s in j.tree.body if isinstance(s, ast.Import) for a in s.names if "." in a.name]
    return list(dict.fromkeys(out))


def _short(stmt: ast.stmt) -> str:
    return ast.unparse(stmt).splitlines()[0][:90]


def proof(before: Dict[str, str], after: Dict[str, str], tests: Dict[str, str]) -> List[str]:
    """What of the change is no move."""
    gs = gd._source()
    b, a = gs.Joined(before), gs.Joined(after)
    out = [f"view: {f}" for f in a.faults()]

    def split(j):
        named, other = {}, collections.Counter()
        said: Dict[str, str] = {}
        for s in j.tree.body:
            if isinstance(s, (ast.Import, ast.ImportFrom)):
                continue
            names = tuple(gs.bound(s))
            if names:
                for n in names:
                    named[n] = named.get(n, "") + _plain(s)
            elif not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)):   # a docstring is no statement
                other[_plain(s)] += 1
                said[_plain(s)] = _short(s)
        return named, other, said
    nb, ob, sb = split(b)
    na, oa, sa = split(a)
    out += [f"gone: {n}" for n in sorted(set(nb) - set(na))]
    out += [f"new: {n}" for n in sorted(set(na) - set(nb))]
    out += [f"changed: {n}" for n in sorted(set(na) & set(nb)) if na[n] != nb[n]]
    out += [f"statement gone: {sb[k]}" for k in (ob - oa)] + [f"statement new: {sa[k]}" for k in (oa - ob)]
    # what runs at the import, in its order
    runs = [_running(j.tree.body, gs) for j in (b, a)]
    order = [[_plain(s) for s in r] for r in runs]
    text = {_plain(s): _short(s) for r in runs for s in r}
    if collections.Counter(order[0]) == collections.Counter(order[1]) and order[0] != order[1]:
        m = difflib.SequenceMatcher(None, order[0], order[1], autojunk=False)
        out += [f"import order: {text[x]}" for tag, i, k, _p, _q in m.get_opcodes() if tag != "equal" for x in order[0][i:k]]
    # what is imported from outside: the same names for the same things, and each module still is
    ib, ia = _imports(b, gs), _imports(a, gs)
    out += [f"import gone: {k} ({v})" for k, v in ib if (k, v) not in ia] + [f"import new: {k} ({v})" for k, v in ia if (k, v) not in ib]
    ours = [[v for v in dict.fromkeys(re.split(r"[.:]", v)[0] for _k, v in i) if v not in sys.stdlib_module_names] for i in (ib, ia)]
    if sorted(ours[0]) == sorted(ours[1]) and ours[0] != ours[1]:
        m = difflib.SequenceMatcher(None, ours[0], ours[1], autojunk=False)
        out += [f"import order: import {x}" for tag, i, k, _p, _q in m.get_opcodes() if tag != "equal" for x in ours[0][i:k]]
    # each file has what it asks for when it asks (`gw_core` too: its import may stand below)
    was_early = {(who, n) for text_ in before.values() for _l, who, n in _Import(text_, {f[:-3] for f in before}).early}
    out += list(dict.fromkeys(f"asked too early: {file}:{line} {who} asks for {n}" for file, text_ in after.items()
                              for line, who, n in _Import(text_, {f[:-3] for f in after}).early if (who, n) not in was_early))
    was, now = b.owners(), a.owners()
    moved = {n for n in now if n in was and now[n] != was[n]}
    deps = gd.Deps(after)
    for s in a.tree.body:
        names = gs.bound(s)
        for f in ast.walk(s):
            if isinstance(f, _Fn):
                early = [*f.args.defaults, *[d for d in f.args.kw_defaults if d], *f.decorator_list]
                hit = {n.id for e in early for n in ast.walk(e) if isinstance(n, ast.Name)} & set(deps.writers)
                if hit & moved or (hit and set(names) & moved):
                    out.append(f"taken at the import: {f.name} keeps {', '.join(sorted(hit))} as it was then")
        if set(names) & moved:
            own = {n.id for n in ast.walk(s) if isinstance(n, ast.Name)} & {"__file__", "__name__", "globals", "locals"}
            out += [f"its own file: {names[0]} asks {w}" for w in sorted(own)]
            words = {n.value for n in ast.walk(s) if isinstance(n, ast.Constant) and isinstance(n.value, str)} & set(now)
            out += [f"named in a string: {names[0]} says {w!r}" for w in sorted(words)]
        elif moved:                         # what stays asks its own file, where the name is no longer
            who = (names or [_short(s)])[0]
            out += [f"asks by name: {who} asks {table} for " + ("what is not to be seen" if key is None else f"{key!r}, which moved")
                    for table, key in _asks_by_name(s) if key is None or key in moved]
    # what the tests put in its place
    for file, src in sorted(tests.items()):
        for part, name in sorted(set(_replaced(src))):
            home = now.get(name, [])
            if name in moved and f"{part}.py" not in home:
                out.append(f"{file}: {part}.{name} lives in {home[0][:-3]}")
    return out


_TARGET = re.compile(r"\b(gateway|gw_\w+)\.(\w+)|\b(?:object|setattr|getattr|delattr)\(\s*(gateway|gw_\w+),\s*[\"'](\w+)[\"']")


def _replaced(src: str) -> Iterator[Tuple[str, str]]:
    for m in _TARGET.finditer(src):
        yield (m[1], m[2]) if m[1] else (m[3], m[4])


def tests_of(root: Path = ROOT) -> Dict[str, str]:
    gs = gd._source()
    return {str(p.relative_to(root)): p.read_text() for d in ("lcnc-gateway", "scripts") for p in sorted((root / d).rglob("*.py"))
            if ".venv" not in p.parts and re.search(r"^\s*import gateway\b", p.read_text(), re.M) and not gs.is_part(p.name)}


def at_commit(rev: str, root: Path = ROOT) -> Dict[str, str]:
    def git(*a: str) -> str:
        return subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, text=True).stdout
    names = [n for n in git("ls-tree", "--name-only", rev, "lcnc-gateway/").split() if gd._source().is_part(n)]
    return {n.rsplit("/", 1)[1]: git("show", f"{rev}:{n}") for n in names}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    m = sub.add_parser("move")
    m.add_argument("part")
    m.add_argument("names", nargs="+")
    sub.add_parser("proof").add_argument("base")
    a = ap.parse_args()
    gs = gd._source()
    if a.what == "move":
        try:
            new = move(gs.sources(), a.names, a.part)
        except Refused as e:
            print(f"refused — {e}")
            return 1
        for name, text in new.items():
            (gs.HERE / name).write_text(text, encoding="utf-8")
        return 0
    found = proof(at_commit(a.base), gs.sources(), tests_of())
    print("\n".join(found) or "a move, nothing else")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
