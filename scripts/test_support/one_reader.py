"""ONE reader of LinuxCNC's error channel (F-FLOOD MT528-05): err_reader.py.

A second reader in the same instance takes messages the gateway never sees
(a lost error, a lost probe result, a drain proven EMPTY over a message
someone else took). This finds every place that would open one: a use of
`error_channel` from the `linuxcnc` module under ANY name —

    import linuxcnc;            linuxcnc.error_channel()
    import linuxcnc as L;       L.error_channel()
    from linuxcnc import error_channel as ec;   ec()
    m = linuxcnc; m.error_channel()             (a plain rebinding)
    getattr(linuxcnc, "error_channel")          (a string attribute)
    __import__("linuxcnc").error_channel / importlib.import_module("linuxcnc")…

A type annotation (`e: linuxcnc.error_channel`) opens nothing and is not
counted. Used by the repo-wide guard (test_one_reader.py) and as the native
harnesses' preflight over the drivers they run (test_suite.py live,
native_run.py)."""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterable, List, Set

ATTR = "error_channel"
MODULE = "linuxcnc"


def _annotation_nodes(tree: ast.AST) -> Set[int]:
    ids: Set[int] = set()
    for node in ast.walk(tree):
        anns = []
        if isinstance(node, ast.arg) and node.annotation is not None:
            anns.append(node.annotation)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            anns.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            anns.append(node.annotation)
        for a in anns:
            ids.update(id(n) for n in ast.walk(a))
    return ids


def _is_module_expr(node: ast.AST, aliases: Set[str]) -> bool:
    """`linuxcnc` under an alias, `__import__("linuxcnc")`,
    `importlib.import_module("linuxcnc")`."""
    if isinstance(node, ast.Name):
        return node.id in aliases
    if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
            and node.args[0].value == MODULE:
        f = node.func
        return (isinstance(f, ast.Name) and f.id == "__import__") or \
               (isinstance(f, ast.Attribute) and f.attr == "import_module")
    return False


def source_problems(text: str, name: str = "<source>") -> List[str]:
    """Each place in `text` that opens (or names, outside an annotation) the
    error channel of the linuxcnc module, as "name:line: what"."""
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        return [f"{name}: not parsed ({e.msg}) — cannot prove it opens no error channel"]
    aliases: Set[str] = set()
    direct: Set[str] = set()
    changed = True
    while changed:                       # aliases may be bound in any order; rebindings chain
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == MODULE and (a.asname or a.name) not in aliases:
                        aliases.add(a.asname or a.name)
                        changed = True
            elif isinstance(node, ast.ImportFrom) and node.module == MODULE:
                for a in node.names:
                    if a.name in (ATTR, "*") and (a.asname or a.name) not in direct:
                        direct.add(a.asname or a.name)
                        changed = True
            elif isinstance(node, ast.Assign) and _is_module_expr(node.value, aliases):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id not in aliases:
                        aliases.add(t.id)
                        changed = True
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Attribute) \
                    and node.value.attr == ATTR and _is_module_expr(node.value.value, aliases):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id not in direct:
                        direct.add(t.id)
                        changed = True
    skip = _annotation_nodes(tree)
    out: List[str] = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Attribute) and node.attr == ATTR and _is_module_expr(node.value, aliases):
            out.append(f"{name}:{node.lineno}: {MODULE}.{ATTR}")
        elif isinstance(node, ast.Name) and node.id in direct and isinstance(node.ctx, ast.Load):
            out.append(f"{name}:{node.lineno}: {node.id} (= {MODULE}.{ATTR})")
        elif isinstance(node, ast.ImportFrom) and node.module == MODULE \
                and any(a.name == "*" for a in node.names):
            out.append(f"{name}:{node.lineno}: from {MODULE} import * (brings {ATTR})")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" \
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) \
                and node.args[1].value == ATTR and _is_module_expr(node.args[0], aliases):
            out.append(f"{name}:{node.lineno}: getattr({MODULE}, '{ATTR}')")
    return sorted(set(out), key=lambda s: (s.split(":")[0], int(s.split(":")[1]) if s.split(":")[1].isdigit() else 0))


def problems(paths: Iterable[Path]) -> List[str]:
    """The preflight over the files a harness will run."""
    out: List[str] = []
    for p in paths:
        p = Path(p)
        try:
            text = p.read_text(errors="replace")
        except OSError as e:
            out.append(f"{p}: not read ({e}) — cannot prove it opens no error channel")
            continue
        out += source_problems(text, str(p))
    return out
