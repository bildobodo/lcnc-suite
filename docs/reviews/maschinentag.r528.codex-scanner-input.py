#!/usr/bin/env python3
"""F-FLOOD input: how many operator messages (MSG / DEBUG / ABORT) each
bundled routine can emit BEFORE its first queue buster — the messages task
issues in the same cycle as the command that started it, i.e. before the
echo the binding's emcSendCommand waits for (emcmodule.cc:233–248).

Queue busters (2.9.4 interp_execute.cc:319–326 and the flags behind them):
G38.2–G38.5 (probe_flag, interp_convert.cc:3905), M66 (input_flag, :3331/:3342),
M6 (toolchange, :5615), M61 (:3398), G10 L0 (:3706). A remapped code (INI
REMAP ngc=…) and `o<name> call` are followed into their files.

Static and conservative: an if takes its worst branch; a loop whose body
emits before any buster counts × its literal repeat count, a `while` with
such a body is UNBOUNDED. Usage: msgs_before_buster.py <repo root>"""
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
                node = {"kind": kw, "n": n, "branches": [[]]}
                stack[-1].append(("block", node))
                stack.append(node["branches"][0])
                kinds.append(node)
                continue
            if kw in ("elseif", "else") and kinds and kinds[-1]["kind"] == "if":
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
        if BUSTER.search(low):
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
                    if len(node["branches"]) == 1:
                        cont.append(0)       # the path that skips the if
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
                        return count + c, True, notes
                    if c:
                        reps = node["n"]
                        if reps is None:
                            notes.append(f"{node['kind']} emits {c} per iteration before any buster: UNBOUNDED")
                            count += UNB
                        else:
                            count += c * reps
        return count, False, notes


def main(argv):
    root = Path(argv[1])
    dirs = [root / "subroutines/probe_basic", root / "subroutines/tool_length_probe",
            root / "subroutines/surfacemap", root / "examples/sim_config/twp/remap_subs"]
    lib = Lib([d for d in dirs if d.is_dir()])
    rows = []
    for name in sorted(lib.files):
        c, t, notes = lib.sub(name)
        rows.append((c, name, t, sorted(set(n for n in notes if n != "return"))))
    for c, name, t, notes in sorted(rows, key=lambda r: (-r[0], r[1])):
        shown = "UNBOUNDED" if c >= UNB else str(c)
        print(f"{shown:>9}  {name:40s} {'buster' if t else 'no buster'}  {'; '.join(notes)[:120]}")


if __name__ == "__main__":
    main(sys.argv)
