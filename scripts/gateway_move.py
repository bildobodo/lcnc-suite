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
import builtins
import collections
import copy
import difflib
import importlib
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

# ---- the move -----------------------------------------------------------

def _span(lines: List[str], stmt: ast.stmt) -> Tuple[int, int]:
    """Its lines, decorators and the comment directly above it included."""
    first = min([stmt.lineno, *[d.lineno for d in getattr(stmt, "decorator_list", [])]]) - 1
    while first > 0 and lines[first - 1].startswith("#"):
        first -= 1
    return first, stmt.end_lineno or stmt.lineno


def _f_texts(tree: ast.Module) -> "collections.Counter[Tuple[str, Tuple[str, ...]]]":
    """What the f-strings of each statement say beside their values: the `x=`
    of `f"{x=}"` is text, and shows how `x` was written (Codex R873 MT-I390)."""
    return collections.Counter(
        ((gd._source().bound(s) or [""])[0], tuple(str(c.value) for c in f.values if isinstance(c, ast.Constant)))
        for s in tree.body for f in ast.walk(s) if isinstance(f, ast.JoinedStr))


def _same_f_texts(before: str, after: str) -> None:
    b, a = _f_texts(ast.parse(before)), _f_texts(ast.parse(after))
    if a != b:
        raise Refused(f"an f-string would say something else: {', '.join(sorted(repr(''.join(t)) for _n, t in b - a))}")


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
    _same_f_texts(text, "".join(lines))
    return "".join(lines)


def _at_home(text: str, part: str) -> str:
    """What moves into `part` names its things without it."""
    gs = gd._source()
    tree, lines = ast.parse(text), text.splitlines(keepends=True)
    ours = {id(n) for n in gs.of_the_module(tree) if n.id == part}
    found = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and id(n.value) in ours]
    for n in sorted(found, key=lambda n: (n.lineno, -n.col_offset)):
        raw = lines[n.lineno - 1].encode()
        lines[n.lineno - 1] = (raw[:n.col_offset] + raw[n.col_offset + len(part) + 1:]).decode()
    out = "".join(lines)
    now = ast.parse(out)
    names = {n.attr for n in found}

    def of_them(t: ast.AST) -> int:
        return sum(n.id in names for n in gs.of_the_module(t))
    if any(n.id == part for n in gs.of_the_module(now)) or part in _type_names(now, {}):
        raise Refused(f"names {part} itself, not only what is in it")
    if of_them(now) != of_them(tree) + len(found):
        raise Refused(f"a name of {part} is another one's where it moves to: {', '.join(sorted(names))}")
    _same_f_texts(text, out)
    return out


def _meanings(tree: ast.Module) -> Dict[str, str]:
    """{name: what it is} of the file's imports."""
    return {k: v for s in tree.body for k, v in gd._source().imported(s).items()}


class _Has:
    """What one file has on its own level, however it came by it, and what
    each bare name in it means there: "own" (defined here), "from:what" (an
    import, under a condition too), "Python's own". Two of them: which it is
    hangs on the order (Codex R875 MT-I393)."""

    def __init__(self, text: str) -> None:
        self.gs, self.tree = gd._source(), ast.parse(text)
        self.means: Dict[str, Set[str]] = {}
        for x in ast.walk(self.tree):
            if isinstance(x, ast.Global):               # a function makes it
                for n in x.names:
                    self.means.setdefault(n, set()).add("own")
        for s in self.tree.body:
            for n in self.gs.bound(s):
                self.means.setdefault(n, set()).add("own")
        todo: List[ast.AST] = [self.tree]
        while todo:
            x = todo.pop()
            if isinstance(x, (ast.Import, ast.ImportFrom)):
                for a in x.names:
                    where, what = _what(a, x)
                    self.means.setdefault(_as(a), set()).add(f"{where}:{what if a.asname or where else _as(a)}")
            elif not isinstance(x, (*_Fn, ast.ClassDef, ast.Lambda)):
                todo += ast.iter_child_nodes(x)
        for n in self.gs._binds(self.tree)[0]:          # `except … as err` too
            self.means.setdefault(n, {"own"})

    def of(self, name: str) -> Set[str]:
        return self.means.get(name, {"Python's own"})

    def foreign(self) -> Set[str]:
        """Every bare name it reads and does not have: Python's own."""
        return {n.id for n in self.gs.of_the_module(self.tree)} - set(self.means)


def _reads(files: Dict[str, str]) -> Dict[Tuple[str, str], Set[str]]:
    """{(whose, a name): what it means} of every name each statement of the
    parts reads, `gw_core.x` as the `x` there: a move changes none of it."""
    has = {name: _Has(text) for name, text in files.items()}
    out: Dict[Tuple[str, str], Set[str]] = {}
    for h in has.values():
        for s in h.tree.body:
            if isinstance(s, (ast.Import, ast.ImportFrom)):
                continue
            who, one = ", ".join(h.gs.bound(s)) or "a statement", ast.Module(body=[s], type_ignores=[])
            ours = {id(n): n for n in h.gs.of_the_module(one)}
            for x in ast.walk(s):
                if isinstance(x, ast.Attribute) and id(x.value) in ours and f"{ast.unparse(x.value)}.py" in has:
                    out.setdefault((who, x.attr), set()).update(has[f"{ast.unparse(x.value)}.py"].of(x.attr))
            names = {n.id for n in ours.values()} | _type_names(s, _meanings(h.tree))
            for n in names:
                if f"{n}.py" not in has:
                    out.setdefault((who, n), set()).update(h.of(n))
    return out


def _is_type(module: str, names: List[str]) -> bool:
    """A class of the standard library, or what `typing` writes types with —
    and no value of it: `os.environ[…]` reads one."""
    try:
        it: object = importlib.import_module(module)
        for n in names:
            it = getattr(it, n)
    except (ImportError, AttributeError):
        return False
    return isinstance(it, type) or getattr(it, "__module__", "") == "typing"


def _generic(e: ast.expr, means: Dict[str, str]) -> str:
    """What the `X` of `X[…]` makes of a string in it: "value" (Literal),
    "first" (Annotated: a type, then values), "type", or "unclear" — a class of
    our own or of somebody else's may take it for anything."""
    if not isinstance(e, (ast.Name, ast.Attribute)):
        return "unclear"
    root, *rest = ast.unparse(e).split(".")
    module, _, name = means.get(root, "").partition(":")
    last = [*filter(None, [name]), *rest][-1:]
    if module in ("typing", "typing_extensions") and last in (["Literal"], ["Annotated"]):
        return "value" if last == ["Literal"] else "first"
    stands = (module.split(".")[0] in sys.stdlib_module_names and _is_type(module, [*filter(None, [name]), *rest])
              if module else _is_type("builtins", [root, *rest]))
    return "type" if stands else "unclear"


def _strings(e: ast.AST, means: Dict[str, str], sure: bool = True) -> Iterator[Tuple[ast.Constant, ast.expr, bool]]:
    """The strings of an annotation that name a type, with what each says —
    not sure: that may name one. The values in it (`Literal["r"]`) are none."""
    if isinstance(e, ast.Constant):
        if isinstance(e.value, str):
            try:
                yield e, ast.parse(e.value, mode="eval").body, sure
            except SyntaxError:
                return
    elif isinstance(e, ast.Subscript):
        kind = _generic(e.value, means)
        inside = e.slice.elts if isinstance(e.slice, ast.Tuple) else [e.slice]
        for x in {"value": [], "first": inside[:1]}.get(kind, inside):
            yield from _strings(x, means, sure and kind != "unclear")
    elif isinstance(e, (ast.BinOp, ast.Tuple, ast.List, ast.Starred)):
        for x in ast.iter_child_nodes(e):
            yield from _strings(x, means, sure)
    elif not isinstance(e, (ast.Name, ast.Attribute)):
        for x in ast.iter_child_nodes(e):
            yield from _strings(x, means, False)


def _quoted(tree: ast.AST, means: Dict[str, str]) -> Iterator[Tuple[ast.Constant, ast.expr, bool]]:
    """… of every annotation under `tree`: `x: "Optional[Link]"`."""
    for n in ast.walk(tree):
        for a in (getattr(n, "annotation", None), getattr(n, "returns", None)):
            if a is not None:
                yield from _strings(a, means)


def _only_names(says: ast.expr, means: Dict[str, str]) -> bool:
    """Nothing in it does anything when it is worked out: out of its quotes a
    type is worked out at the import, not when somebody asks for it. Let
    through is what a type is written of — a name, one of an imported module,
    `X[…]`, `X | Y` — and as a value beside it only a constant (Codex R868:
    `config + 1` and `config.limit` run code as `mark()` does). One step from
    the module, no more: `m.current().Item` calls (R869)."""
    if isinstance(says, ast.Subscript):
        kind = _generic(says.value, means)
        inside = says.slice.elts if isinstance(says.slice, ast.Tuple) else [says.slice]
        types = {"value": 0, "first": 1}.get(kind, len(inside))
        return kind != "unclear" and _only_names(says.value, means) and all(
            _only_names(x, means) for x in inside[:types]) and all(_constant(x) for x in inside[types:])
    if isinstance(says, ast.BinOp):
        return isinstance(says.op, ast.BitOr) and _only_names(says.left, means) and _only_names(says.right, means)
    if isinstance(says, ast.Attribute):
        return isinstance(says.value, ast.Name) and ":" not in means.get(says.value.id, ":")
    if isinstance(says, (ast.Tuple, ast.List)):
        return all(_only_names(x, means) for x in says.elts)
    return isinstance(says, (ast.Name, ast.Constant))


def _constant(e: ast.expr) -> bool:
    return isinstance(e.operand if isinstance(e, ast.UnaryOp) else e, ast.Constant)


def _named(says: ast.expr, means: Dict[str, str]) -> Set[str]:
    """The names a quoted type needs, those of a type quoted in it as well."""
    return {n.id for n in ast.walk(says) if isinstance(n, ast.Name)}.union(
        *(_named(inner, means) for _c, inner, _sure in _strings(says, means)))


def _type_names(tree: ast.AST, means: Dict[str, str]) -> Set[str]:
    return set().union(*(_named(says, means) for _c, says, _sure in _quoted(tree, means)))


def _unquoted(text: str, names: Set[str], means: Dict[str, str]) -> str:
    """Those of them that name one of `names`, as the type itself: it is
    imported now, above whoever wrote it so because it stood further down."""
    while True:
        lines = text.splitlines(keepends=True)
        for c, says, sure in sorted(_quoted(ast.parse(text), means), key=lambda q: -q[0].col_offset):
            if sure and _named(says, means) & names and c.lineno == c.end_lineno and _only_names(says, means):
                raw = lines[c.lineno - 1].encode()
                lines[c.lineno - 1] = (raw[:c.col_offset] + str(c.value).encode() + raw[c.end_col_offset:]).decode()
        now = "".join(lines)
        if now == text:
            break
        text = now                      # a type quoted in a quoted type
    left = _type_names(ast.parse(text), means) & names
    if left:
        raise Refused(f"in quotes that cannot go (perhaps a value, or something that would run at the import): {', '.join(sorted(left))}")
    return text


def move(files: Dict[str, str], names: List[str], to: str, frm: str = "gateway.py") -> Dict[str, str]:
    gs = gd._source()
    want, text = set(names), files[frm]
    tree, lines = ast.parse(text), text.splitlines(keepends=True)
    stmts = [s for s in tree.body if set(gs.bound(s)) & want]
    found = {n for s in stmts for n in gs.bound(s)}
    if found != want:
        raise Refused(f"not defined in {frm}, or in one statement with another name: {sorted(found ^ want)}")
    if any(getattr(n, "type_params", None) for t in (text, files.get(to, "")) for n in ast.walk(ast.parse(t))):
        raise Refused("type parameters: whose name is meant in there is not followed")
    here = {n for s in tree.body for n in gs.bound(s)}
    target = _Has(files.get(to, ""))
    there_too = set(target.means)
    if "*" in {*there_too, *_Has(text).means}:
        raise Refused("`import *`: which names it brings is not in the file")
    if want & there_too:
        raise Refused(f"{to} has another: {', '.join(sorted(want & there_too))}")
    if want & target.foreign():
        raise Refused(f"{to} reads Python's own: {', '.join(sorted(want & target.foreign()))}")
    twice = {n for t in (tree, ast.parse(files.get(to, ""))) for _l, n in gs.twice_meant(t)} & (
        here | there_too | {n for s in tree.body for n in gs.imported(s)})
    if twice:
        raise Refused(f"a class body binds and reads what the module has too: {', '.join(sorted(twice))}")
    means = _meanings(tree)
    typed = _type_names(ast.Module(body=list(stmts), type_ignores=[]), means)
    needs = sorted(({n.id for s in stmts for n in gs.of_the_module(ast.Module(body=[s], type_ignores=[]))} | typed) & (here - want))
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
    moved = _at_home("\n\n".join("".join(lines[a:b]).rstrip("\n") + "\n" for a, b in spans), part)
    gone = {i for a, b in spans for i in range(a, b)}
    rest = "".join(x for i, x in enumerate(lines) if i not in gone)
    if want & set(_Has(rest).means):
        raise Refused(f"{frm} has it in another way too: {', '.join(sorted(want & set(_Has(rest).means)))}")
    rest = _unquoted(rest, want, means)
    rest = _qualified(rest, ast.parse(rest), want, part)
    # what the moved text takes from elsewhere
    used = {n.id for n in gs.of_the_module(ast.parse(moved))} | typed
    old = files.get(to, "")
    there = ast.parse(old)
    unsettled = used & {*_unsettled(text), *_unsettled(old)}
    if unsettled:
        raise Refused(f"imported under a condition, which of them counts is not told: {', '.join(sorted(unsettled))}")
    has = {(k, *_what(a, s)) for s in there.body if isinstance(s, (ast.Import, ast.ImportFrom)) for a in s.names for k in [_as(a)]}
    imports = [i for s in tree.body if isinstance(s, (ast.Import, ast.ImportFrom)) for i in [_only(s, used, has)] if i]
    other = {n for s in tree.body for n in gs.imported(s)} & used & {n for s in there.body for n in (*gs.bound(s), *gs.imported(s))}
    other -= {n for n in other if _same_import(n, tree, there)}
    pythons = {n.id for s in stmts for n in gs.of_the_module(ast.Module(body=[s], type_ignores=[]))} - set(_Has(text).means)
    other |= (pythons - {part}) & there_too      # Python's own here, another one there
    if other:
        raise Refused(f"{to} has another: {', '.join(sorted(other))}")
    brought = set(_Has("\n".join(imports)).means) & target.foreign()
    if brought:
        raise Refused(f"{to} reads Python's own: {', '.join(sorted(brought))}")
    head = "\n".join(imports)
    # its import stands where the first of them stood (or right after the import
    # before that): whoever asked for them while the file is imported, seen by
    # `_Import` or not, stands below, as before
    first = min(a for a, _b in spans)
    at = max([sum(i not in gone for i in range(s.end_lineno or 0)) for s in tree.body
              if isinstance(s, (ast.Import, ast.ImportFrom)) and (s.end_lineno or 0) <= first], default=first)
    out = rest.splitlines(keepends=True)
    line = f"import {part}\n"
    if line in out and out.index(line) > at:
        out.remove(line)
    if line not in out:
        out.insert(at, line)
    if old:
        body = old.rstrip("\n") + "\n\n\n" + moved
        if head:
            body = _after_docstring(old, head) + "\n\n\n" + moved
    else:
        body = (head + "\n\n\n" if head else "") + moved
    return {**files, frm: "".join(out), to: body}


def _as(a: ast.alias) -> str:
    return a.asname or a.name.split(".")[0]


def _what(a: ast.alias, stmt: ast.stmt) -> Tuple[str, str]:
    """What an import brings under that name: (from where, what)."""
    return (f"{'.' * stmt.level}{stmt.module or ''}" if isinstance(stmt, ast.ImportFrom) else "", a.name)


def _same_import(name: str, one: ast.Module, two: ast.Module) -> bool:
    """`name` is the same import on both files' own level."""
    a, b = _meanings(one).get(name), _meanings(two).get(name)
    return a is not None and a == b


def _under_a_condition(tree: ast.Module) -> Set[Tuple[str, str]]:
    """{(name, what it is)} of the imports below an `if`, `try`, `with` … of
    the file's own level: they bind its names as those above them do."""
    out, todo = set(), [x for s in tree.body for x in ast.iter_child_nodes(s) if not isinstance(s, (*_Fn, ast.ClassDef))]
    while todo:
        n = todo.pop()
        if not isinstance(n, (*_Fn, ast.ClassDef, ast.Lambda)):
            out |= set(gd._source().imported(n).items())
            todo.extend(ast.iter_child_nodes(n))
    return out


def _unsettled(text: str) -> Dict[str, List[str]]:
    """{name: every import of it, with what each stands under} of the names one
    file imports under a condition: which of them counts is told when it runs,
    so the same imports in another file may be another value (R876 MT-I394)."""
    tree = ast.parse(text)
    names = {n for n, _what_ in _under_a_condition(tree)}
    how: Dict[str, List[str]] = {}
    for s in tree.body:
        brings = set(gd._source().imported(s)) if isinstance(s, (ast.Import, ast.ImportFrom)) else {
            n for n, _what_ in _under_a_condition(ast.Module(body=[s], type_ignores=[]))}
        for n in brings & names:
            how.setdefault(n, []).append(ast.unparse(s))
    return how


def _moved_onto_a_condition(before: Dict[str, str], after: Dict[str, str]) -> List[str]:
    """What stands in another file than before and reads such a name, there or
    where it came from, and such a name that a file imports otherwise now."""
    gs, out = gd._source(), set()
    at = [{file: _unsettled(t) for file, t in files.items()} for files in (before, after)]
    for file in {*before, *after}:
        b, a = at[0].get(file, {}), at[1].get(file, {})
        direct = [_meanings(ast.parse(files.get(file, ""))) for files in (before, after)]
        out |= {f"imported under a condition, and otherwise now: {file}: {n}" for n in {*b, *a}
                if b.get(n) != a.get(n) or direct[0].get(n) != direct[1].get(n)}

    def stands(files: Dict[str, str]) -> Dict[str, Dict[str, ast.stmt]]:
        return {file: {k: s for s in ast.parse(t).body if not isinstance(s, (ast.Import, ast.ImportFrom))
                       for k in (gs.bound(s) or [ast.unparse(s)])} for file, t in files.items()}
    was, now = stands(before), stands(after)
    for file, has in now.items():
        for k in has.keys() - was.get(file, {}).keys():
            left = [f for f, had in was.items() if k in had]
            for f, s in [(file, has[k]), *[(f, was[f][k]) for f in left]]:
                text = (after if f == file else before)[f]
                reads = {n.id for n in gs.of_the_module(ast.Module(body=[s], type_ignores=[]))} | _type_names(s, _meanings(ast.parse(text)))
                risk = {*at[1].get(file, {}), *[n for x in left for n in at[0][x]]}
                out |= {f"reads what is imported under a condition: {_short(s)}: {n}" for n in reads & risk}
    return sorted(out)


def _twice(text: str) -> Set[str]:
    """The names a file imports as two different things."""
    tree = ast.parse(text)
    means = _meanings(tree)
    return {n for n, what in _under_a_condition(tree) if means.get(n, what) != what}


def _only(stmt: ast.stmt, used: Set[str], has: Set[Tuple[str, str, str]]) -> str:
    """The import with what is used of it and not there yet ("" — nothing).
    There is what stands on the file's own level: an import inside one of its
    functions is that function's (Codex R867 MT-I386)."""
    assert isinstance(stmt, (ast.Import, ast.ImportFrom))
    names = [a for a in stmt.names if _as(a) in used and (_as(a), *_what(a, stmt)) not in has]
    if not names:
        return ""
    return ast.unparse(ast.Import(names) if isinstance(stmt, ast.Import) else ast.ImportFrom(stmt.module, names, stmt.level))


def _after_docstring(old: str, head: str) -> str:
    lines, first = old.rstrip("\n").splitlines(), ast.parse(old).body[0]
    at = first.end_lineno if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) else 0
    return "\n".join([*lines[:at], head, *lines[at or 0:]])


# ---- what a file has when it asks ---------------------------------------

class _Import:
    """One file while it is imported, statement by statement: what it has, and
    what it asks for before it has it. Told from the file alone, so a fault of
    `move` shows in it like any other.

    Of its own functions and classes a statement names, the insides count as
    run, however they are handed on (called, a decorator, `key=lambda …`,
    `partial(f)`): too much rather than too little. `proof` leaves out what
    stood in the file before the move as well."""

    def __init__(self, text: str, parts: Set[str]) -> None:
        self.gs, self.parts, tree = gd._source(), parts, ast.parse(text)
        self.ours = self._bound(tree) | parts
        self.inside = {s.name: s for s in tree.body if isinstance(s, (*_Fn, ast.ClassDef))}
        self.asks = {name: self._names(s) for name, s in self.inside.items()}
        self.have: Set[str] = set()
        #: (line, the statement's name, what it asks for)
        self.early: List[Tuple[int, str, str]] = []
        for s in tree.body:
            self._step(s, (self.gs.bound(s) or [_short(s)])[0], s.lineno, self.have, set())

    def _bound(self, n: ast.AST) -> Set[str]:
        return self.gs._binds(n if isinstance(n, ast.Module) else ast.Module(body=[n], type_ignores=[]))[0]

    def _names(self, n: ast.AST) -> Set[Tuple[str, str]]:
        """{(the file's own name asked for under `n`, that or a part's name)}."""
        of_a_part = {id(x.value): x.attr for x in ast.walk(n) if isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name)
                     and x.value.id in self.parts}
        again = {id(x.target) for x in ast.walk(n) if isinstance(x, ast.AugAssign)}
        return {(x.id, of_a_part.get(id(x), x.id)) for x in self.gs.of_the_module(ast.Module(body=[n], type_ignores=[]))
                if x.id in self.ours and (isinstance(x.ctx, ast.Load) or id(x) in again)}

    def _step(self, s: ast.stmt, who: str, line: int, into: Set[str], hidden: Set[str]) -> None:
        """`into`: where its names go, the file or a class's inside."""
        if isinstance(s, ast.Delete):
            into -= {t.id for t in s.targets if isinstance(t, ast.Name)}
            return
        if isinstance(s, _Fn):
            a = s.args
            heads: List[Optional[ast.AST]] = [*a.defaults, *a.kw_defaults, *s.decorator_list, s.returns,
                                              *[x.annotation for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x]]
            bodies: List[List[ast.stmt]] = []
        elif isinstance(s, ast.ClassDef):
            heads, bodies = [*s.decorator_list, *s.bases, *[k.value for k in s.keywords]], []
        else:
            under = [*getattr(s, "handlers", []), *getattr(s, "cases", [])]
            bodies = [b for x in [s, *under] for f in ("body", "orelse", "finalbody") for b in [getattr(x, f, None)] if b]
            within = {id(x) for b in bodies for x in b} | {id(x) for x in under}
            heads = [s] if not bodies else [k for x in [s, *under] for k in ast.iter_child_nodes(x) if id(k) not in within]
            for h in heads if bodies else ():
                into |= {n.id for n in ast.walk(h) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} if h else set()
            into |= {h.name for h in getattr(s, "handlers", []) if h.name}
        for h in heads:
            if h is not None:
                self._ask(h, who, line, hidden)
        if isinstance(s, ast.ClassDef):
            local: Set[str] = set()
            for x in s.body:
                self._step(x, who, line, local, local)
        if isinstance(s, ast.If) and ast.unparse(s.test).split(".")[-1] == "TYPE_CHECKING":
            bodies = [s.orelse]                     # what a type checker alone imports is not there
        for b in bodies:
            for x in b:
                self._step(x, who, line, into, hidden)
        into |= set() if bodies else self._bound(s)

    def _ask(self, n: ast.AST, who: str, line: int, hidden: Set[str]) -> None:
        asked = {(a, b) for a, b in self._names(n) if a not in hidden}
        todo, seen = [a for a, _b in asked if a in self.inside], set()
        while todo:
            name = todo.pop()
            if name not in seen:
                seen.add(name)
                asked |= self.asks[name]
                todo += [a for a, _b in self.asks[name] if a in self.inside]
        self.early += [(line, who, b) for a, b in sorted(asked) if a not in self.have]


def _asks_by_name(s: ast.stmt) -> Iterator[Tuple[str, Optional[str]]]:
    """`globals()`, `vars()`, `sys.modules[…]` in a statement, with the name
    asked for there when it stands there as a string."""
    up = {id(k): n for n in ast.walk(s) for k in ast.iter_child_nodes(n)}
    for n in ast.walk(s):
        if isinstance(n, ast.Import) and {a.name for a in n.names} & {"gateway", "__main__"} or isinstance(
                n, ast.Attribute) and n.attr in ("__globals__", "f_globals") or isinstance(
                n, ast.Constant) and n.value in ("gateway", "__main__") and "modules" in ast.unparse(up.get(id(n), n)):
            yield ast.unparse(n), None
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

class _Said(ast.NodeTransformer):
    """Puts what a quoted type says in the string's place."""

    def __init__(self, says: Dict[int, ast.expr]) -> None:
        self.says = says

    def visit_Constant(self, node: ast.Constant) -> ast.expr:
        return self.says.get(id(node), node)


def _plain(stmt: ast.stmt, means: Dict[str, str]) -> str:
    """Its tree; a type in quotes is the type it says. What may be a value, or
    does something when it is worked out, stays the string it is."""
    stmt = copy.deepcopy(stmt)
    while says := {id(c): said for c, said, sure in _quoted(stmt, means) if sure and _only_names(said, means)}:
        _Said(says).visit(stmt)
    return ast.dump(stmt)


def _unknown_types(text: str) -> Set[Tuple[str, str]]:
    """{(who, the name)}: a quoted type names what its file does not have on
    its own level (`if TYPE_CHECKING:` is that level)."""
    gs, tree = gd._source(), ast.parse(text)
    have, means = gs._binds(tree)[0] | set(dir(builtins)), _meanings(tree)
    return {((gs.bound(s) or [_short(s)])[0], n) for s in tree.body for n in _type_names(s, means) - have}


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


_NOT_TOLD_APART = ("as one text they are the same", ": defined by ", "a class body binds and reads")


def proof(before: Dict[str, str], after: Dict[str, str], tests: Dict[str, str]) -> List[str]:
    """What of the change is no move."""
    gs = gd._source()
    b, a = gs.Joined(before), gs.Joined(after)
    out = [f"view: {f}" for f in a.faults()]
    # what was two names before and is one in the joined text cannot be told apart below
    out += [f"view before: {f}" for f in b.faults() if any(w in f for w in _NOT_TOLD_APART)]

    rb, ra = _reads(before), _reads(after)
    out += [f"reads another: {who}: {n} is {' or '.join(sorted(ra[who, n]))}" for who, n in sorted(rb.keys() & ra.keys()) if rb[who, n] != ra[who, n]]
    had = {file: _Has(text_).means for file, text_ in before.items()}
    out += [f"`import *`: which names it brings is not in {file}" for file, text_ in after.items() if "*" in _Has(text_).means]
    out += _moved_onto_a_condition(before, after)
    out += [f"{file} had another: {n}" for n, files in sorted(a.owners().items()) for file in files
            if n in had.get(file, {}) and file not in b.owners().get(n, [])]

    means = {id(j): _meanings(j.tree) for j in (b, a)}

    def split(j):
        named, other = {}, collections.Counter()
        said: Dict[str, str] = {}
        for s in j.tree.body:
            if isinstance(s, (ast.Import, ast.ImportFrom)):
                continue
            names = tuple(gs.bound(s))
            if names:
                for n in names:
                    named[n] = named.get(n, "") + _plain(s, means[id(j)])
            elif not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)):   # a docstring is no statement
                other[_plain(s, means[id(j)])] += 1
                said[_plain(s, means[id(j)])] = _short(s)
        return named, other, said
    nb, ob, sb = split(b)
    na, oa, sa = split(a)
    out += [f"gone: {n}" for n in sorted(set(nb) - set(na))]
    out += [f"new: {n}" for n in sorted(set(na) - set(nb))]
    out += [f"changed: {n}" for n in sorted(set(na) & set(nb)) if na[n] != nb[n]]
    out += [f"statement gone: {sb[k]}" for k in (ob - oa)] + [f"statement new: {sa[k]}" for k in (oa - ob)]
    # as one text a part's name is cut everywhere, so what an f-string says is
    # compared file by file
    fb, fa = (sum((_f_texts(ast.parse(t)) for t in files.values()), collections.Counter()) for files in (before, after))
    out += [f"an f-string says something else: {n or 'a statement'}: {''.join(t)!r}" for n, t in fa - fb]
    # what runs at the import, in its order
    runs = [_running(j.tree.body, gs) for j in (b, a)]
    order = [[_plain(s, means[id(j)]) for s in r] for j, r in zip((b, a), runs)]
    text = {_plain(s, means[id(j)]): _short(s) for j, r in zip((b, a), runs) for s in r}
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
    out += [f"imported twice: {file}: {n}" for file, text_ in after.items() for n in sorted(_twice(text_) - _twice(before.get(file, "")))]
    # … and what its types in quotes name
    was_unknown = set().union(*map(_unknown_types, before.values()))
    out += [f"type unknown: {file}: {who} says {n}" for file, text_ in after.items() for who, n in sorted(_unknown_types(text_) - was_unknown)]
    was, now = b.owners(), a.owners()
    moved = {n for n in now if n in was and now[n] != was[n]}
    deps = gd.Deps(after)
    for s in a.tree.body:
        names = gs.bound(s)
        out += [f"unclear type: {(names or [_short(s)])[0]} says {c.value!r}" for c, says, sure in _quoted(s, means[id(a)])
                if not sure and _named(says, means[id(a)]) & moved]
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
