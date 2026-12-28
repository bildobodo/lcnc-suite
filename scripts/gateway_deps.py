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
- `across`: no ring reaches from one subject into another — the goal of the
  whole refactoring (Codex R866). `SUBJECTS` says what belongs together; a
  part of its own is a subject. None is no proof that nothing is shared: see
  below for what it does not see.

It sees names. A value changed under another name (`box = x; box[k] = …`), by
a method of its own class, a function handed over as a value, and what a
string names it does not see; nor one that somebody else's function changes
(`heapq.heappush(x, …)`), nor state kept on a class by its name. So a value wrapped in an object with methods
(`_arrivals.estop_came()`) has no writers here: whose it is, its owner's file
says; and a hook handed down (`_hal_bridge.tell(…)`) is a call upward this
does not count.

    python3 -I scripts/gateway_deps.py            # the numbers, the knot
"""
from __future__ import annotations

import ast
import collections
import fnmatch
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


#: what the names still in gateway.py are about: `_scan_*` by how they begin,
#: the others by name. Only a name that shares a value with a writer, or a
#: ring, needs its place here (`subject` says which one has none).
SUBJECTS: Dict[str, str] = {
    "the command lane and the stops": "_cmd_blocking set_mode _send_jog_stop _begins _settling _settling_ends _cmds_machine_state "
                                      "_estop_hold _estop_holds_hal _hal_connected _arm_lease_timer _on_lease_timer _mode_ignored_seq "
                                      "_note_mode_ignored",
    "the soft limits": "_sl_* _move_off _servo_hist _servo_latest",
    "the status cycle": "_start_status_poller _status_watch_loop _status_watch_task _status_awaited _status_stands _watch_status "
                        "_status_poller _cycle_fault _reconnect_fails _shared_timing _idle_rest _poll_rest _next_poll_cycle "
                        "_poll_cycle _note_poll _poll_record",
    "the clients": "ws_endpoint _next_client_id _fb_scale _spindle_load_pin _log_timing _timing_log_* _ensure_halshow_loop _halshow_* "
                   "_cancel_bg_tasks _connection_ends _revoke _shutting_down lifespan _client_watch_* _start_client_watch _bg_tasks "
                   "register_bg_task _fanout_* _quiet_envelope_state _quiet_unencodable_traced",
    "the process": "_heartbeat_task _heartbeat_loop _hal_last_hb _lag_monitor_task _loop_tick_task _start_heartbeat _gc_* _read_rss_kb "
                   "_rss_read_warned _last_proc_stat _proc_stat_delta _message_task _start_message_reader _reader_task "
                   "_start_reader_recv_loop _estop_loop_* _devices_presence _note_device_presence",
    "the camera": "_camera_*",
    "work zeros": "_coord_* _take_coord_instance _reserved_*",
    "files and macros": "_nc_files_* get_nc_files_dir _forget_the_program_folder _source_lock _get_source_lock _macro_* _macros_* "
                        "_check_macro_folder _var_file_lock _get_var_file_lock",
    "tools": "_tool_* get_tool_tbl_path _forget_the_tool_table _reload_tool_table _book_tool_*",
    "the toolsetter's values": "_ts_*",
    "run from line": "_rfl_* _skip_flag_unknown _apply_probe_vars_detail",
    "the start": "_start_guard _cmds_mdi_and_frames _claim_start _keep_claims _release_start_claims _source_claims _asks _void_start_asks "
                 "_begin_run_basis _run_basis _run_seq _unverified_run_basis _load_proof_withdrawn _record_withdrawal",
    "the preview": "_dd_* _drift_decision _preview_*",
    "probing": "_scan_* _look_at_scan _map_session _surface_* _homing_sent _homings _was_homed _probe_turn* _cal_* _calibration_job "
               "_get_cal_lock _comp_answer _comp_halt_on",
}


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


class Across(NamedTuple):
    count: str                  # "writers" or "changers"
    names: Dict[str, str]       # subject -> its names in the group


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

    def together(self, by_what: Graph) -> List[List[str]]:
        """All that cannot be parted: every value with its functions in
        `by_what`, those of a ring as one."""
        up = {n: n for n in self.at}

        def find(n: str) -> str:
            while up[n] != n:
                n = up[n]
            return n
        for value, by in by_what.items():
            for f in sorted(by):
                up[find(f)] = find(value)
        for ring in rings({u: {find(w) for n in self.at if find(n) == u for w in self.uses[n]} - {u} for u in {find(n) for n in self.at}}):
            for u in ring[1:]:
                up[u] = ring[0]
        units: Dict[str, List[str]] = collections.defaultdict(list)
        for n in sorted(self.at):
            units[find(n)].append(n)
        return sorted(m for m in units.values() if len(m) > 1)

    def subject(self, name: str) -> str:
        """Its part, in gateway.py its line of SUBJECTS ("" — it has none)."""
        if self.part[name] != "gateway.py":
            return self.part[name]
        return next((s for s, words in SUBJECTS.items() for w in words.split() if fnmatch.fnmatchcase(name, w)), "")

    def across(self) -> List[Across]:
        """What reaches over the border of a subject: every group of either
        count, each with all its names under their subjects. The subjects
        alone would hide a second group between the same two (Codex R871)."""
        out = []
        for count, by in (("writers", self.writers), ("changers", self.changers)):
            for m in self.together(by):
                names: Dict[str, List[str]] = collections.defaultdict(list)
                for n in m:
                    names[self.subject(n) or "no subject"].append(n)
                if len(names) > 1 or "no subject" in names:
                    out.append(Across(count, {s: " ".join(names[s]) for s in sorted(names)}))
        return out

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
    for count, names in d.across():
        print(f"ACROSS ({count}) " + " + ".join(f"{s}: {n}" for s, n in names.items()))
    for a, to in d.edges().items():
        for b, names in to.items():
            print(f"{a} -> {b}: {len(names)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
