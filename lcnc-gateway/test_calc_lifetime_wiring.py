"""The begin hook's coverage (P2b-3, plan v4 — Codex R439/R440): every
command in COMMAND_GATES has an effect class, and every place the gateway
writes a parse input carries the begin — a static scan of the source, like
controlInventory (no gateway import: it would bind the live sim)."""
import ast
import pathlib
import re
import unittest

import gateway_source
from command_policy import COMMAND_EFFECTS, COMMAND_GATES, command_effect

HERE = pathlib.Path(__file__).resolve().parent
SRC, TREE = gateway_source.text(), gateway_source.tree()
CLASSES = {"input_action", "drift_only", "none"}
#: writers that need no begin of their own, each with its reason
EXEMPT = {
    "_publish_no_replace": "the helper itself — its caller (_commit) begins before it",
    "_safe_unlink": "a temp file's cleanup — never a published program or macro",
}


def _functions():
    """Every function (nested ones too) with its source text. The lines are
    split once: `ast.get_source_segment` splits the whole source per call, and
    character by character before Python 3.13 — 0.19 s each on Debian 12, for
    every function of gateway.py."""
    lines = SRC.splitlines(keepends=True)
    for node in ast.walk(TREE):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            text = "".join(lines[node.lineno - 1:node.end_lineno])
            tail = len(lines[node.end_lineno - 1].encode()) - node.end_col_offset
            yield node, text.encode()[node.col_offset:len(text.encode()) - tail].decode()


FUNCTIONS = list(_functions())


def functions():
    return FUNCTIONS


def innermost_holding(pattern: str):
    """The innermost functions whose source holds `pattern` (a nested
    function's text is in its parent's too: the parent is dropped)."""
    hits = [(n, s) for n, s in functions() if re.search(pattern, s)]
    return [(n, s) for n, s in hits
            if not any(o is not n and o.lineno >= n.lineno and o.end_lineno <= n.end_lineno
                       for o, _ in hits)]


class TestEveryCommandHasAnEffect(unittest.TestCase):
    def test_the_two_lists_are_one(self):
        self.assertEqual(set(COMMAND_EFFECTS), set(COMMAND_GATES), "every gated command classified, no other")

    def test_the_classes(self):
        self.assertEqual(set(COMMAND_EFFECTS.values()) - CLASSES, set())
        self.assertIsNone(command_effect("get_tool_table"), "a read-only query has none")

    def test_by_effect_not_by_name(self):
        """The routines, the frames, the table and the mode switch write a
        parse input; a start is the AUTO exception; jogs and homing move the
        machine (the drift edges see them)."""
        for cmd in ("mdi", "run_macro", "probe_run", "tool_measure", "set_params", "touchoff", "set_g30",
                    "read_g30", "save_tool", "set_mode", "load_file", "unload_file"):
            self.assertEqual(COMMAND_EFFECTS[cmd], "input_action", cmd)
        for cmd in ("auto_run", "cycle_start", "auto_step", "abort", "estop", "spindle_forward"):
            self.assertEqual(COMMAND_EFFECTS[cmd], "none", cmd)
        for cmd in ("jog_cont", "home", "confirm_tool_change"):
            self.assertEqual(COMMAND_EFFECTS[cmd], "drift_only", cmd)


class TestTheBeginIsAtEveryWriter(unittest.TestCase):
    def test_cmd_blocking_begins_right_before_the_write(self):
        """The one NML path: the observer pending first, the admission and
        the second Link check, then the generation, then the write, then the
        serial booked — in this order in _cmd_blocking's write thread."""
        (_n, src), = [(n, s) for n, s in functions() if n.name == "_cmd_blocking"]
        order = ["input_write_class(command.name", "obs = (_actions.begin(", "refused = admit()",
                 "if not _link_is_current(conn):\n                    _refused_before()",
                 "_calc_gen.began(command.name)", "getattr(conn.cmd, command.name)(*args)",
                 "_actions.failed(obs)", "_actions.sent(obs, getattr(conn.cmd, \"serial\", None), conn.seq)"]
        at = [src.find(s) for s in order]
        self.assertTrue(all(i >= 0 for i in at), dict(zip(order, at)))
        self.assertEqual(at, sorted(at), "the order")

    def test_no_nml_write_bypasses_cmd_blocking(self):
        """mdi, mode, the synch and the table reload reach the controller only
        through _cmd_blocking (its classification decides the begin — a
        switch to MANUAL invalidates nothing by its target, never by a
        caller's exemption)."""
        bypass = re.findall(r"\.cmd\.(?:mdi|mode|task_plan_synch|load_tool_table)\(|command\.(?:mdi|mode|task_plan_synch|load_tool_table)\([^)]",
                            SRC)
        self.assertEqual(bypass, [])

    def test_every_file_writer_begins(self):
        """The tool table, the parameter file, a program's and a macro's
        publish or delete: each writer's function begins right before. A
        publish or a delete may resolve its effect's paths earlier (before
        its admission, Codex R471 MT-I35) — `effect = …`, entered `with
        effect:` right before the change."""
        for pattern, hook in ((r"\bwrite_tool_table\(", "with _file_effect("),
                              (r"_publish_no_replace\(tmp, dest_path\)", "with _file_publish_effect("),
                              (r"os\.replace\(tmp, dest_path\)", "with _file_publish_effect("),
                              (r"os\.unlink\(path\)\n", "with _file_publish_effect(")):
            hits = innermost_holding(pattern)
            self.assertTrue(hits, pattern)
            for n, s in hits:
                if n.name in EXEMPT:
                    continue

                prepared = hook.replace("with ", "effect = ", 1) in s and "with effect:" in s
                if prepared:
                    self.assertLess(s.index("with effect:"), re.search(pattern, s).start(), n.name)
                self.assertTrue(hook in s or prepared, f"{n.name} writes ({pattern}) without its begin")

    def test_the_parameter_file_writer_is_wrapped(self):
        """Every write of the parameter file goes through the wrapper that
        begins (_var_file_write_began); the alias' own line excepted."""
        refs = [m.start() for m in re.finditer(r"_write_var_file_updates", SRC)]
        (_n, wrap), = [(n, s) for n, s in functions() if n.name == "_var_file_write_began"]
        w0 = SRC.find(wrap)
        alias = SRC.find("_write_var_file_updates = _status_runtime_mod.write_var_file_updates")
        for r in refs:
            self.assertTrue(r == alias or w0 <= r < w0 + len(wrap) or SRC[r - 30:r].count("#"),
                            f"a parameter-file write outside the wrapper at offset {r}: {SRC[r - 60:r + 40]!r}")

    def test_every_queue_hold_ends(self):
        """A leaked hold stops every idle parse for good (Fable): the hold
        is taken only after the queue-full refusal, and released on the
        supersede by a stop, on the disconnect drop and when its handler task
        ends — however it ends."""
        i_full, i_hold = SRC.find('_not_run(client, msg, f"Command queue full'), SRC.find("_actions.hold(str(_rcmd)")
        self.assertTrue(0 < i_full < i_hold, "the hold after the queue-full refusal")
        self.assertEqual(SRC.count("_actions.hold("), 1, "one place takes a queue hold")
        # central Abort: the supersede is the stop arrival's, for EVERY
        # connection's queue (_stop_arrival); a stop handed to a closed
        # connection's orphan task ends its hold when it ran
        # an ended connection's queue drops through ONE helper: the worker's
        # (the end decided, its close awaited) and the cleanup's drain
        # (R688 MT-I142; the behaviour: test_admission_fields TestServerSideEnd)
        (_n, drop), = [(n, s) for n, s in functions() if n.name == "_drop_at_end"]
        self.assertIn('_release_action(act, "dropped")', drop)
        for site in ("_drop_at_end(client_id, [(_wmsg, _wact)])",
                     "_dropped = _drop_at_end(client_id, [it[:2] for it in _queued if not _kept_at_disconnect(it[0])])",
                     '_release_action(act, "superseded")', '_release_action(act, "dropped")',
                     "inflight.add_done_callback(lambda _t, _a=_wact: _release_action(_a, _handler_end(_t)))",
                     '_release_action(act, _handler_end(t) if t.done() else "dropped")'):
            self.assertEqual(SRC.count(site), 1, site)

    def test_the_publication_reads_the_gateways_generation(self):
        """The pipeline's gate is the gateway's ONE generation (a pipeline
        without it publishes unchecked — a test's)."""
        self.assertEqual(SRC.count("_bulk.generation = _calc_gen"), 1)

    def test_a_file_effect_ends_at_the_writers_end(self):
        """Codex R446 MT-I25: the begin before the change, the end after it
        (or `unknown` when it raised) — never booked at the begin."""
        (_n, s), = [(n, s) for n, s in functions() if n.name == "_file_effect"]
        order = ["_actions.begin_file(", "_calc_gen.began(why)", "yield", '_actions.end_file(o, "unknown")',
                 '_actions.end_file(o, "done")']
        at = [s.find(x) for x in order]
        self.assertTrue(all(i >= 0 for i in at) and at == sorted(at), dict(zip(order, at)))
        self.assertNotIn("wrote_file", s)

    def test_load_and_unload_begin_a_program_generation(self):
        # the load with its context: what it opens counts from here (R701)
        self.assertIn('admit=_interp_idle_refusal, began=open_begins, answered=open_answers,', SRC)
        self.assertEqual(SRC.count('_program_began("load", abs_path, names)'), 1)
        self.assertIn("began=unload_began", SRC)
        self.assertEqual(SRC.count('_program_began("unload")'), 1)
        (_n, s), = [(n, s) for n, s in functions() if n.name == "_program_began"]
        self.assertIn("_calc_gen.new_program(why)", s)
        self.assertIn("_actions.wrote_file(", s)
        self.assertIn('_bulk.cancel_inflight("unload")', SRC)


if __name__ == "__main__":
    unittest.main()
