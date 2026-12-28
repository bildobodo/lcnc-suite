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
from typing import Dict, Iterator, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gateway_deps as gd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
_Fn = (ast.FunctionDef, ast.AsyncFunctionDef)


class Refused(Exception):
    pass


# ---- whose name is it ---------------------------------------------------

def _binds(scope: ast.AST) -> Tuple[Set[str], Set[str], List[ast.AST], List[ast.Name]]:
    """(names bound in `scope`, declared global, scopes inside, names used)."""
    own: Set[str] = set()
    declared: Set[str] = set()
    inner: List[ast.AST] = []
    names: List[ast.Name] = []
    a = getattr(scope, "args", None)
    if isinstance(a, ast.arguments):
        own |= {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x}
    if isinstance(scope, (*_Fn, ast.ClassDef)):
        todo: List[ast.AST] = list(scope.body)
    elif isinstance(scope, ast.Lambda):
        todo = [scope.body]
    else:
        todo = list(ast.iter_child_nodes(scope))
    while todo:
        n = todo.pop()
        if isinstance(n, (*_Fn, ast.ClassDef, ast.Lambda)):
            inner.append(n)
            if not isinstance(n, ast.Lambda):
                own.add(n.name)
            out: List[ast.AST] = list(getattr(n, "decorator_list", []))
            if isinstance(n, ast.ClassDef):
                out += [*n.bases, *[k.value for k in n.keywords]]
            else:
                g = n.args
                out += [*g.defaults, *[d for d in g.kw_defaults if d],
                        *[x.annotation for x in (*g.posonlyargs, *g.args, *g.kwonlyargs, g.vararg, g.kwarg)
                          if x and x.annotation], *([n.returns] if getattr(n, "returns", None) else [])]
            todo += out
        elif isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            inner.append(n)
        elif isinstance(n, ast.Global):
            declared |= set(n.names)
        elif isinstance(n, ast.Name):
            names.append(n)
            if isinstance(n.ctx, (ast.Store, ast.Del)):
                own.add(n.id)
        else:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                own |= {(x.asname or x.name).split(".")[0] for x in n.names}
            if isinstance(n, ast.ExceptHandler) and n.name:
                own.add(n.name)
            todo += list(ast.iter_child_nodes(n))
    return own - declared, declared, inner, names


def of_the_module(tree: ast.AST) -> Iterator[ast.Name]:
    """Every name under `tree` that means the module's own."""
    def look(scope: ast.AST, hidden: Set[str], top: bool) -> Iterator[ast.Name]:
        own, declared, inner, names = _binds(scope)
        here = set() if top else (hidden - declared) | own
        yield from (n for n in names if n.id not in here)
        below = hidden if isinstance(scope, ast.ClassDef) else here     # a class body is no scope for its methods
        for s in inner:
            yield from look(s, below, False)
    yield from look(tree, set(), True)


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
    for n in of_the_module(tree):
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
    needs = sorted({n.id for s in stmts for n in of_the_module(ast.Module(body=[s], type_ignores=[]))} & (here - want))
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
    used = {n.id for n in of_the_module(ast.parse(moved))}
    imports = [_only(s, used) for s in tree.body if isinstance(s, (ast.Import, ast.ImportFrom)) and set(gs.imported(s)) & used]
    old = files.get(to, "")
    head = "\n".join(i for i in imports if i not in old)
    last = max(i for i, s in enumerate(ast.parse(rest).body) if isinstance(s, (ast.Import, ast.ImportFrom)) and s.col_offset == 0)
    out = rest.splitlines(keepends=True)
    if not re.search(rf"^import {part}$", rest, re.M):
        out.insert(ast.parse(rest).body[last].end_lineno or 0, f"import {part}\n")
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
    if e is None or isinstance(e, (ast.Constant, ast.Lambda)):
        return True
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
        if isinstance(s, (*_Fn, ast.ClassDef)):
            if s.decorator_list or isinstance(s, ast.ClassDef) and not all(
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
