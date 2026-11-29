#!/usr/bin/env python3
"""F-FLOOD input: how many operator messages (MSG / DEBUG / ABORT) each
bundled routine can emit BEFORE its first queue buster — the messages task
issues in the same cycle as the command that started it, i.e. before the
echo the binding's emcSendCommand waits for (emcmodule.cc:233–248).

Queue busters (2.9.4 interp_execute.cc:319–326 and the flags behind them):
G38.2–G38.5 (probe_flag, interp_convert.cc:3905), M66 (input_flag, :3331/:3342),
M6 (toolchange, :5615), M61 (:3398), G10 L0 (:3706). A remapped code (INI
REMAP ngc=…) and `o<name> call` are followed into their files.

Static and conservative (v2, after Codex R528 MT528-04):
- a queue buster is looked for in the CODE only — a comment naming "M6" is none;
- an `if` without `else` (with or without `elseif`) keeps its skip path; a
  `while` / `repeat` may run zero times, so a buster in its body ends only
  the path that enters it (a `do` runs at least once);
- an if takes its worst branch; a loop whose body emits before any buster
  counts × its literal repeat count, a `while`/`do` with such a body is UNBOUNDED;
- besides the first section (messages before the first buster) it reports the
  ANY-SECTION bound: every message the routine can emit, callees included,
  loops multiplied or UNBOUNDED — no section between two busters exceeds it.
Not a general G-code prover: expressions are not evaluated.
Usage: msgs_before_buster.py <repo root> | --cases <codex results.json>"""
from __future__ import annotations

import re
import sys
from pathlib import Path

MSG = re.compile(r"\(\s*(msg|debug)\s*,", re.I)
ABORT = re.compile(r"\(\s*abort\s*,", re.I)
BUSTER = re.compile(r"(?<![a-z0-9.])(g\s*38\s*\.\s*[2-5]|m\s*0*66(?!\d)|m\s*0*6(?![0-9])|m\s*61(?!\d)"
                    r"|g\s*10\s*l\s*0(?![0-9.]))", re.I)
OWORD = re.compile(r"^\s*o\s*(<[^>]+>|\d+)\s*(sub|endsub|call|if|elseif|else|endif|while|endwhile|do|"
                   r"repeat|endrepeat|return|break|continue)\b(.*)$", re.I)
REMAPS = {"m600": "m600", "m601": "m601"}       # the shipped INIs (REMAP=M600 ngc=m600 …)
UNB = 10**6


def clean(line: str) -> str:
    line = re.sub(r"^\s*n\d+\s*", "", line, flags=re.I)
    if line.lstrip().startswith(";"):
        return ""
    return line.split(";", 1)[0] if not line.lstrip().lower().startswith(";py") else ""


def parse(lines):
    """A list of statements; blocks nested."""
    stack = [[]]
    kinds = []
    for raw in lines:
        line = clean(raw)
        if not line.strip():
            continue
        m = OWORD.match(line)
        if m:
            kw, rest = m.group(2).lower(), m.group(3)
            if kw in ("sub", "endsub", "break", "continue"):
                if kw == "endsub":
                    stack[-1].append(("return",))
                continue
            if kw == "call":
                stack[-1].append(("call", m.group(1).strip("<>").lower()))
                continue
            if kw == "return":
                stack[-1].append(("return",))
                continue
            if kw in ("if", "while", "do", "repeat"):
                n = None
                if kw == "repeat":
                    mm = re.match(r"\s*\[\s*(\d+)\s*\]", rest)
                    n = int(mm.group(1)) if mm else None
                node = {"kind": kw, "n": n, "branches": [[]], "has_else": False}
                stack[-1].append(("block", node))
                stack.append(node["branches"][0])
                kinds.append(node)
                continue
            if kw in ("elseif", "else") and kinds and kinds[-1]["kind"] == "if":
                if kw == "else":
                    kinds[-1]["has_else"] = True
                stack.pop()
                kinds[-1]["branches"].append([])
                stack.append(kinds[-1]["branches"][-1])
                continue
            if kw in ("endif", "endwhile", "endrepeat") or (kw == "while" and kinds and kinds[-1]["kind"] == "do"):
                if kinds:
                    stack.pop()
                    kinds.pop()
                continue
            continue
        low = line.lower()
        for code, ngc in REMAPS.items():
            if re.search(rf"(?<![a-z0-9]){code}(?!\d)", low):
                stack[-1].append(("call", ngc))
        if ABORT.search(line):
            stack[-1].append(("abort",))
        elif MSG.search(line):
            stack[-1].append(("msg",))
        if BUSTER.search(re.sub(r"\([^)]*\)", " ", low)):     # the code only, never a comment
            stack[-1].append(("buster",))
    return stack[0]


class Lib:
    def __init__(self, dirs):
        self.files = {}
        for d in dirs:
            for f in Path(d).glob("*.ngc"):
                self.files.setdefault(f.stem.lower(), f)
        self.memo = {}

    def sub(self, name, seen=()):
        if name in self.memo:
            return self.memo[name]
        f = self.files.get(name)
        if f is None or name in seen:
            return (0, False, ["unknown " + name] if f is None else [])
        res = self.walk(parse(f.read_text(errors="replace").splitlines()), seen + (name,))
        self.memo[name] = res
        return res

    def walk(self, stmts, seen):
        """(messages before the first buster, terminated, notes)"""
        count, notes = 0, []
        for st in stmts:
            if st[0] == "msg":
                count += 1
            elif st[0] == "abort":
                return count + 1, True, notes
            elif st[0] == "buster":
                return count, True, notes
            elif st[0] == "return":
                return count, True, notes + ["return"]
            elif st[0] == "call":
                c, t, n = self.sub(st[1], seen)
                count += c
                notes += n
                if t and "return" not in n:
                    return count, True, notes
            elif st[0] == "block":
                node = st[1]
                res = [self.walk(b, seen) for b in node["branches"]]
                if node["kind"] == "if":
                    term = [c for c, t, _ in res if t]
                    cont = [c for c, t, _ in res if not t]
                    for _c, _t, n in res:
                        notes += n
                    if not node["has_else"]:
                        cont.append(0)       # the path that takes no branch (no else)
                    if not cont:
                        return count + max(term), True, notes
                    best_term = max(term) if term else -1
                    if best_term > count + max(cont):
                        notes.append(f"a branch ends with {best_term} before its buster")
                    count += max(cont)
                    count = max(count, best_term)
                else:
                    c, t, n = res[0]
                    notes += n
                    if t:
                        if node["kind"] == "do" or (node["kind"] == "repeat" and (node["n"] or 0) >= 1):
                            return count + c, True, notes      # runs at least once: its buster ends the path
                        # may run zero times: the path past it continues unended
                        notes.append(f"a {node['kind']} with a buster may run zero times")
                        continue
                    if c:
                        reps = node["n"]
                        if reps is None:
                            notes.append(f"{node['kind']} emits {c} per iteration before any buster: UNBOUNDED")
                            count += UNB
                        else:
                            count += c * reps
        return count, False, notes


def total(lib, stmts, seen=()):
    """Every message the statements can emit (callees followed, if = worst
    branch, loops multiplied / UNBOUNDED) — a bound on ANY section."""
    n = 0
    for st in stmts:
        if st[0] in ("msg", "abort"):
            n += 1
        elif st[0] == "call":
            f = lib.files.get(st[1])
            if f is not None and st[1] not in seen:
                n += total(lib, parse(f.read_text(errors="replace").splitlines()), seen + (st[1],))
        elif st[0] == "block":
            node = st[1]
            sub = [total(lib, b, seen) for b in node["branches"]]
            if node["kind"] == "if":
                n += max(sub) if sub else 0
            elif sub and sub[0]:
                n += sub[0] * node["n"] if node["kind"] == "repeat" and node["n"] is not None else UNB
    return min(n, UNB)


def cases(path):
    """Codex R528's counterexamples: the first-section bound must reach the
    expected lower bound in every case."""
    import json
    import tempfile
    data = json.loads(Path(path).read_text())
    bad = 0
    with tempfile.TemporaryDirectory(prefix="flood-cases-") as d:
        for c in data:
            (Path(d) / (c["name"].lower() + ".ngc")).write_text(c["source"])
        lib = Lib([Path(d)])
        for c in data:
            first, _t, notes = lib.sub(c["name"].lower())
            anysec = total(lib, parse((Path(d) / (c["name"].lower() + ".ngc")).read_text().splitlines()))
            good = first >= c["expected_upper_bound_at_least"]
            bad += not good
            print(f"{'ok ' if good else 'BAD'} {c['name']:24s} first={first} any={anysec} "
                  f"expected>={c['expected_upper_bound_at_least']} {'; '.join(notes)}")
    return 1 if bad else 0


def main(argv):
    if len(argv) == 3 and argv[1] == "--cases":
        return cases(argv[2])
    root = Path(argv[1])
    dirs = [root / "subroutines/probe_basic", root / "subroutines/tool_length_probe",
            root / "subroutines/surfacemap", root / "examples/sim_config/twp/remap_subs"]
    lib = Lib([d for d in dirs if d.is_dir()])
    rows = []
    for name in sorted(lib.files):
        c, t, notes = lib.sub(name)
        anysec = total(lib, parse(lib.files[name].read_text(errors="replace").splitlines()), (name,))
        rows.append((c, anysec, name, t, sorted(set(n for n in notes if n != "return"))))
    print(f"{'first':>9} {'any-sect':>9}  routine")
    for c, a, name, t, notes in sorted(rows, key=lambda r: (-r[1], -r[0], r[2])):
        def show(v):
            return "UNBOUNDED" if v >= UNB else str(v)
        print(f"{show(c):>9} {show(a):>9}  {name:40s} {'buster' if t else 'no buster'}  {'; '.join(notes)[:110]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
