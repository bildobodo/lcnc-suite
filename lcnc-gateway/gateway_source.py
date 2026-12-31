"""The gateway's source as ONE text, whatever file a part of it lives in
(refactoring R0; Codex R857 MT857-01).

The guards that read `gateway.py` look for places: who calls a write, who
takes a lock, who starts a thread. Moved to a file of its own, such a place
would drop out of their sight without a word. So they read `text()`: the
parts of the gateway — `gateway.py` and every `gw_*.py` beside it — put
together, each part where the first import runs it, with `gw_core.name`
written as `name`. A move changes nothing in it; a new place shows.

That holds under three rules, and `faults()` says where one is broken: a name
is defined by one part alone; a part is imported as a module, never `from` it;
the module object is used for nothing but its names.

For tests and tools; the running gateway does not import it."""
from __future__ import annotations

import ast
import bisect
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple, Union

HERE = Path(__file__).resolve().parent
ROOT_PART = "gateway.py"
PREFIX = "gw_"

#: the parts from the bottom up: one may use those before it, never one after
#: it. `gateway.py` is the edge, above all of them.
LAYERS: Tuple[str, ...] = ("gw_halview.py", "gw_phase.py", "gw_link.py", "gw_facts.py", "gw_machine.py", "gw_state.py", "gw_instance.py",
                           "gw_coords.py", "gw_toolsetter.py", "gw_start.py", "gw_lane.py", "gw_drift.py",
                           "gw_sources.py", "gw_settings.py", "gw_files.py", "gw_turn.py", "gw_regain.py", "gw_tools.py",
                           "gw_params.py", "gw_zeros.py", "gw_g30.py",
                           "gw_preview.py", "gw_scan.py", "gw_cal.py", "gw_plane.py", "gw_points.py", "gw_local.py")

_Fn = (ast.FunctionDef, ast.AsyncFunctionDef)
_IN_A_STRING = re.compile(r"\w+(\.\w+)*$")


def is_part(filename: str) -> bool:
    """A frame's `co_filename`, a path or a bare name: the gateway's own code?"""
    base = str(filename).replace("\\", "/").rsplit("/", 1)[-1]
    return base == ROOT_PART or (base.startswith(PREFIX) and base.endswith(".py"))


def sources() -> Dict[str, str]:
    """{file: text} as it lies on the disk — tests replace this."""
    return {p.name: p.read_text(encoding="utf-8")
            for p in sorted(HERE.glob("*.py")) if is_part(p.name)}


class _Part:
    """One file: its tree, what it binds to other parts, and where."""

    def __init__(self, name: str, text: str, parts: Set[str]) -> None:
        self.name, self.text, self.tree = name, text, ast.parse(text, name)
        self.defs: List[str] = [n for s in self.tree.body for n in bound(s)]
        self.faults: List[str] = []
        #: statements that import a part: node → the part
        self.imports: List[Tuple[ast.stmt, str]] = []
        #: what a name imported from elsewhere means: name → the import
        self.outside: Dict[str, str] = {}
        for s in self.tree.body:
            if isinstance(s, (ast.Import, ast.ImportFrom)):
                self.outside.update({k: v for k, v in imported(s).items() if v.split(" ")[-1] + ".py" not in parts})
        #: `alias.name` that stands for a part's own name
        self.uses: List[Tuple[ast.Attribute, str]] = []
        self._parts = parts
        self._look(self.tree, {}, set(), top=True)

    def _module(self, dotted: str) -> Optional[str]:
        return f"{dotted}.py" if f"{dotted}.py" in self._parts else None

    def _look(self, scope: ast.AST, outer: Dict[str, str], locals_: Set[str], top: bool = False) -> None:
        """`scope`'s own statements, then the functions inside it. A name
        bound here to anything else hides the module of an outer scope;
        `locals_` are the names the functions around it bind."""
        own: List[ast.AST] = []
        inner: List[ast.AST] = []
        todo = _inside(scope)
        while todo:
            n = todo.pop()
            own.append(n)
            if isinstance(n, (*_Fn, ast.Lambda, *_Comp)):
                inner.append(n)
                todo.extend(_out_here(n))
                continue
            todo.extend(ast.iter_child_nodes(n))
        modules: Dict[str, str] = {}
        others: Set[str] = set()
        if isinstance(scope, _Scope):
            a = scope.args
            others |= {x.arg for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, *([a.vararg] if a.vararg else []),
                                       *([a.kwarg] if a.kwarg else [])]}
        for n in own:
            if getattr(n, "type_params", None):
                self._fault(n, "type parameters: whose name is meant in there is not followed")
            if isinstance(n, ast.Import):
                for al in n.names:
                    part = self._module(al.name)
                    if part is None:
                        others.add((al.asname or al.name).split(".")[0])
                        continue
                    modules[al.asname or al.name] = part
                    if len(n.names) > 1:
                        self._fault(n, "a part imported in one line with others")
                    self.imports.append((n, part))
            elif isinstance(n, ast.ImportFrom):
                part = self._module(n.module or "")
                if part is not None:
                    self._fault(n, f"`from {n.module} import …`: a copy no test's replacement reaches")
                others |= {al.asname or al.name for al in n.names}
            elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                others.add(n.id)
            elif isinstance(n, (*_Fn, ast.ClassDef)):
                others.add(n.name)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                others.add(n.name)
            elif isinstance(n, _Comp):
                others |= _through_a_comprehension(n)
            others |= set(_in_a_pattern(n))
        if isinstance(scope, _Comp):
            others -= _through_a_comprehension(scope)
        for name in sorted(set(modules) & others):
            self._fault(scope, f"`{name}` is a part and something else in one scope")
        here = {**{k: v for k, v in outer.items() if k not in others}, **modules}
        taken = set()
        locals_ = locals_ if top else locals_ | others
        for n in own:
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in here:
                taken.add(id(n.value))
                self.uses.append((n, here[n.value.id]))
                if n.attr in locals_:
                    self._fault(n, f"`{n.value.id}.{n.attr}` beside a local `{n.attr}`: as one text they are the same")
                if not isinstance(n.ctx, ast.Load):
                    self._fault(n, f"`{n.value.id}.{n.attr}` set from outside: a value is rebound where it lives")
        for n in own:
            if isinstance(n, ast.Name) and n.id in here and id(n) not in taken and isinstance(n.ctx, ast.Load):
                self._fault(n, f"`{n.id}` itself handed on: whose name is asked there is not to be seen")
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and _IN_A_STRING.match(n.value) and self._module(
                    n.value.split(".")[0]) not in (None, ROOT_PART):
                self._fault(n, "a part named in a string")
        for n in inner:
            if isinstance(n, _Comp):
                self._look(n, here, locals_)
                continue
            within: Any = n.body  # type: ignore[attr-defined]  # a lambda's is one expression
            body = ast.Module(body=within if isinstance(within, list) else [ast.Expr(within)], type_ignores=[])
            holder = _Scope(n, body)
            self._look(holder, here, locals_)

    def _fault(self, n: ast.AST, what: str) -> None:
        self.faults.append(f"{self.name}:{getattr(n, 'lineno', 1)}: {what}")


class _Scope(ast.AST):
    """A function's inside alone, with its arguments."""
    _fields = ("body",)

    def __init__(self, fn: ast.AST, body: ast.Module) -> None:
        super().__init__()
        self.body, self.args, self.lineno = body, fn.args, getattr(fn, "lineno", 1)  # type: ignore[attr-defined]


def _word(n: Union[ast.Name, ast.Attribute, ast.alias]) -> str:
    return n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else n.name


def _in_a_pattern(n: ast.AST) -> List[str]:
    """The name a `case` binds here: it stands as text, not as a Name
    (Codex R873 MT-I389)."""
    kind = {"MatchAs": "name", "MatchStar": "name", "MatchMapping": "rest"}.get(type(n).__name__)
    name = getattr(n, kind) if kind else None
    return [name] if name else []


_Comp = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _out_here(n: ast.AST) -> List[ast.AST]:
    """What of a function, a class or a comprehension runs in the scope around
    it: defaults, decorators, annotations, bases — and the first `in …`."""
    if isinstance(n, _Comp):
        return [n.generators[0].iter]
    out: List[ast.AST] = list(getattr(n, "decorator_list", []))
    if isinstance(n, ast.ClassDef):
        return [*out, *n.bases, *[k.value for k in n.keywords]]
    assert isinstance(n, (*_Fn, ast.Lambda))
    g = n.args
    return [*out, *g.defaults, *[d for d in g.kw_defaults if d],
            *[x.annotation for x in (*g.posonlyargs, *g.args, *g.kwonlyargs, g.vararg, g.kwarg) if x and x.annotation],
            *([n.returns] if not isinstance(n, ast.Lambda) and n.returns else [])]


def _inside(scope: ast.AST) -> List[ast.AST]:
    """… and what runs in it."""
    if not isinstance(scope, _Comp):
        return list(ast.iter_child_nodes(scope))
    first, *more = scope.generators
    said = [scope.key, scope.value] if isinstance(scope, ast.DictComp) else [scope.elt]
    return [*said, first.target, *first.ifs, *more]


def _through_a_comprehension(comp: ast.AST) -> Set[str]:
    """What a `:=` in a comprehension binds: a name of the scope around it."""
    out: Set[str] = set()
    todo = list(ast.iter_child_nodes(comp))
    while todo:
        n = todo.pop()
        if isinstance(n, ast.NamedExpr):
            out.add(n.target.id)
        todo.extend(_out_here(n) if isinstance(n, ast.Lambda) else ast.iter_child_nodes(n))
    return out


def imported(stmt: ast.stmt) -> Dict[str, str]:
    """{name: what it is} of an import statement."""
    if isinstance(stmt, ast.Import):
        return {a.asname or a.name.split(".")[0]: a.name if a.asname else a.name.split(".")[0] for a in stmt.names}
    if isinstance(stmt, ast.ImportFrom):
        return {a.asname or a.name: f"{'.' * stmt.level}{stmt.module or ''}:{a.name}" for a in stmt.names}
    return {}


def bound(stmt: ast.stmt) -> List[str]:
    """The names a module's statement binds (imports are no definitions)."""
    out: List[str] = []
    todo: List[ast.AST] = [stmt]
    while todo:
        n = todo.pop()
        if isinstance(n, (*_Fn, ast.ClassDef)):
            out.append(n.name)
        if isinstance(n, _Comp):
            out += sorted(_through_a_comprehension(n))
        if isinstance(n, (*_Fn, ast.ClassDef, ast.Lambda, *_Comp)):
            todo.extend(_out_here(n))
            continue
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.append(n.id)
        out += _in_a_pattern(n)
        todo.extend(ast.iter_child_nodes(n))
    return out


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
        todo = _inside(scope)
    while todo:
        n = todo.pop()
        if isinstance(n, (*_Fn, ast.ClassDef, ast.Lambda, *_Comp)):
            inner.append(n)
            if isinstance(n, (*_Fn, ast.ClassDef)):
                own.add(n.name)
            if isinstance(n, _Comp):
                own |= _through_a_comprehension(n)
            todo += _out_here(n)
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
            own |= set(_in_a_pattern(n))
            todo += list(ast.iter_child_nodes(n))
    if isinstance(scope, _Comp):
        own -= _through_a_comprehension(scope)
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


def twice_meant(tree: ast.AST) -> List[Tuple[int, str]]:
    """(line, name) a class body binds and reads: `step = step` in there reads
    the module's `step`, then its own — which one is not followed."""
    out: List[Tuple[int, str]] = []
    for c in ast.walk(tree):
        if isinstance(c, ast.ClassDef):
            own, _declared, _inner, names = _binds(c)
            out += sorted({(n.lineno, n.id) for n in names if n.id in own and isinstance(n.ctx, ast.Load)})
    return out


class _Piece(NamedTuple):
    line: int       # its first line in the joined text
    part: str
    first: int      # … and in its own file


class Joined:
    """The parts put together: `text`, its `tree`, and the way back."""

    def __init__(self, files: Optional[Dict[str, str]] = None) -> None:
        files = sources() if files is None else files
        self.parts = {name: _Part(name, text, set(files)) for name, text in files.items()}
        self._pieces: List[_Piece] = []
        self._out: List[str] = []
        self._line = 1
        self._told: Set[str] = set()
        self._tell(ROOT_PART)
        self.never_imported = sorted(set(files) - self._told)
        for name in self.never_imported:
            self._tell(name)
        self.text = "".join(self._out)
        self.tree = ast.parse(self.text, ROOT_PART) if len(files) > 1 else self.parts[ROOT_PART].tree

    def _emit(self, part: str, first: int, text: str) -> None:
        if not text:
            return
        self._pieces.append(_Piece(self._line, part, first))
        self._out.append(text)
        self._line += text.count("\n")

    def _tell(self, name: str) -> None:
        self._told.add(name)
        p = self.parts[name]
        lines = _without(p)
        top = {id(s) for s in p.tree.body}
        at = 0
        for node, part in sorted(p.imports, key=lambda i: i[0].lineno):
            if id(node) not in top or part in self._told:
                continue                    # inside a function, or told already
            self._emit(name, at + 1, "".join(lines[at:node.lineno]))
            at = node.lineno
            self._tell(part)
        rest = "".join(lines[at:])
        self._emit(name, at + 1, rest if rest.endswith("\n") or not rest else rest + "\n")

    def where(self, line: int) -> str:
        """`file:line` of a line of the joined text."""
        p = self._pieces[bisect.bisect_right([x.line for x in self._pieces], line) - 1]
        return f"{p.part}:{p.first + line - p.line}"

    def owners(self) -> Dict[str, List[str]]:
        """{name: the parts that define it}."""
        out: Dict[str, List[str]] = {}
        for name, p in self.parts.items():
            for d in dict.fromkeys(p.defs):
                out.setdefault(d, []).append(name)
        return out

    def faults(self) -> List[str]:
        """Where this view does not hold — and what breaks the hierarchy."""
        out = [f for p in self.parts.values() for f in p.faults]
        owners = self.owners()
        out += [f"{name}: defined by {' and '.join(by)}" for name, by in sorted(owners.items()) if len(by) > 1]
        means: Dict[str, Dict[str, List[str]]] = {}
        for name, p in self.parts.items():
            for k, what in p.outside.items():
                means.setdefault(k, {}).setdefault(what, []).append(name)
            out += [f"{k}: {name} imports it, {' and '.join(owners[k])} defines it" for k in p.outside
                    if k in owners and owners[k] != [name]]
        out += [f"{k}: one name for {' and '.join(sorted(m))}" for k, m in sorted(means.items()) if len(m) > 1]
        out += [f"{name}: no part imports it" for name in self.never_imported]
        future = {name: sorted(k for k, v in p.outside.items() if v.startswith("__future__:")) for name, p in self.parts.items()}
        out += [f"{name}: its `from __future__` lines are not gateway.py's" for name in self.parts if future[name] != future[ROOT_PART]]
        order = [*LAYERS, ROOT_PART]
        out += [f"{name}: not in LAYERS" for name in sorted(self.parts) if name not in order]
        out += [f"{name}: in LAYERS, but no such file" for name in LAYERS if name not in self.parts]
        # each part finds its own names itself; as one text they look found
        alien = {k for p in self.parts.values() for k in [*p.defs, *p.outside]}
        for name, p in self.parts.items() if len(self.parts) > 1 else ():
            has = {*p.defs, *p.outside, *[a.asname or a.name for node, _part in p.imports for a in getattr(node, "names", [])]}
            out += [f"{name}:{n.lineno}: `{n.id}` is not here" for n in of_the_module(p.tree) if n.id in alien - has]
        for name, p in self.parts.items():
            out += [f"{name}:{line}: a class body binds and reads `{n}`, which the module has too"
                    for line, n in twice_meant(p.tree) if n in owners or n in p.outside]
        rank = {name: i for i, name in enumerate(order)}
        for name, p in self.parts.items():
            for node, part in p.imports:
                if rank.get(part, -1) >= rank.get(name, len(order)):
                    out.append(f"{name}:{node.lineno}: imports {part}, which stands above it")
            for use, part in p.uses:
                if part not in owners.get(use.attr, []):
                    out.append(f"{name}:{use.lineno}: {part} defines no `{use.attr}`")
            for fn in ast.walk(p.tree):
                if name != ROOT_PART and isinstance(fn, (ast.Name, ast.Attribute, ast.alias)) and _word(fn) in ("FastAPI", "APIRouter"):
                    out.append(f"{name}: a route outside gateway.py, where the page's tests read them (viteProxyCoverage.test.ts)")
                if isinstance(fn, ast.Global):
                    out += [f"{name}:{fn.lineno}: `global {g}`, whose value is not here"
                            for g in fn.names if g not in p.defs]
        return sorted(set(out))


def _without(p: _Part) -> List[str]:
    """The part's lines with every `gw_core.name` written as `name`."""
    lines = p.text.splitlines(keepends=True)
    cuts: Dict[int, List[Tuple[int, int]]] = {}
    for use, _part in p.uses:
        v, end = use.value, use.end_col_offset
        if use.lineno != use.end_lineno or end is None:
            p._fault(use, "a part's name over two lines")
            continue
        cuts.setdefault(use.lineno, []).append((v.col_offset, end - len(use.attr.encode())))
    for line, spans in cuts.items():
        raw = lines[line - 1].encode()
        for a, b in sorted(set(spans), reverse=True):
            raw = raw[:a] + raw[b:]
        lines[line - 1] = raw.decode()
    return lines


_last: List[Tuple[Dict[str, str], Joined]] = []


def joined() -> Joined:
    """The gateway as it lies on the disk (read each time, parsed once)."""
    files = sources()
    if not _last or _last[0][0] != files:
        _last[:] = [(files, Joined(files))]
    return _last[0][1]


def text() -> str:
    return joined().text


def tree() -> ast.Module:
    """Shared by everyone who asks: read it, do not change it."""
    return joined().tree


def the(name: str) -> ast.stmt:
    """The one statement that defines `name`, in whatever part."""
    [found] = [s for s in tree().body if name in bound(s)]
    return found


def source_of(name: str) -> str:
    """The text of what defines `name`: `inspect.getsource` would give the
    part's own, where another part's names stand with their file."""
    found = the(name)
    first = min([found.lineno, *[d.lineno for d in getattr(found, "decorator_list", [])]])
    return "".join(text().splitlines(keepends=True)[first - 1:found.end_lineno])


def waits(node: ast.AST) -> List[int]:
    """The lines under `node` where a coroutine may let another run: each
    `await`, and what waits without the word (`async with` at both its ends,
    `async for` at each turn, an async comprehension)."""
    out: List[int] = []
    for n in ast.walk(node):
        if isinstance(n, (ast.Await, ast.AsyncFor, ast.AsyncWith)):
            out += [n.lineno, n.end_lineno or n.lineno]
        elif isinstance(n, ast.comprehension) and n.is_async:
            out += [n.target.lineno, n.iter.end_lineno or n.iter.lineno]
    return sorted(set(out))


def functions(node: ast.AST) -> Iterator[Tuple[str, ast.AST]]:
    """Every function and class under `node` with its dotted name."""
    todo: List[Tuple[str, ast.AST]] = [("", node)]
    while todo:
        at, n = todo.pop()
        for c in ast.iter_child_nodes(n):
            if isinstance(c, (*_Fn, ast.ClassDef)):
                name = f"{at}.{c.name}" if at else c.name
                yield name, c
                todo.append((name, c))
            else:
                todo.append((at, c))
