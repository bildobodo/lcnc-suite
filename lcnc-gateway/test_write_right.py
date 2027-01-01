"""Every write carries a right, asked at the write (admission package stage 3a,
plan v5, Codex R696–R700; arming.py).

Four levels. The rules themselves are pure (CommandRight, FollowUp,
ResumeHolds). The source guard holds every write site of gateway.py against
the closed lists below: a new write, a new follow-up or a second place that
arms fails here until it is named. The handler level (_Right: the real
handlers and write threads on a recording CMD) revokes the right at ONE write
of a sequence — before it is queued, or inside its thread after its
admission — and reads what went out. The WebSocket level (_Ws: the reader,
the FIFO, the lock) pins what acts at the receipt."""
import ast
import asyncio
import contextlib
import dataclasses
import itertools
import json
import os
import tempfile
import threading
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()

import arming  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import gw_coords  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_sources  # noqa: E402
import gw_settings  # noqa: E402
import gw_files  # noqa: E402
import gw_tools  # noqa: E402
import gw_zeros  # noqa: E402
import gateway_source  # noqa: E402
import jog_lease  # noqa: E402
import link_fixture  # noqa: E402
from comp_ask import CompAsks  # noqa: E402
from reader_fixture import COMP_OFF, keeps_sending  # noqa: E402
from command_policy import NOT_ARMED  # noqa: E402
from test_command_policy import state  # noqa: E402
from link_fixture import current, shown_now, work_frame  # noqa: E402
from test_button_gates import _payload, _RecordingCmd  # noqa: E402
from test_g30 import _G30Case  # noqa: E402
from test_jog_lease_gateway import JC, JS, TestClient, _Lease, _Ws  # noqa: E402
from test_sl_gateway import _SL  # noqa: E402
from test_tool_proof_gateway import TABLE, _Tools  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

LC = gw_link.LINK_CHANGED


def _is(link):
    return lambda lk: lk is link


# ---- the rules ---------------------------------------------------------------

class TestTheCommandsRight(unittest.TestCase):
    def setUp(self):
        self.lk = object()
        self.c = types.SimpleNamespace(armed=True, armed_link=self.lk, revocation=4, ending=None)
        self.right = arming.CommandRight(self.c, 4, self.lk, True)

    def why(self, right=None, published=None):
        return (right or self.right).refusal(_is(published or self.lk), LC)

    def test_armed_on_the_link_it_was_received_on(self):
        self.assertIsNone(self.why())

    def test_a_disarm_a_revocation_and_an_end_each_take_it(self):
        for change in ({"armed": False}, {"revocation": 5}, {"ending": "disconnect"}):
            with self.subTest(change=change):
                c = types.SimpleNamespace(**{**vars(self.c), **change})
                self.assertEqual(self.why(arming.CommandRight(c, 4, self.lk, True)), NOT_ARMED)

    def test_three_links_must_be_one(self):
        other = object()
        self.assertEqual(self.why(published=other), LC, "the published one changed")
        self.assertEqual(self.why(arming.CommandRight(self.c, 4, other, True), other), LC,
                         "received on the new one, armed on the old")
        self.assertEqual(self.why(arming.CommandRight(self.c, 4, None, True)), LC, "received without a connection")

    def test_beside_the_queue_the_receipt_was_armed(self):
        self.assertIsNone(self.right.beside_the_queue(_is(self.lk), LC))
        early = arming.CommandRight(self.c, 4, self.lk, False)
        self.assertIsNone(self.why(early), "in the queue the arm before it has run")
        self.assertEqual(early.beside_the_queue(_is(self.lk), LC), NOT_ARMED)


class TestAFollowUp(unittest.TestCase):
    JOB = types.SimpleNamespace(rows=(2, 1), owns=lambda name, args: (name, *args) == ("mdi", "read"))

    def test_only_its_calls_on_its_link(self):
        lk = object()
        f = arming.FollowUp("stamp", lk, frozenset({("mdi", "M1")}))
        self.assertIsNone(f.refusal(_is(lk), LC, ("mdi", "M1")))
        self.assertEqual(f.refusal(_is(lk), LC, ("mdi", "M2")), arming.NO_RIGHT)
        self.assertEqual(f.refusal(_is(object()), LC, ("mdi", "M1")), LC)

    def test_one_read_job_of_its_rows_and_the_active_one(self):
        lk = object()

        def why(rows, job, call=("mdi", "read")):
            return arming.FollowUp("read", lk, frozenset(), frozenset(rows)).refusal(_is(lk), LC, call, job)
        self.assertIsNone(why({2}, self.JOB), "its row and the active one")
        self.assertIsNone(why({1, 2}, self.JOB))
        self.assertEqual(why({3}, self.JOB), arming.NO_RIGHT, "not its row")
        self.assertEqual(why(set(), self.JOB), arming.NO_RIGHT, "two rows more")
        self.assertEqual(why({2}, self.JOB, ("mdi", "G54")), arming.NO_RIGHT, "a line that is not the job's")
        self.assertEqual(why({2}, None), arming.NO_RIGHT)


class TestTheResumeEntry(unittest.TestCase):
    def setUp(self):
        self.lk = object()
        self.t = arming.ResumeHolds(grace=10.0)

    def test_locked_until_its_own_stop_ended(self):
        h = self.t.begin("s", self.lk)
        self.assertEqual(self.t.peek("s", 0.0, _is(self.lk)), "stop_pending")
        self.assertTrue(self.t.unlock("s", h, 5.0))
        self.assertEqual(self.t.peek("s", 15.0, _is(self.lk)), "granted")
        self.assertEqual(self.t.peek("s", 15.1, _is(self.lk)), "expired")
        self.assertEqual(self.t.peek("s", 6.0, _is(object())), "link_changed")
        self.assertEqual(self.t.peek("other", 6.0, _is(self.lk)), "no_match")

    def test_an_older_stop_unlocks_nothing(self):
        """MT699-02: a new disarm replaced the entry; the first one's stop
        ends late."""
        old, new = self.t.begin("s", self.lk), self.t.begin("s", self.lk)
        self.assertFalse(self.t.unlock("s", old, 1.0))
        self.assertEqual(self.t.peek("s", 1.0, _is(self.lk)), "stop_pending")
        self.t.drop("s")
        self.assertFalse(self.t.unlock("s", new, 1.0), "armed again meanwhile: nothing comes back")
        self.assertEqual(len(self.t), 0)

    def test_a_connection_without_a_session_leaves_none(self):
        self.assertIsNone(self.t.begin(None, self.lk))
        self.assertFalse(self.t.unlock(None, None, 1.0))

    def test_an_expired_entry_goes_with_the_next(self):
        self.t.unlock("a", self.t.begin("a", self.lk), 0.0)
        self.t.begin("b", self.lk)
        self.t.prune(11.0)
        self.assertEqual(len(self.t), 1, "a locked one has no age")


# ---- the source --------------------------------------------------------------

#: where a write leaves the gateway, by the function that names it: how many
#: calls, and whose right they carry. "command": the received command's (asked
#: in _cmd_blocking's thread); "stop": none is asked; "follow-up": inside a
#: _follow_up scope of the list below; "either": the caller's
NML_SITES = {
    "_PlaneRun.mdi": (1, "command: each plane stage admits a fresh controller read"),
    "_PlaneRun.read_parameters": (1, "command: synchronise G54/probe tool for comparison, never write offsets"),
    "_reload_tool_table": (1, "follow-up"),
    "_send_tool_load.section": (1, "command"),
    "set_mode": (1, "either"),
    "_coord_read_attempt": (1, "either"),
    "_send_jog_stop": (1, "stop"),
    "_sl_write": (2, "command"),
    "_start_jogs_admitted": (1, "command"),
    "_jog_take_mode": (2, "command"),
    "_rfl_mdi_step": (1, "either"),
    "_rfl_start_run": (2, "command"),
    "_rfl_spindle_off": (1, "stop"),           # its own spindle, proven at the write (3b-2 C)
    "_apply_probe_vars_detail": (1, "command"),
    "_feature_job": (1, "command"),
    "_calibration_job": (1, "command"),
    "_cmds_machine_state": (5, "command"),      # two of them stops: abort, E-Stop
    "_cmds_mdi_and_frames": (4, "command"),
    "_cmds_tool_table": (2, "command"),
    "_cmds_program_run": (2, "command"),
    "_cmds_motion_and_overrides": (14, "command"),
    "_cmds_files_and_probing": (3, "command"),
    "_cmds_work_offsets": (4, "command"),
    "_cmds_work_offsets.capture_step": (1, "command"),
    "_reserved_fixture_heal": (1, "follow-up"),
    "_stamp_wcs_rows": (1, "follow-up"),
    "_ensure_prov_var_rows": (1, "the command's own"),
    "_comp_answer.try_it": (1, "command"),            # the resume: asked again after the switch was seen
    "_manual_command": (1, "command"),
    "_synch_interp_params": (1, "either"),
    "_g30_command": (1, "command"),
}

#: every HAL output and process end outside _cmd_blocking, the same way
HAL_SITES = {
    ("_reader_request", "_PlaneRun.snapshot"): (1, "reads: a newly acquired whole snapshot after line completion"),
    ("_hal_send", "_hal_write"): (1, "the one way a command's message leaves: its callers are asked"),
    ("_hal_send", "_heartbeat_loop"): (2, "sign of life, and its end"),
    ("_hal_send", "_until_next_beat"): (1, "sign of life an open order held back"),
    ("_hal_send", "_estop_holds_hal"): (1, "E-Stop (a stop)"),
    ("_hal_send", "_tell_the_loss"): (1, "no command reaches LinuxCNC: the chain falls"),
    ("_hal_send", "_cmds_machine_state"): (2, "reset: require_armed right before the pulse; then its follow-up"),
    ("_hal_send", "lifespan"): (1, "sign of life: the end"),
    ("_hal_send", "_comp_word_back"): (1, "the word taken back: the program did not go on by it; closes, moves nothing"),
    ("_hal_send", "ws_endpoint.status_loop"): (1, "the confirmation taken back: its request is gone"),
    ("_hal_write", "_admitted_hal_call"): (1, "command"),
    ("_admitted_hal_call", "_admitted_hal_write.send"): (1, "command"),
    ("_admitted_hal_write", "_cmds_files_and_probing"): (2, "command"),
    ("_admitted_hal_write", "_comp_send"): (1, "command: the compensation's ON or OFF"),
    ("_admitted_hal_write", "_comp_answer.try_it"): (1, "command: the word the program goes on by"),
    ("_reader_request", "_reader_configure_extra_pins"): (2, "sets up what is read"),
    ("_reader_request", "_comp_reload"): (1, "follow-up comp_reload"),
    ("_reader_request", "_halshow_value_snapshot"): (1, "reads"),
    ("_request_process_shutdown", "_on_helper_rejected"): (1, "the helper refused this gateway"),
    ("_request_process_shutdown", "_on_instance_ended"): (1, "LinuxCNC ended"),
    ("_request_process_shutdown", "_cmds_machine_state"): (1, "command: require_armed right before it"),
    ("_sim_trip_sequence", "_cmds_files_and_probing"): (1, "command: asked inside, before the unlink and the set"),
}

#: the closed list of follow-ups (plan v5 §7 and §8): name → where it begins
FOLLOW_UPS = {
    "wcs_read_back": ["_wcs_read_back"],
    "touchoff_read_back": ["_cmds_work_offsets", "_cmds_work_offsets"],
    "wcs_stamp": ["_stamp_wcs_rows"],
    "plane_record_back": ["_wcs_record_after_remap"],
    "g30_confirm": ["_g30_command"],
    "skip_flag_clear": ["_rfl_clear_flag.clear"],
    "tool_table_reload": ["_reload_tool_table"],
    "reserved_fixture_heal": ["_reserved_fixture_heal"],
    "toolsetter_read_back": ["_ts_read_back"],
    "comp_reload": ["_comp_reload"],
}


#: who marks a write as a stop (no right is asked): the stop commands'
#: dispatch, every jog stop, and the stop of a spindle run from line started
#: and did not hand over (3b-2 C); a jog START clears the mark
# _point_stop_in_turn uses the existing Abort lane on the point's own Link;
# it can stop an invalid measurement, never initiate recovery motion.
STOP_PLACES = ["_handle_locked", "_point_stop_in_turn", "_rfl_spindle_off", "_send_jog_stop", "_start_jogs"]


class _Sites(ast.NodeVisitor):
    """Every call of a name with the dotted function around it, and every
    assignment to an attribute `armed`."""

    def __init__(self):
        self.at, self.calls, self.arms, self.refs, self.attrs = [], [], [], [], []

    def _fn(self, n):
        self.at.append(n.name)
        self.generic_visit(n)
        self.at.pop()
    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _fn

    def visit_Call(self, n):
        f = n.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        self.calls.append((name, ".".join(self.at), n))
        self.generic_visit(n)

    def visit_Name(self, n):
        if isinstance(n.ctx, ast.Load):
            self.refs.append((n.id, ".".join(self.at), n))

    def visit_Attribute(self, n):
        if isinstance(n.value, ast.Name):
            self.attrs.append((n.value.id, n.attr, ".".join(self.at)))
        self.generic_visit(n)

    def _targets(self, targets):
        for t in targets:
            for x in ast.walk(t):
                if isinstance(x, ast.Attribute) and x.attr == "armed" and isinstance(x.ctx, ast.Store):
                    self.arms.append(".".join(self.at))

    def visit_Assign(self, n):
        self._targets(n.targets)
        self.generic_visit(n)

    def visit_AnnAssign(self, n):
        self._targets([n.target])
        self.generic_visit(n)

    def visit_AugAssign(self, n):
        self._targets([n.target])
        self.generic_visit(n)


def _sites(name="gateway.py"):
    v = _Sites()
    v.visit(gateway_source.tree() if name == "gateway.py" else
            ast.parse((Path(__file__).parent / name).read_text(encoding="utf-8")))
    return v


class TestTheSourceKeepsTheLists(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = _sites()

    def found(self, *names):
        out = {}
        for name, where, _n in self.src.calls:
            if name in names:
                out[(name, where)] = out.get((name, where), 0) + 1
        return out

    def test_every_nml_write_is_named(self):
        self.assertEqual({w: n for (_c, w), n in self.found("_cmd_blocking").items()},
                         {w: n for w, (n, _why) in NML_SITES.items()},
                         "a new write: whose right does it carry? Name it in NML_SITES")

    def test_nml_leaves_at_one_place(self):
        """The writer process gets its orders in _cmd_blocking's thread — and
        the E-Stop by which a new one proves LinuxCNC at rest (gw_regain)."""
        at = [w for name, w, n in self.src.calls if name == "write" and isinstance(n.func, ast.Attribute)
              and ast.unparse(n.func.value) in ("conn.cmd", "writer")]
        self.assertEqual(at, ["_cmd_blocking._write", "_at_rest"])

    BY_NAME = ("_admitted_hal_call", "_sim_trip_sequence")
    WRITERS = BY_NAME + ("_hal_send", "_hal_write", "_admitted_hal_write", "_reader_request", "_cmd_blocking",
                         "_request_process_shutdown")

    def test_every_hal_output_and_process_end_is_named(self):
        self.assertEqual(self.found("_hal_send", "_hal_write", "_admitted_hal_write", "_reader_request",
                                    "_request_process_shutdown"),
                         {k: n for k, (n, _why) in HAL_SITES.items() if k[0] not in self.BY_NAME},
                         "a new HAL output: whose right does it carry? Name it in HAL_SITES")
        # handed to a thread by name, not called: exactly there — and no other
        # writer that way (the compensation's OFF went out past its right so)
        called = {id(n.func) for _name, _w, n in self.src.calls}
        by_name = [(r, w) for r, w, n in self.src.refs if r in self.WRITERS and id(n) not in called]
        self.assertEqual(sorted(by_name), sorted(k for k in HAL_SITES if k[0] in self.BY_NAME))

    def test_the_resets_pulse_leaves_in_the_step_its_right_was_asked_in(self):
        """`require_armed`, no E-Stop after it or still in its lane (Codex
        R809), the reset's connection, the latch pulse, nothing awaited
        between: the pulse asks its right no second time (Fable's second look,
        F2; R701 MT-I148, MT-I149) — the E-Stop once more as it leaves."""
        tree = gateway_source.tree()
        pulse = next(n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_hal_send"
                     and n.args and ".pulse(" in ast.unparse(n.args[0]))
        asked = max(n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call)
                    and getattr(n.func, "id", "") == "require_armed" and n.lineno < pulse.lineno)
        block = next(n.body for n in ast.walk(tree) if isinstance(n, ast.If) and n.lineno < asked < pulse.lineno
                     and any(s.lineno == asked for s in n.body) and any(s.lineno <= pulse.lineno <= s.end_lineno for s in n.body))
        between = [s for s in block if asked <= s.lineno <= pulse.lineno]
        self.assertEqual([line for s in between for line in gateway_source.waits(s)], [])
        self.assertEqual([ast.unparse(s) for s in between],
                         ["require_armed(armed)", "right = _write_right.get()",
                          "def _estop_since() -> bool:\n    return _arrivals.estop_since(right)",
                          "if _estop_since() or _stop_lane_owes('estop'):\n"
                          "    return {'ok': False, 'error': ESTOP_HAS_THE_WORD}",
                          "conn = link()", "pulsed = _hal_send(_chain.pulse(_estop_since))"])

    def test_halcmd_runs_in_the_sim_trip_alone(self):
        at = {w for _name, w, n in self.src.calls for a in n.args if isinstance(a, ast.List) and a.elts
              and isinstance(a.elts[0], ast.Constant) and a.elts[0].value == "halcmd"
              and len(a.elts) > 1 and isinstance(a.elts[1], ast.Constant) and a.elts[1].value in ("sets", "setp", "unlinkp")}
        self.assertEqual(at, {"_sim_trip_sequence"})

    def test_the_follow_ups_are_the_closed_list(self):
        found = {}
        for name, where, n in self.src.calls:
            if name == "_follow_up":
                self.assertIsInstance(n.args[0], ast.Constant, f"{where}: a follow-up is named by a literal")
                found.setdefault(n.args[0].value, []).append(where)
        self.assertEqual(found, FOLLOW_UPS)

    def test_one_place_arms_and_one_disarms(self):
        self.assertEqual(sorted(self.src.arms), ["_arm", "_revoke"])
        for other in ("ws_fanout.py", "arming.py", "jog_lease.py"):
            self.assertEqual(_sites(other).arms, [], other)

    def test_whoever_catches_a_refused_write_catches_the_connection_gone(self):
        """R701 MT-I149: `link()` asked again in a sequence raises
        NotConnected where the write itself would have been refused; a
        handler of the one alone loses how far the sequence got."""
        tree = gateway_source.tree()
        alone = [h.lineno for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler) and h.type is not None
                 and any(isinstance(n, ast.Name) and n.id == "_WriteRefused" for n in ast.walk(h.type))]
        self.assertEqual(alone, [], "catch _NOT_WRITTEN")
        self.assertEqual(set(gw_lane._NOT_WRITTEN), {gw_state._WriteRefused, gw_link.NotConnected})

    def test_only_the_named_places_set_a_right(self):
        self.assertEqual(sorted(w for name, attr, w in self.src.attrs if (name, attr) == ("_write_right", "set")),
                         ["_follow_up", "_orphan_stops", "_run_stop_job", "ws_endpoint", "ws_endpoint.cmd_worker"])

    def test_who_writes_files_under_the_writers_status(self):
        """Everyone else's work there goes to the command thread, which a disk
        never holds (Codex R705)."""
        at = [w for name, w, n in self.src.calls if name == "_in_write_status" and n.keywords
              and any(k.arg == "files" for k in n.keywords)]
        self.assertEqual(sorted(at), ["_persist_imported_tools.section", "_persist_tool_edit.section",
                                      "_save_refreshed_metadata.persist"])

    def test_only_the_named_places_let_a_write_pass_as_a_stop(self):
        self.assertEqual(sorted(w for name, attr, w in self.src.attrs if (name, attr) == ("_stop_write", "set")),
                         STOP_PLACES)


# ---- one command, its right taken at one write --------------------------------

def _replace_link():
    """Another Link over the same status: the connection changed."""
    cmd, old = _RecordingCmd(), gw_link.link()
    assert link_fixture.publish(current().stat, cmd, old.err) is not old
    return cmd


async def _settled():
    """The gateway's own tasks begun so far (a disarm's stop, a sequence)."""
    mine = asyncio.current_task()
    for _ in range(50):
        left = [t for t in asyncio.all_tasks() if t is not mine]
        if not left:
            return
        await asyncio.wait(left, timeout=5)


@contextlib.contextmanager
def _at_a_write(match, change, in_the_thread=False):
    """`change()` — a step of the loop — at the first write whose command
    `match(name, args)`: before it is queued (between two writes), or inside
    its thread, after its Link and its admission were judged."""
    real, admission, done = gw_lane._cmd_blocking, gw_lane._err_admission, []
    this = gateway.contextvars.ContextVar("this write", default=False)

    async def blocking(conn, command, *a, **kw):
        hit = not done and match(command.name, command.args)
        if hit and not in_the_thread:
            done.append(command)
            change()
        tok = this.set(hit and in_the_thread)
        try:
            return await real(conn, command, *a, **kw)
        finally:
            this.reset(tok)
    main = threading.get_ident()
    loop = asyncio.get_running_loop()

    def reads(conn):
        if this.get() and not done and threading.get_ident() != main:
            stepped = threading.Event()

            def step():
                change()
                done.append(conn)
                stepped.set()
            loop.call_soon_threadsafe(step)
            assert stepped.wait(2), "the loop never took the step"
        return admission(conn)
    with mock.patch.object(gw_lane, "_cmd_blocking", blocking), mock.patch.object(gw_lane, "_err_admission", reads):
        yield
    assert done, "the write it waited for never came"


@contextlib.contextmanager
def _after_a_write(match, change):
    """`change()` in the step after the first matching write ENDED, before
    the sequence asks for its connection again (Codex's R701 probes)."""
    real, done = gw_lane._cmd_blocking, []

    async def blocking(conn, command, *a, **kw):
        rc = await real(conn, command, *a, **kw)
        if not done and match(command.name, command.args):
            done.append(command)
            change()
        return rc
    with mock.patch.object(gw_lane, "_cmd_blocking", blocking):
        yield
    assert done, "the write it waited for never came"


def _line(*texts):
    return lambda name, args: name == "mdi" and args[0].startswith(texts)


JI = linuxcnc.JOG_INCREMENT


class _Right(_Lease):
    """A received command's right, as the reader and the worker set it."""

    def setUp(self):
        super().setUp()
        self.writer.armed_link = gw_link.link()
        self.enterContext(mock.patch.object(gw_state, "_shared_status", _payload(inpos=True, current_vel=0.0)))
        self.enterContext(mock.patch.object(gateway, "_resume_holds", arming.ResumeHolds()))
        self.hal = []
        self.enterContext(mock.patch.object(gw_state, "_hal_send", link_fixture.hal_into(self.hal)))
        self.cmd.wait_complete = lambda *_a: linuxcnc.RCS_DONE

    def revoke(self):
        gateway._revoke(self.writer, "disarm")

    def lines(self):
        return [a[0] for n, a, _k in self.cmd.calls if n == "mdi"]

    def act(self, msg, at=None, in_the_thread=False, change=None, after=None, **status):
        gw_state._shared_status = _payload(**{"inpos": True, "current_vel": 0.0, **status})

        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            with contextlib.ExitStack() as stack:
                if at is not None:
                    stack.enter_context(_at_a_write(at, change or self.revoke, in_the_thread))
                if after is not None:
                    stack.enter_context(_after_a_write(after, change or self.revoke))
                reply = await gateway.handle_command(msg, self.writer.armed, self.ck)
            await _settled()
            return reply
        gw_link._cmd_lock = None
        return asyncio.run(go())


class TestASequenceCutShort(_Right):
    """Plan v5 §9: what went out stays, nothing more goes out, and the reply
    names the state the machine is left in."""

    def test_a_tool_change(self):
        msg = {"cmd": "tool_change", "tool_number": 5}
        self.assertTrue(self.act(msg)["ok"])
        self.assertEqual(self.lines(), ["T5 M6", "G43 H5"])
        for inside in (False, True):
            with self.subTest(inside=inside):
                self.cmd.calls.clear()
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                r = self.act(msg, at=_line("G43"), in_the_thread=inside)
                self.assertEqual(r, {"ok": False, "error": "T5 sent, length offset not set — disarmed"})
                self.assertEqual(self.lines(), ["T5 M6"])

    def test_a_tool_change_on_a_changed_connection(self):
        r = self.act({"cmd": "tool_change", "tool_number": 0}, at=_line("G49"), change=_replace_link)
        self.assertEqual(r, {"ok": False, "error": "T0 sent, length offset not set — connection changed"})

    def test_the_connection_changed_between_two_writes(self):
        """R701 MT-I149: not at the next write but before it is prepared."""
        r = self.act({"cmd": "tool_change", "tool_number": 5}, after=_line("T5"), change=_replace_link)
        self.assertEqual(r, {"ok": False, "error": "T5 sent, length offset not set — connection changed"})
        self.assertEqual(self.lines(), ["T5 M6"])

    def test_a_written_touch_off_is_said_as_written(self):
        st = current().stat
        st.g5x_index, st.axis_mask, st.g5x_offset = 1, 7, (0.0,) * 9

        async def admitted(*_a, **_k):
            return None, None, False
        fstate = types.SimpleNamespace(kins_type=0, g5x_index=1)
        sent = []
        for p in (mock.patch.object(gateway, "check_command", lambda *_a, **_k: None),
                  # the class on the controller's read (3b-2 B) is stubbed with the dispatcher's
                  mock.patch.object(gw_state, "_controller_gate_refusal", lambda *_a: None),
                  mock.patch.object(gateway, "require_no_eoffset", lambda: None),
                  mock.patch.object(gateway, "touchoff_route", lambda *_a: ("mdi", None)),
                  mock.patch.object(gateway, "touchoff_expect_check", lambda *_a: None),
                  mock.patch.object(gw_state, "_live_policy_state", lambda _a: fstate),
                  # the touch-off's one read (MT-I202) and its class, stubbed alike
                  mock.patch.object(gw_state, "_controller_read", lambda _a: gw_state._ControllerRead(fstate, {}, None)),
                  mock.patch.object(gw_state, "_gate_on", lambda *_a: None),
                  mock.patch.object(gateway, "_coord_touchoff_admission", admitted),
                  mock.patch.object(gw_zeros, "_stamp_wcs_provenance", mock.AsyncMock(return_value={}))):
            self.enterContext(p)
        msg = {"cmd": "touchoff", "axes": {"x": 1.0}}
        self.assertTrue(self.act(msg)["ok"])
        stamp = gw_zeros._stamp_wcs_provenance
        self.assertIs(stamp.await_args.kwargs["owner"], gw_link.link())
        stamp.reset_mock()
        r = self.act(msg, after=_line("G10 L20"), change=lambda: sent.append(_replace_link()))
        self.assertEqual((r["ok"], r["error"]), (False, gw_zeros.WCS_TXT_LINK_CHANGED))
        self.assertEqual((self.lines(), sent[0].calls, stamp.await_count), (["G10 L20 P1 X1.000000"] * 2, [], 0))

    def read_back_case(self, route, after_mdi):
        """One touch-off whose connection goes while it is read back.
        `after_mdi(st, pins, gone)` runs once the line is out."""
        st = current().stat
        st.g5x_index, st.axis_mask, st.g5x_offset = 1, 7, (0.0,) * 9
        pins = {"twp_datum_seq": 1, "twp_ox": 1.0, "twp_oy": 2.0, "twp_oz": 3.0}
        fstate = types.SimpleNamespace(kins_type=0, g5x_index=1)
        rows, prov, new = [dict.fromkeys("xyz", 0.0) for _ in range(9)], {}, []

        async def admitted(*_a, **_k):
            return None, None, False

        def gone():
            with ThreadPoolExecutor(1) as pool:
                new.append(pool.submit(_replace_link).result(5))
        axes = dict.fromkeys("xyz", 1.0) if route == "plane" else {"x": 1.0}
        with contextlib.ExitStack() as stack:
            for name, value in (("check_command", lambda *_a, **_k: None), ("require_no_eoffset", lambda: None),
                                ("_controller_gate_refusal", lambda *_a: None),   # 3b-2 B, as check_command
                                ("touchoff_route", lambda *_a: (route, None)),
                                ("touchoff_expect_check", lambda *_a: None),
                                ("_live_policy_state", lambda _a: fstate),
                                ("_controller_read", lambda _a: gw_state._ControllerRead(fstate, {}, None)),
                                ("_gate_on", lambda *_a: None),   # MT-I202: the one read's class
                                ("_coord_touchoff_admission", admitted), ("_reader_get", pins.get),
                                ("prov", prov)):
                stack.enter_context(mock.patch.object(link_fixture.home(name), name, value))
            # (the parameter file's time: asked once the line is out)
            for name, value in (("wcs_cache", rows), ("_var_ahead", None),
                                ("var_file_time", lambda: 42.0 if self.lines() else 1.0)):
                stack.enter_context(mock.patch.object(gw_state._status_runtime, name, value))
            stack.callback(lambda: setattr(self, "ahead", gw_state._status_runtime._var_ahead))
            self.cmd.calls.clear()
            self.writer.armed, self.writer.armed_link = True, gw_link.link()
            was = current().cmd
            r = self.act({"cmd": "touchoff", "axes": axes}, after=_line("G10 L20", "o<twp_touchoff>"),
                         change=lambda: after_mdi(st, pins, gone))
        self.assertEqual(len(self.lines()), 1)
        for cmd in new:
            self.assertEqual(cmd.calls, [])
            link_fixture.publish(current().stat, was, gw_link.link().err)
        return r, rows[0]["x"], prov

    def test_a_touch_off_read_back_on_a_changed_connection_takes_nothing_over(self):
        """Codex R702 MT-I156: the connection goes DURING the read — whatever
        that read showed, also what used to end in an early success."""
        def poll_then(what):
            def after(st, _pins, gone):
                real = st.poll

                def poll():
                    st.poll = real
                    real()
                    st.g5x_offset = (7.0,) + (0.0,) * 8
                    what(st)
                    gone()
                st.poll = poll
            return after

        def fails(_st):
            raise linuxcnc.error("no status")
        for name, what in (("the row", lambda _st: None), ("another fixture", lambda st: setattr(st, "g5x_index", 2)),
                           ("no offsets", lambda st: setattr(st, "g5x_offset", ()))):
            with self.subTest(read=name):
                r, x, prov = self.read_back_case("mdi", poll_then(what))
                self.assertEqual((r["ok"], r["error"], x, prov), (False, gw_zeros.WCS_TXT_LINK_CHANGED, 0.0, {}))

        def lost_and_unread(st, _pins, gone):
            real = st.poll

            def poll():
                st.poll = real
                gone()
                fails(st)
            st.poll = poll
        r, x, _prov = self.read_back_case("mdi", lost_and_unread)
        self.assertEqual((r["ok"], r["error"], x), (False, gw_zeros.WCS_TXT_LINK_CHANGED, 0.0))

        # the same connection: taken over
        def same(st, _pins, _gone):
            st.g5x_offset = (7.0,) + (0.0,) * 8
        with mock.patch.object(gw_zeros, "_stamp_wcs_provenance", mock.AsyncMock(return_value={})):
            r, x, _prov = self.read_back_case("mdi", same)
        self.assertEqual((r["ok"], x), (True, 7.0))

    def test_a_touch_off_through_the_plane_takes_row_and_stamp_over_or_neither(self):
        def settled(keep):
            def after(_st, pins, gone):
                if not keep:
                    gone()
                pins.update(twp_datum_seq=2, twp_ox=8.0)
            return after
        r, x, prov = self.read_back_case("plane", settled(False))
        self.assertEqual((r["ok"], r["error"], x, prov), (False, gw_zeros.WCS_TXT_LINK_CHANGED, 0.0, {}))
        self.assertIsNone(self.ahead)
        r, x, prov = self.read_back_case("plane", settled(True))
        self.assertEqual(self.ahead, (42.0, 0, {"x", "y", "z"}), "a file of before M535 does not bring the old row back")
        self.assertEqual((r["ok"], x, prov), (True, 8.0, {1: {"kins": 0.0, "a": 0.0, "x": 8.0, "y": 2.0, "z": 3.0}}))

    def test_the_first_write_refused_names_no_step(self):
        for at in (lambda n, _a: n == "mode", _line("T5")):
            self.cmd.calls.clear()
            self.writer.armed, self.writer.armed_link = True, gw_link.link()
            r = self.act({"cmd": "tool_change", "tool_number": 5}, at=at, in_the_thread=True)
            self.assertEqual(r, {"ok": False, "error": NOT_ARMED})
            self.assertEqual(self.lines(), [])

    def test_clear_offsets_reads_and_stamps_the_confirmed_rows_only(self):
        seen = []

        async def read_back(what, rows, owner):
            seen.append(("read", list(rows), type(gw_state._write_right.get()).__name__))
            return None

        async def stamp(rows, xyz, **kw):
            seen.append(("stamp", list(rows), sorted(xyz)))
            return {}
        with mock.patch.object(gw_zeros, "_wcs_read_back_rows", read_back), \
                mock.patch.object(gw_zeros, "_stamp_wcs_provenance", stamp):
            r = self.act({"cmd": "clear_wcs", "target": "all"}, at=_line("G10 L2 P3"), in_the_thread=True)
            self.assertEqual(r["error"], "Only G54, G55 cleared — disarmed")
            self.assertFalse(r["ok"])
            self.assertEqual([x.split()[2] for x in self.lines()], ["P1", "P2"])
            self.assertEqual(seen, [("read", [1, 2], "FollowUp"), ("stamp", [1, 2], [1, 2])])
            # its read-back failing too hides neither
            self.cmd.calls.clear()
            self.writer.armed, self.writer.armed_link = True, gw_link.link()
            with mock.patch.object(gw_zeros, "_wcs_read_back", mock.AsyncMock(return_value="not read")):
                r = self.act({"cmd": "clear_wcs", "target": "all"}, at=_line("G10 L2 P3"), in_the_thread=True)
            self.assertEqual((r["ok"], r["error"]), (False, "Only G54, G55 cleared — disarmed; not read"))
            # nothing cleared: nothing owed
            seen.clear()
            self.cmd.calls.clear()
            self.writer.armed, self.writer.armed_link = True, gw_link.link()
            r = self.act({"cmd": "clear_wcs", "target": "all"}, at=_line("G10 L2 P1"))
            self.assertEqual((r, self.lines(), seen), ({"ok": False, "error": NOT_ARMED}, [], []))

    def test_capture_plane_names_the_last_confirmed_step(self):
        st = current().stat
        st.g5x_index, st.rotation_xy = 1, 0.0
        st.g92_offset = st.g5x_offset = st.tool_offset = st.actual_position = (0.0,) * 9
        reader = {"twp_defined": 1, "kins_type": 2, "twp_datum_seq": 4}
        steps = ("G69", "G68.3", "M530", "o<twp_touchoff>")
        pstate = types.SimpleNamespace(twp_defined=False, g5x_index=1, kins_type=0, rotary_offsets_clean=True,
                                       g92_xyz_clean=True)

        async def datum(*_a, **_k):
            return None, False
        adopt = gateway._adopt_m535_datum
        for p in (mock.patch.object(gateway, "twp_capture_check", lambda _s: None),
                  mock.patch.object(gw_zeros, '_coord_read_safe', return_value=(True, None)),
                  mock.patch.object(gw_coords, 'coordinate_basis_reason', return_value=None),
                  mock.patch.object(gw_state, "_live_policy_state", lambda _a: pstate),
                  mock.patch.object(gw_state, "_reader_get", reader.get),
                  mock.patch.object(gateway, "require_no_eoffset", lambda: None),
                  mock.patch.object(gateway, "check_command", lambda *_a, **_k: None),
                  mock.patch.object(gw_state, "_controller_gate_refusal", lambda *_a: None),   # 3b-2 B
                  mock.patch.object(gateway, "_settle_datum_after_m535", datum),
                  mock.patch.object(gateway, "_adopt_m535_datum", lambda *_a, **_k: True)):
            self.enterContext(p)
        self.assertTrue(self.act({"cmd": "twp_capture"})["ok"])
        self.assertEqual([x.split()[0] for x in self.lines()], list(steps))
        for i, after in ((1, "G69"), (2, "G68.3"), (3, "the orient")):
            with self.subTest(after=after):
                self.cmd.calls.clear()
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                r = self.act({"cmd": "twp_capture"}, at=_line(steps[i]), in_the_thread=True)
                self.assertEqual(r, {"ok": False, "error": f"Capture stopped after {after} — disarmed"})
                self.assertEqual([x.split()[0] for x in self.lines()], list(steps[:i]))
                # another connection, before the next step is prepared: at the
                # read after G69, at the write after the others
                self.cmd.calls.clear()
                was, new = current().cmd, []
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                r = self.act({"cmd": "twp_capture"}, after=_line(steps[i - 1]), change=lambda: new.append(_replace_link()))
                self.assertEqual(r, {"ok": False, "error": f"Capture stopped after {after} — connection changed"})
                self.assertEqual([x.split()[0] for x in self.lines()], list(steps[:i]))
                self.assertEqual(new[0].calls, [])
                link_fixture.publish(current().stat, was, gw_link.link().err)
        # after the last one, while its datum settles: captured, not read back
        rows, prov = [dict.fromkeys("xyz", 0.0) for _ in range(9)], {}

        async def settles(*_a, **_k):
            _replace_link()
            return [8.0, 2.0, 3.0], True
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        with mock.patch.object(gateway, "_settle_datum_after_m535", settles), \
                mock.patch.object(gateway, "_adopt_m535_datum", adopt), \
                mock.patch.object(gw_state._status_runtime, "wcs_cache", rows), mock.patch.object(gw_facts._session, "prov", prov):
            r = self.act({"cmd": "twp_capture"})
        self.assertEqual(r, {"ok": False, "error": "Plane captured — connection changed, offset not read back"})
        self.assertEqual((rows[0]["x"], prov), (0.0, {}))

    def leased(self, msg):
        """As `act`, the frame received first: its lease begins there."""
        gw_state._shared_status = _payload(inpos=True, current_vel=0.0)

        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            r = await gateway.handle_command(self.receive(msg), True, self.ck)
            await _settled()
            return r
        gw_link._cmd_lock = None
        return asyncio.run(go())

    def test_a_cut_start_without_a_lease_stops_what_it_began_or_says_it_did_not(self):
        """Codex R702 MT-I157: no lease ends it, and "refused" alone hid an
        axis that runs."""
        msg = {"cmd": "jog_cont_multi", "axes": [{"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 5.0}]}

        def second(n, a):
            return n == "jog" and a[0] == JC and a[2] == 1

        def first(n, a):
            return n == "jog" and a[0] == JC and a[2] == 0
        failed = {"ok": False, "error": gateway.JOG_LEASE_STOP_FAILED, "stop_failed": [0]}
        # another reason than the arm: the machine's own state
        with mock.patch.object(gateway, "_jog_basis_refusal", side_effect=lambda *_a: gateway.JOG_MODE_CHANGED
                               if self.writes() else None):
            r = self.act(msg)
        self.assertEqual(r, {"ok": False, "error": gateway.JOG_MODE_CHANGED})
        self.assertEqual((self.writes(), gw_lane._jogs.rows), ([(JC, 0, 0, 5.0), (JS, 0, 0)], {}))
        # the binding's own error at the second
        self.cmd.calls.clear()
        real = self.cmd.jog

        def jog(*a):
            if second("jog", a):
                raise linuxcnc.error("no channel")
            return real(*a)
        self.cmd.jog = jog
        self.assertIn("no channel", self.act(msg)["error"])
        # … and the second, whose write raised, may run (R703): it stops too
        self.assertEqual((self.writes(), gw_lane._jogs.rows), ([(JC, 0, 0, 5.0), (JS, 0, 0), (JS, 0, 1)], {}))
        self.cmd.calls.clear()
        self.assertIn("no channel", self.act({"cmd": "jog_cont", "axis": 1, "vel": 5.0})["error"])
        self.assertEqual((self.writes(), gw_lane._jogs.rows), ([(JS, 0, 1)], {}))
        self.cmd.calls.clear()
        r = self.leased({**msg, "lease": 1})
        self.assertIn("no channel", r["error"])
        self.assertEqual((self.writes(), gw_lane._jogs.rows), ([(JC, 0, 0, 5.0), (JS, 0, 0), (JS, 0, 1)], {}))
        self.cmd.jog = real
        # a status that cannot be read holds no stop back
        self.cmd.calls.clear()
        poll = current().stat.poll

        def unread(*_a):
            if not self.writes():
                return None
            current().stat.poll = mock.Mock(side_effect=linuxcnc.error("no status"))
            return gateway.JOG_MODE_CHANGED
        with mock.patch.object(gateway, "_jog_basis_refusal", side_effect=unread):
            self.assertEqual(self.act(msg), {"ok": False, "error": gateway.JOG_MODE_CHANGED})
        current().stat.poll = poll
        self.assertEqual(self.writes()[-1], (JS, 0, 0))
        # a program took over: no jog can run, and task refuses a stop there
        self.cmd.calls.clear()
        st = current().stat

        def runs(*_a):
            if not self.writes():
                return None
            st.task_mode, st.interp_state = linuxcnc.MODE_AUTO, linuxcnc.INTERP_READING
            return gateway.JOG_MODE_CHANGED
        with mock.patch.object(gateway, "_jog_basis_refusal", side_effect=runs):
            self.assertEqual(self.act(msg), {"ok": False, "error": gateway.JOG_MODE_CHANGED})
        self.assertEqual((self.writes(), gw_lane._jogs.rows), ([(JC, 0, 0, 5.0)], {}))
        st.task_mode, st.interp_state = linuxcnc.MODE_MANUAL, linuxcnc.INTERP_IDLE
        # a booking that is not this command's is none to stop
        self.assertTrue(self.act({"cmd": "jog_cont", "axis": 0, "vel": 5.0})["ok"])
        self.cmd.calls.clear()
        row = gw_lane._jogs.rows[0]
        self.assertEqual(asyncio.run(gateway._stop_cut_start("jog_cont_multi", {0: tuple(list(row))}, RuntimeError())), [])
        self.assertEqual((self.writes(), gw_lane._jogs.rows[0] is row), ([], True))
        # another connection: its stop belongs to the former one — said, still booked
        self.cmd.calls.clear()
        new = []
        r = self.act(msg, after=first, change=lambda: new.append(_replace_link()))
        self.assertEqual(r, failed)
        self.assertEqual((self.writes(), new[0].calls, sorted(gw_lane._jogs.rows)), ([(JC, 0, 0, 5.0)], [], [0]))

    def test_an_axis_named_twice_in_a_step_is_counted(self):
        msg = {"cmd": "jog_incr_multi", "axes": [{"axis": 0, "vel": 5.0, "distance": d} for d in (1.0, 2.0)]}
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        current().stat.axis_mask = 7
        r = self.act(msg, after=lambda n, a: n == "jog" and a[0] == JI)
        self.assertEqual(r, {"ok": False, "error": "1 of 2 steps sent (X) — disarmed"})

    def test_a_step_whose_write_raised_is_unclear_not_unsent(self):
        """Codex R703 MT-I157: the binding's own error said nothing of X."""
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        current().stat.axis_mask = 7
        real = self.cmd.jog
        for axes, fails, said in (
                ((0, 1), 1, "X step sent, Y unclear"), ((0, 1, 2), 1, "X step sent, Y unclear, Z not"),
                ((0, 1), 0, "X step unclear, Y not"), ((1,), 0, "Y step unclear"),
                ((0, 1, 0), 1, "1 of 3 steps sent (X), 1 unclear"), ((0, 0), 0, "0 of 2 steps sent, 1 unclear")):
            with self.subTest(said=said):
                self.cmd.calls.clear()
                gw_lane._jogs.rows.clear()
                went = []

                def jog(*a):
                    if a[0] == JI and len(went) == fails:
                        raise linuxcnc.error("no channel")
                    went.append(a)
                    return real(*a)
                self.cmd.jog = jog
                traced, emit = [], gateway._trace.emit_exc
                with mock.patch.object(gateway._trace, "emit_exc", lambda tag, *e, **kw: (
                        traced.append((tag, kw.get("axis"))), emit(tag, *e, **kw))[1]):
                    r = self.act({"cmd": "jog_incr_multi",
                                  "axes": [{"axis": a, "vel": 5.0, "distance": 1.0} for a in axes]})
                self.assertEqual(r, {"ok": False, "error": f"{said} — no channel"})
                self.assertEqual(traced, [("jog.write_failed", axes[fails])])
                # booked like one that went out: a disarm's stop reaches it
                self.assertEqual(sorted(gw_lane._jogs.rows), sorted(set(axes[:fails + 1])))

    def test_a_raised_step_leaves_another_gestures_jog_to_its_lease(self):
        """Booked over it, the lease's expiry found the axis not its own."""
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        self.assertTrue(self.jog(1)["ok"])
        row, real = gw_lane._jogs.rows[0], self.cmd.jog

        def jog(*a):
            if a[0] == JI:
                raise linuxcnc.error("no channel")
            return real(*a)
        self.cmd.jog = jog
        r = self.act({"cmd": "jog_incr", "axis": 0, "vel": 5.0, "distance": 1.0})
        self.assertEqual(r, {"ok": False, "error": "X step unclear — no channel"})
        self.assertIs(gw_lane._jogs.rows[0], row)
        self.expire(1)
        self.assertEqual((self.stops(), gw_lane._jogs.rows), ([(JS, 0, 0)], {}))

    def test_a_raised_step_to_another_target_is_the_one_a_stop_names(self):
        """Codex R704 MT-I161: an older row there named the joint, the former
        axis or the former connection — and the stop went to it."""
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        step = {"cmd": "jog_incr", "axis": 1, "vel": 5.0, "distance": 1.0}
        for older in ("the joint", "another axis", "another connection"):
            with self.subTest(older=older):
                lk = gw_link.link()
                gw_lane._jogs.rows[1] = {"the joint": (1, 1, None, 1, lk), "another axis": (0, 2, None, 1, lk),
                                           "another connection": (0, 1, None, 1, object())}[older]
                self.cmd.calls.clear()
                current().stat.axis_mask = 7

                def jog(*a):
                    self.cmd.calls.append(("jog", a, {}))
                    if a[0] == JI:
                        raise linuxcnc.error("no channel")
                with mock.patch.object(self.cmd, "jog", jog, create=True):
                    self.assertEqual(self.act(step), {"ok": False, "error": "Y step unclear — no channel"})
                    self.assertEqual((gw_lane._jogs.rows[1][:2], gw_lane._jogs.rows[1][4]), ((0, 1), lk))
                    self.assertTrue(self.act({"cmd": "jog_stop", "axis": 1})["ok"])
                self.assertEqual(self.writes(), [(JI, 0, 1, 5.0, 1.0), (JS, 0, 1)])
                self.assertEqual(gw_lane._jogs.rows, {})

    def test_a_jog_of_two_axes_starts_no_second_and_stops_the_first(self):
        r = self.act({"cmd": "jog_cont_multi", "axes": [{"axis": 0, "vel": 5.0}, {"axis": 1, "vel": 5.0}]},
                     at=lambda n, a: n == "jog" and a[0] == JC and a[2] == 1, in_the_thread=True)
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0)])
        self.assertEqual(gw_lane._jogs.rows, {})

    def test_a_step_of_two_axes_says_which_one_went(self):
        """No lease ends a step: "try again" alone would send it twice."""
        msg = {"cmd": "jog_incr_multi", "axes": [{"axis": 0, "vel": 5.0, "distance": 1.0},
                                                 {"axis": 2, "vel": -5.0, "distance": -1.0}]}

        def second(n, a):
            return n == "jog" and a[0] == JI and a[2] == 2
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        current().stat.axis_mask = 7
        self.assertEqual(self.act(msg), {"ok": True})
        self.cmd.calls.clear()
        r = self.act(msg, at=second, in_the_thread=True)
        self.assertEqual(r, {"ok": False, "error": "X step sent, Z not — disarmed"})
        self.assertEqual(self.writes()[0], (JI, 0, 0, 5.0, 1.0))
        self.assertFalse([w for w in self.writes() if w[0] == JI and w[2] == 2], "Z went out")
        self.cmd.calls.clear()
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        new = []
        r = self.act(msg, after=lambda n, a: n == "jog" and a[0] == JI and a[2] == 0,
                     change=lambda: new.append(_replace_link()))
        self.assertEqual(r, {"ok": False, "error": "X step sent, Z not — connection changed"})
        self.assertEqual((self.writes(), new[0].calls), ([(JI, 0, 0, 5.0, 1.0)], []))


class TestRunFromLine(_Right):
    """The measurement ends by itself; nothing after it goes out."""

    def setUp(self):
        super().setUp()
        keeps_sending(self, gateway)
        st = current().stat
        work_frame(st, tool_in_spindle=5, tool_offset=(0.0, 0.0, 45.7) + (0.0,) * 6)
        st.position = (0.0, 0.0, -100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        st.task_state = linuxcnc.STATE_ON

        def mdi(line):
            self.cmd.calls.append(("mdi", (line,), {}))
            if line.startswith("G53"):
                st.position = (0.0,) * 9        # the retract arrived
        self.cmd.mdi = mdi
        for name in ("_rfl_status", "_rfl_task", "_rfl_flag_task"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))

        async def idle(*_a, **_k):
            return True, ""
        self.enterContext(mock.patch.object(gateway, "_rfl_wait_interp_idle", idle))
        self.enterContext(mock.patch.object(gw_start, "_program_start_refusal", lambda _a: None))

    def run_from_line(self, at, after=None):
        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer, "auto_run"))
            with contextlib.ExitStack() as stack:
                if at is not None:
                    stack.enter_context(_at_a_write(at, self.revoke, True))
                if after is not None:
                    stack.enter_context(_after_a_write(after, _replace_link))
                with gw_link._pinned_link():
                    gateway._rfl_start(4, 5, True, None, 0)
                await _settled()
        gw_link._cmd_lock = None
        asyncio.run(go())
        return self.lines(), [a for n, a, _k in self.cmd.calls if n == "auto"], gw_start._rfl_status

    def test_to_its_start(self):
        lines, auto, status = self.run_from_line(None)
        self.assertEqual((lines, len(auto)), (["T5 M600", "#3116=5", "G53 G0 Z0"], 1), status)

    def test_disarmed_during_the_measurement_sets_no_flag_and_clears_none(self):
        lines, auto, status = self.run_from_line(_line("#3116=5"))
        self.assertEqual((lines, auto), (["T5 M600"], []))
        self.assertEqual((status["phase"], status["error"]), ("failed", NOT_ARMED), status)
        self.assertFalse(gw_start._skip_flag_unknown, "a line refused before its begin set nothing")

    def test_disarmed_after_the_flag_clears_it_as_owed(self):
        lines, auto, status = self.run_from_line(_line("G53 G0 Z0"))
        self.assertEqual((lines, auto), (["T5 M600", "#3116=5", "#3116=0"], []))
        self.assertEqual((status["phase"], status["error"]), ("failed", NOT_ARMED), status)
        self.assertFalse(gw_start._skip_flag_unknown)

    def test_another_connection_after_a_step_is_named_in_its_own_words(self):
        lines, auto, status = self.run_from_line(None, after=_line("T5 M600"))
        self.assertEqual((lines, auto), (["T5 M600"], []))
        self.assertEqual((status["phase"], status["error"]), ("failed", LC), status)

    def test_disarmed_before_the_start_itself(self):
        lines, auto, _status = self.run_from_line(lambda n, _a: n == "auto")
        self.assertEqual((lines[-1], auto), ("#3116=0", []))

    def test_passed_by_a_stop_between_two_steps(self):
        """Another command has the lock and works on a file; a spindle stop
        comes in there — while this sequence waits for its turn (Codex R705
        MT-I163) or for the machine, with no place in the line (R706)."""
        async def stopped(lock, waiting):
            async with lock:
                while waiting and not lock._line:
                    await asyncio.sleep(0.001)
                async with lock.lent():
                    stop = asyncio.create_task(gateway.handle_command({"cmd": "spindle_stop"}, False, None))
                    self.assertTrue((await stop)["ok"])

        for step, sent in (("T5 M600", []), ("G53 G0 Z0", ["#3116=5", "G53 G0 Z0", "#3116=0"])):
            for waiting in (True, False):
                async def idle(*_a, **_k):
                    if self.lines()[-1] == step:
                        tasks.append(asyncio.create_task(stopped(gw_link._get_cmd_lock(), waiting)))
                        await (asyncio.sleep(0) if waiting else tasks[-1])
                    return True, ""
                tasks = []
                self.cmd.calls.clear()
                current().stat.position = (0.0, 0.0, -100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
                gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
                with self.subTest(after=step, waiting_in_line=waiting), \
                        mock.patch.object(gateway, "_rfl_wait_interp_idle", idle):
                    lines, auto, status = self.run_from_line(None)
                    self.assertEqual((lines, auto, len(tasks)), (["T5 M600", *sent], [], 1), status)
                    self.assertEqual((status["phase"], status["error"]), ("failed", gw_state.STOP_FIRST_PRESS), status)


class TestTheFollowUpsReachNothingElse(_Right):
    """A scope's right at _cmd_blocking: its line, on its Link, once the
    command itself lost its right."""

    def write(self, line, change=None, **scope):
        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            lk = gw_link.link()
            with gw_state._follow_up("wcs_stamp", lk, ("mdi", "M1"), **scope):
                if change is not None:
                    change()
                async with gw_link._get_cmd_lock():
                    return await gw_lane._cmd_blocking(lk, gw_link.op(linuxcnc.command.mdi, line), wait=None)
        gw_link._cmd_lock = None
        return asyncio.run(go())

    def test_its_line_after_the_disarm(self):
        self.write("M1", lambda: setattr(self.writer, "armed", False))
        self.assertEqual(self.lines(), ["M1"])

    def test_another_line_and_another_link(self):
        for line, change, why in (("M2", None, arming.NO_RIGHT), ("M1", _replace_link, LC)):
            with self.subTest(line=line), self.assertRaises(gw_state._WriteRefused) as e:
                self.write(line, change)
            self.assertEqual(str(e.exception), why)
        self.assertEqual(self.lines(), [])

    def test_a_write_without_a_right_is_refused_and_said(self):
        traced = []

        async def go():
            gw_state._write_right.set(None)
            async with gw_link._get_cmd_lock():
                await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=None)
        gw_link._cmd_lock = None
        with mock.patch.object(gateway._trace, "emit", lambda tag, **kw: traced.append((tag, kw))), \
                self.assertRaises(gw_state._WriteRefused) as e:
            asyncio.run(go())
        self.assertEqual((str(e.exception), self.cmd.calls), (arming.NO_RIGHT, []))
        self.assertIn(("write.no_right", {"level": "error", "call": "mdi"}), traced)


class TestG30IsShownAfterTheDisarm(_G30Case):
    """The second synch of set_g30 follows LinuxCNC's RCS_DONE (R697)."""

    def run_it(self, at, after=None):
        c = gateway.ClientState(ip="g", ws=None, armed=True)
        c.armed_link = gw_link.link()
        self.enterContext(mock.patch.dict(gw_state._clients, {931: c}, clear=True))
        self.enterContext(mock.patch.object(gateway, "_resume_holds", arming.ResumeHolds()))
        gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
        nth = []

        def match(name, args):
            nth.append(name)
            return at(name, nth.count(name))

        async def go():
            gw_state._write_right.set(gateway._receipt_right(c))
            with (_after_a_write(_line("#5181"), after) if after is not None
                  else _at_a_write(match, lambda: gateway._revoke(c, "disarm"), True)):
                r = await gateway.handle_command({"cmd": "set_g30", "values": {"x": 120.0},
                                                  "based_on": self.stored()}, True, c.conn_key)
            await _settled()
            return r
        return asyncio.run(go())

    def test_after_the_values_went_in(self):
        r = self.run_it(lambda name, n: name == "task_plan_synch" and n == 2)
        self.assertEqual((r["ok"], r["confirmed"], r["values"]["X"]), (True, True, 120.0), r)
        self.assertEqual(self.task.names(), ["synch", "mdi", "synch"])

    def test_on_another_connection_they_are_sent_and_not_confirmed(self):
        r = self.run_it(None, after=_replace_link)
        self.assertEqual(r, {"ok": False, "confirmed": False, "error": "G30 sent, not confirmed — connection changed"})
        self.assertEqual(self.task.names(), ["synch", "mdi"])

    def test_before_them_nothing_is_written(self):
        for at, sent in ((lambda n, _i: n == "task_plan_synch", []), (lambda n, _i: n == "mdi", ["synch"])):
            self.task.calls.clear()
            r = self.run_it(at)
            self.assertEqual((r["ok"], self.task.names()), (False, sent), r)


class _TwoPrograms:
    """A is loaded and recorded, B lies beside it."""

    def setUp(self):
        super().setUp()
        rt, mod = gw_state._status_runtime, gateway._status_runtime_mod
        nc = self.enterContext(tempfile.TemporaryDirectory())
        self.a, self.b = (str(Path(nc) / n) for n in ("A.ngc", "B.ngc"))
        for f in (self.a, self.b):
            Path(f).write_text("M2\n")
        self.rt, self.record = rt, str(Path(nc) / "load.json")
        p = mod.LoadedProgram()
        p.gen_now = lambda: gw_start._calc_gen.snapshot()[0]
        self.enterContext(mock.patch.object(gw_files, "get_nc_files_dir", return_value=nc))
        for name, value in (("program", p), ("_load_record_path", self.record), ("_get_instance", lambda: (9, 42)),
                            ("_record_read", False), ("_recorded", None)):
            self.enterContext(mock.patch.object(rt, name, value))
        st = current().stat
        st.file, st.interp_state = self.a, linuxcnc.INTERP_IDLE
        mod.write_load_record(self.record, (9, 42), self.a)
        self.assertEqual(self.tick(self.a), self.a)
        self.id = gw_start._active_program_id()

    def tick(self, raw, idle=True, at=None):
        return self.rt.program_tick(raw, idle, time.monotonic() if at is None else at)

    def recorded(self):
        return gateway._status_runtime_mod.read_load_record(self.record, (9, 42))

    def still_a(self):
        self.assertEqual((self.rt.program.loaded, gw_start._active_program_id(), self.rt.program.change_pending),
                         (self.a, self.id, False))
        self.assertEqual(self.recorded(), (self.a,))


class TestALoadRefusedBeforeItsOpen(_TwoPrograms, _Right):
    """Codex R701 MT-I150: a load is a load from its open's begin. Refused
    before it, nothing was sent: the program loaded before stays the loaded
    one, and a file the interpreter opens for its own reasons proves nothing."""

    def test_what_the_interpreter_opens_after_it_is_not_adopted(self):
        r = self.act({"cmd": "load_file", "path": self.b}, at=lambda n, _a: n == "program_open", in_the_thread=True)
        self.assertEqual((r, self.cmd.names()), ({"ok": False, "error": NOT_ARMED}, []))
        self.assertEqual(self.recorded(), "unsettled", "withdrawn before, whatever comes of it")
        self.tick(self.b, idle=False)
        self.tick(self.a)
        self.still_a()

    def test_nor_what_it_opens_while_the_load_is_asked(self):
        seen = []

        def during():
            self.tick(self.b, idle=False)
            seen.append((self.rt.program.loaded, self.recorded()))
            self.revoke()
        self.act({"cmd": "load_file", "path": self.b}, at=lambda n, _a: n == "program_open", in_the_thread=True,
                 change=during)
        self.assertEqual(seen, [(self.a, "unsettled")])
        self.tick(self.a)
        self.still_a()

    def test_once_it_began_the_status_decides(self):
        """The control, and the open whose answer never came."""
        r = self.act({"cmd": "load_file", "path": self.b})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.tick(self.b, at=0.0), self.a, "a status asked for before the open shows nothing of it")
        self.assertEqual(self.tick(self.b), self.b)
        self.assertEqual((gw_start._active_program_id(), self.recorded()), (r["program_id"], (self.b,)))
        self.assertNotEqual(r["program_id"], self.id)
        # begun and unclear: the program before it never comes back by itself
        self.cmd.program_open = mock.Mock(side_effect=OSError("channel"))
        self.assertEqual(self.act({"cmd": "load_file", "path": self.a})["error"], "OSError: channel")
        self.tick(self.b)
        self.assertTrue(self.rt.program.change_pending)
        self.tick(self.b, at=time.monotonic() + 6)
        self.assertEqual((self.rt.program.loaded, self.recorded()), (None, "unsettled"))
        # … and a call that raised may have sent it: the status that shows the
        # file is this load's — only "not sent" is final (R713 MT-I172)
        current().stat.file = self.b
        self.assertEqual(self.act({"cmd": "load_file", "path": self.a})["error"], "OSError: channel")
        self.assertEqual((self.tick(self.a), self.recorded()), (self.a, (self.a,)))

    def poller(self, raw, idle=True):
        """One status tick in a thread of its own, as the poller's."""
        with ThreadPoolExecutor(1) as pool:
            pool.submit(self.tick, raw, idle).result(5)

    def test_a_refused_open_stays_refused_whatever_was_open_meanwhile(self):
        """Codex R702 MT-I153: B opened for another reason — before the load
        was asked for, during its admission, while it waits for the answer."""
        for before in (False, True):
            for during in (False, True):
                with self.subTest(before=before, during=during):
                    st = current().stat
                    st.file = self.b if before else self.a

                    def opened_otherwise():
                        st.file = self.b
                        self.tick(self.b, idle=False)

                    def refused(*_a):
                        if during:
                            self.poller(self.b, idle=False)
                        return linuxcnc.RCS_ERROR
                    self.cmd.calls.clear()
                    self.cmd.wait_complete = refused
                    r = self.act({"cmd": "load_file", "path": self.b}, at=lambda n, _a: n == "program_open",
                                 change=opened_otherwise, in_the_thread=True)
                    self.assertEqual(r, {"ok": False, "error": "LinuxCNC did not open the program"})
                    self.assertEqual(self.cmd.names(), ["program_open"])
                    for raw in (self.b, self.a):
                        self.tick(raw)
                        self.assertEqual((self.rt.program.loaded, gw_start._active_program_id(), self.recorded()),
                                         (None, None, "unsettled"))
                    self.cmd.wait_complete = lambda *_a: linuxcnc.RCS_DONE
                    self.assertTrue(self.act({"cmd": "load_file", "path": self.a})["ok"])
                    self.assertEqual(self.tick(self.a), self.a)

    def unanswered(self, **kw):
        self.cmd.calls.clear()
        with mock.patch.object(gw_lane, "_cmd_rc_failed", lambda _rc: True):
            r = self.act({"cmd": "load_file", "path": self.b}, **kw)
        self.assertEqual((r["ok"], self.cmd.names()), (True, ["program_open"]))

    def test_without_an_answer_the_file_must_have_changed_since_the_open(self):
        st = current().stat
        # B was open for another reason when the open went out: no proof
        self.unanswered(at=lambda n, _a: n == "program_open", change=lambda: setattr(st, "file", self.b),
                        in_the_thread=True)
        self.tick(self.b)
        self.assertEqual((self.rt.program.change_pending, self.recorded()), (True, "unsettled"))
        # A was: B is this open's
        st.file = self.a
        self.unanswered()
        self.assertEqual((self.tick(self.b), self.recorded()), (self.b, (self.b,)))
        # it could not be read: no name proves anything, the open's own answer does
        st.file = self.a
        with mock.patch.object(gateway, "_open_file_at_the_write", lambda: gateway.FILE_UNREAD):
            self.unanswered()
            self.tick(self.b)
            self.assertTrue(self.rt.program.change_pending)
            self.assertTrue(self.act({"cmd": "load_file", "path": self.b})["ok"])
        self.assertEqual(self.tick(self.b), self.b)

    def test_the_file_before_the_open_unread_stops_no_load(self):
        """…and proves nothing: without an answer the name is not enough."""
        st, real, asked = current().stat, current().stat.poll, []

        def poll():
            # the admission's poll goes, the one after it — the begin's — fails
            if asked:
                raise linuxcnc.error("no status")
            real()
        self.addCleanup(setattr, st, "poll", real)
        st.poll = poll
        self.unanswered(at=lambda n, _a: n == "program_open", change=lambda: asked.append(1), in_the_thread=True)
        st.poll = real
        self.tick(self.b)
        self.assertEqual((self.rt.program.change_pending, self.recorded()), (True, "unsettled"))

    def test_what_came_of_the_open_is_said_once(self):
        """In one step: an "unanswered" before the refusal is the gap a
        status takes the load over in."""
        for rc, answer in ((linuxcnc.RCS_ERROR, False), (linuxcnc.RCS_DONE, True), (2, None)):   # 2: RCS_EXEC
            self.cmd.wait_complete = lambda *_a, rc=rc: rc
            p = self.rt.program
            with mock.patch.object(p, "open_answered", wraps=p.open_answered) as said:
                self.act({"cmd": "load_file", "path": self.b})
            self.assertEqual([c.args[:2] for c in said.call_args_list], [(gw_start._calc_gen.snapshot()[0], answer)])

    def test_a_begin_that_fails_costs_the_loaded_program_nothing(self):
        """Whatever fails before the open is sent: no load was begun, so none
        waits for an answer (Fable on R702)."""
        with mock.patch.object(gw_lane._actions, "wrote_file", side_effect=RuntimeError("planted")):
            with contextlib.suppress(RuntimeError):
                self.assertFalse(self.act({"cmd": "load_file", "path": self.b})["ok"])
        self.assertEqual(self.cmd.names(), [])
        self.tick(self.a)
        self.still_a()

    def changes(self):
        return ({"cmd": "load_file", "path": self.b}, {"cmd": "unload_file"})

    def test_an_interpreter_busy_since_the_admission_gets_no_load(self):
        """Idle is asked again at the write, for the open and for the unload's abort."""
        st = current().stat
        for msg, name in zip(self.changes(), ("program_open", "abort")):
            r = self.act(msg, at=lambda n, _a, name=name: n == name,
                         change=lambda: setattr(st, "interp_state", linuxcnc.INTERP_READING))
            self.assertEqual((r, self.cmd.names()), ({"ok": False, "error": gw_lane.MACHINE_BUSY}, []))
            st.interp_state = linuxcnc.INTERP_IDLE
            self.tick(self.a)
            self.still_a()

    def test_what_happens_while_the_record_is_withdrawn_is_asked_again(self):
        """Codex R703 MT-I158: that wait holds no lock, so another command can
        come between — the whole admission stands behind it."""
        st = current().stat
        claims = gw_start._source_claims

        def runs():
            st.interp_state = linuxcnc.INTERP_READING

        def stands():
            st.interp_state = linuxcnc.INTERP_IDLE
        claim = object()
        basis = gateway._status_basis

        def ages():
            gateway._status_basis = lambda: (time.monotonic() - 3, gw_link.current_link())

        def comes_again():
            gateway._status_basis = basis
        for between, after, why in (
                (runs, stands, "A program or MDI runs — wait"),
                (ages, comes_again, gateway.STATUS_NOT_CURRENT),      # stage 3, G3
                (lambda: claims.append(claim), lambda: claims.remove(claim),
                 "A program or macro is starting or running — wait"),
                (self.revoke, lambda: None, NOT_ARMED)):
            for msg in self.changes():
                with self.subTest(why=why, cmd=msg["cmd"]):
                    self.writer.armed, self.writer.armed_link = True, gw_link.link()
                    seen = []

                    async def withdrawn():
                        seen.append((gw_link._get_cmd_lock().locked(), gw_sources._write_admission_refusal(self.ck)))
                        between()
                        return True
                    with mock.patch.object(gw_start, "_load_proof_withdrawn", withdrawn):
                        r = self.act(msg)
                    after()
                    self.assertEqual((r, self.cmd.names()), ({"ok": False, "error": why}, []))
                    # no lock, and nobody else's load, unload or program write meanwhile
                    self.assertEqual(seen, [(False, "A program is loading — wait")])
                    self.assertFalse(self.rt.program_changing)
                    self.tick(self.a)
                    self.still_a()

    def test_of_two_changes_at_once_the_second_is_refused_and_leaves_the_first_alone(self):
        """They stand in line for the lock: the change has begun when the
        first lets go of it, and the second's refusal does not end it."""
        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            with self.rt._record_lock:
                load, unload = [asyncio.ensure_future(gateway.handle_command(m, True, self.ck)) for m in self.changes()]
                refused = await asyncio.wait_for(unload, 1)
                held = (load.done(), self.rt.program_changing)
            return refused, held, await load
        gw_link._cmd_lock = None
        refused, held, loaded = asyncio.run(go())
        self.assertEqual((refused, held), ({"ok": False, "error": "A program is loading — wait"}, (False, True)))
        self.assertTrue(loaded["ok"], loaded)
        self.assertEqual((self.cmd.names(), self.rt.program_changing), (["program_open"], False))

    def test_the_answer_outlives_the_handler(self):
        """Codex R703 MT-I153: an abort ends the load's handler right after
        LinuxCNC's answer was read in the write's thread."""
        st = current().stat
        for rc, loaded in ((linuxcnc.RCS_ERROR, None), (linuxcnc.RCS_DONE, self.b)):
            self.cmd.calls.clear()
            self.cmd.wait_complete = lambda *_a, rc=rc: rc
            st.file = self.b                # open for another reason: only the answer proves this load
            completed = gw_coords._coord_completion

            async def go():
                gw_state._write_right.set(gateway._receipt_right(self.writer))
                load = asyncio.ensure_future(gateway.handle_command({"cmd": "load_file", "path": self.b}, True, self.ck))
                loop, cut = asyncio.get_running_loop(), threading.Event()

                def read(rc, command):
                    completed(rc, command)
                    if command.name == "program_open":
                        loop.call_soon_threadsafe(lambda: (load.cancel(), cut.set()))
                        assert cut.wait(2)
                with mock.patch.object(gw_coords, "_coord_completion", read):
                    await asyncio.wait({load}, timeout=5)
                self.assertTrue(load.cancelled())
            gw_link._cmd_lock = None
            asyncio.run(go())
            self.assertEqual(self.cmd.names(), ["program_open"])
            self.tick(self.b, idle=False)
            self.assertEqual((self.rt.program.loaded, self.recorded()), (loaded, (loaded,) if loaded else "unsettled"))

    def test_an_open_that_was_not_sent_is_no_load(self):
        """Codex R713 MT-I172: B, opened by someone else later, was taken for
        this load. The handler cancelled with the write, or not. As after
        LinuxCNC's own refusal the program before it is not loaded either."""
        for cut in (False, True):
            with self.subTest(cancelled=cut):
                async def go(cut=cut):
                    gw_state._write_right.set(gateway._receipt_right(self.writer))
                    load = asyncio.ensure_future(gateway.handle_command({"cmd": "load_file", "path": self.b}, True, self.ck))
                    loop, done = asyncio.get_running_loop(), threading.Event()

                    def nothing_sent(*_a):
                        self.poller(self.b, idle=False)
                        if cut:
                            loop.call_soon_threadsafe(lambda: (load.cancel(), done.set()))
                            assert done.wait(2)
                    self.cmd.program_open = nothing_sent
                    await asyncio.wait({load}, timeout=5)
                    return load.cancelled() or load.result()
                gw_link._cmd_lock = None
                self.cmd.serial = 40
                self.assertEqual(asyncio.run(go()), cut or {"ok": False, "error": gw_lane.NOT_SENT})
                for raw in (self.b, self.a):
                    self.tick(raw)
                    self.assertEqual((self.rt.program.loaded, gw_start._active_program_id(), self.recorded()),
                                     (None, None, "unsettled"))
                self.cmd.serial, self.cmd.program_open = None, lambda *_a: None
                self.assertTrue(self.act({"cmd": "load_file", "path": self.a})["ok"])
                self.assertEqual(self.tick(self.a), self.a)

    def held_publication(self):
        """A refused load, then the poller in the middle of writing A's proof
        again: (entered, release, its future)."""
        self.act({"cmd": "load_file", "path": self.b}, at=lambda n, _a: n == "program_open", in_the_thread=True)
        self.assertEqual(self.recorded(), "unsettled")
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        entered, release = threading.Event(), threading.Event()
        real = os.replace

        def replace(src, dst, **kw):
            if dst == self.record and json.loads(Path(src).read_text()).get("loaded") == self.a:
                entered.set()
                release.wait(10)
            return real(src, dst, **kw)
        self.enterContext(mock.patch.object(os, "replace", replace))
        pool = self.enterContext(ThreadPoolExecutor(1))
        self.addCleanup(release.set)
        job = pool.submit(self.tick, self.a)
        self.assertTrue(entered.wait(5))
        return release, job

    def test_an_older_publication_never_lands_on_a_withdrawal(self):
        """Codex R702 MT-I154: no open goes out before the older write is
        done; from the open on the disk names no program."""
        release, job = self.held_publication()
        real, at_open = self.cmd.program_open, []

        def program_open(path):
            at_open.append((release.is_set(), self.recorded()))
            return real(path)
        self.cmd.program_open = program_open

        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            load = asyncio.ensure_future(gateway.handle_command({"cmd": "load_file", "path": self.b}, True, self.ck))
            turns = 0
            while turns < 20:           # the loop runs on while the load waits for the disk
                await asyncio.sleep(0.005)
                turns += 1
            self.assertEqual((load.done(), self.cmd.names()), (False, []))
            release.set()
            return await load
        gw_link._cmd_lock = None
        r = asyncio.run(go())
        job.result(5)
        self.assertTrue(r["ok"], r)
        self.assertEqual(at_open, [(True, "unsettled")])
        self.assertEqual(self.recorded(), "unsettled")
        self.assertEqual((self.tick(self.b), self.recorded()), (self.b, (self.b,)))

    def test_a_disk_that_does_not_answer_refuses_the_load_and_holds_up_no_stop(self):
        """Codex R703 MT-I158 / MT-I159: the wait holds neither the lock nor a
        thread a command is written from, and is never waited twice."""
        release, job = self.held_publication()

        async def go():
            # one common thread: a withdrawal in it would stop whoever needs one
            asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1))
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            load = asyncio.ensure_future(gateway.handle_command(self.changes()[0], True, self.ck))
            while gw_start._record_withdrawal is None or not gw_start._record_withdrawal.running():
                await asyncio.sleep(0.005)
            self.assertFalse(gw_link._get_cmd_lock().locked())
            for stop in ("spindle_stop", "abort"):
                r = await asyncio.wait_for(gateway.handle_command({"cmd": stop}, False, None), 1)
                self.assertTrue(r["ok"], r)
            self.assertEqual(self.cmd.names(), ["spindle", "abort"])
            await asyncio.wait_for(asyncio.to_thread(lambda: None), 1)
            load.cancel()
            done, _ = await asyncio.wait({load}, timeout=1)
            self.assertTrue(done, "an abort waited for the disk")
            self.assertTrue(load.cancelled())
            self.assertFalse(self.rt.program_changing)
            # its withdrawal still waits: the next ones are refused at once
            self.cmd.calls.clear()
            for msg, word in zip(self.changes(), ("loaded", "unloaded")):
                t = time.monotonic()
                r = await gateway.handle_command(msg, True, self.ck)
                self.assertEqual((r, self.cmd.names()),
                                 ({"ok": False, "error": f"Load record not writable — nothing {word}"}, []))
                self.assertLess(time.monotonic() - t, gw_start.LOAD_RECORD_WAIT_S / 2)
                self.assertFalse(self.rt.program_changing)
            self.assertFalse(release.is_set() or job.done())
        gw_link._cmd_lock = None
        asyncio.run(go())
        release.set()
        job.result(5)
        # the late withdrawal finds its load given up: the program is still proven
        self.assertIs(gw_start._record_withdrawal.result(5), False)
        self.still_a()
        # and a wait that ends by itself
        release, job = self.held_publication()
        with mock.patch.object(gw_start, "LOAD_RECORD_WAIT_S", 0.05):
            r = self.act(self.changes()[0])
        self.assertEqual((r, self.cmd.names()), ({"ok": False, "error": "Load record not writable — nothing loaded"}, []))
        release.set()
        job.result(5)
        gw_start._record_withdrawal.result(5)

    def test_an_unload_refused_before_its_first_write_unloads_nothing(self):
        r = self.act({"cmd": "unload_file"}, at=lambda n, _a: n == "abort", in_the_thread=True)
        self.assertEqual((r, self.cmd.names()), ({"ok": False, "error": NOT_ARMED}, []))
        self.tick(self.a)
        self.still_a()
        # …after it: not known any more
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        r = self.act({"cmd": "unload_file"}, at=lambda n, _a: n == "reset_interpreter", in_the_thread=True)
        self.assertEqual((r["ok"], self.cmd.names()), (False, ["abort"]))
        self.tick(self.a)
        self.assertEqual((self.rt.program.loaded, self.recorded()), (None, "unsettled"))


class TestTheToolTablesLoad(_Tools):
    """The file is replaced: LinuxCNC loads it, whoever disarmed — and only
    these bytes (R697 MT697-03)."""

    def run_it(self, after):
        write = gateway.write_tool_table
        self.writer.armed_link = gw_link.link()

        def committed(*a):
            data = write(*a)
            self.writer.armed, self.writer.revocation = False, self.writer.revocation + 1
            after()
            return data

        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            await gateway._execute_client_command(901, self.writer, None, {
                "cmd": "save_tool", "tool_number": 1, "z_offset": 49.0, "expected": self.expect(1)})
        gw_link._cmd_lock = None
        with mock.patch.object(gateway, "write_tool_table", committed), \
                mock.patch.object(gw_tools, "TOOL_RELOAD_WAIT_S", .1):
            asyncio.run(go())
        return self.replies[-1]

    def test_its_own_bytes_are_loaded(self):
        r = self.run_it(lambda: None)
        self.assertEqual((r["ok"], r["reload"], self.io.loads), (True, "confirmed", 1), r)

    def test_another_writers_are_not(self):
        r = self.run_it(lambda: self.table.write_text(TABLE.replace("Z50", "Z77")))
        self.assertEqual((r["reload"], self.io.loads), ("reload not sent", 0), r)
        self.assertEqual([k.get("msg") for e, k in self.events if e == "tools.reload_not_sent"],
                         [gw_tools.TOOL_RELOAD_FILE_CHANGED], self.events)

    def test_a_table_that_cannot_be_read_again_is_not(self):
        r = self.run_it(lambda: self.table.unlink())
        self.assertEqual((r["reload"], self.io.loads), ("reload not sent", 0), r)


class TestATableThatHangs(_Tools):
    """Codex R704 MT-I162: the file is read again before LinuxCNC loads it.
    While that disk does not answer, the stops go out; nothing else does."""

    def setUp(self):
        super().setUp()
        self.writer.armed_link = gw_link.link()
        self.cmd = _RecordingCmd()
        self.io.jog, self.io.abort, self.io.mode = self.cmd.jog, self.cmd.abort, self.cmd.mode
        self.io.wait_complete = lambda *_a: linuxcnc.RCS_DONE
        self.enterContext(mock.patch.object(gw_state, "_jog_leases", jog_lease.LeaseTable()))
        self.enterContext(mock.patch.object(gateway, "_resume_holds", arming.ResumeHolds()))
        self.enterContext(mock.patch.object(gateway, "_shutting_down", False))
        self.enterContext(mock.patch.dict(gw_lane._jogs.rows, clear=True))

    def jogs(self):
        return [a for n, a, _k in self.cmd.calls if n == "jog"]

    def command(self, msg):
        gateway._receive_jog_lease(self.writer.conn_key, msg, shown_now())
        gw_state._write_right.set(dataclasses.replace(gw_state._write_right.get(), cmd=msg["cmd"]))
        return asyncio.create_task(gateway.handle_command(msg, True, self.writer.conn_key))

    def hanging(self, before, during):
        """`before()`, then an edit whose second read of the file hangs while
        `during(edit)` runs; returns the edit's reply."""
        reached, release, read = threading.Event(), threading.Event(), gw_tools._read_table_bytes

        def hangs(path):
            if getattr(gw_state._write_right.get(), "name", "") == "tool_table_reload":
                reached.set()
                assert release.wait(5)
            return read(path)

        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            await before()
            edit = self.command({"cmd": "add_tool", "tool_number": 8})
            try:
                self.assertTrue(await asyncio.to_thread(reached.wait, 3), edit)
                self.assertTrue(gw_link._get_cmd_lock().locked())
                await during(edit)
                self.assertEqual(self.io.loads, 0)
            finally:
                release.set()
            reply, = await asyncio.gather(edit, return_exceptions=True)
            await _settled()
            return reply
        gw_link._cmd_lock = None
        with mock.patch.object(gw_tools, "_read_table_bytes", hangs), \
                mock.patch.object(gw_tools, "TOOL_RELOAD_WAIT_S", .1):
            return asyncio.run(go())

    async def jogging(self):
        r = await self.command({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})
        self.assertTrue(r["ok"], r)

    async def out(self, *jogs):
        for _ in range(200):
            if self.jogs()[1:] == list(jogs):
                return
            await asyncio.sleep(0.01)
        self.assertEqual(self.jogs()[1:], list(jogs))

    def test_the_jogs_stop_whoever_owes_it(self):
        async def expiry(_edit):
            await asyncio.sleep(max(0, gw_state._jog_leases.get((self.writer.conn_key, 1)).deadline - time.monotonic()))

        async def disarmed(_edit):
            gateway._revoke(self.writer, "disarm")

        async def let_go(_edit):
            self.command({"cmd": "jog_stop", "axis": 0})

        async def gesture_end(_edit):
            self.command({"cmd": "jog_lease_end", "lease": 1})

        async def faulted_change(_edit):      # no change at all: it ends its lease, and answers at once
            await asyncio.wait_for(self.command(
                {"cmd": "jog_change", "stop": [], "axes": [{"axis": 1, "vel": "x"}], "lease": 1}), 1)
        for how in (expiry, disarmed, let_go, gesture_end, faulted_change):
            with self.subTest(how=how.__name__):
                self.cmd.calls.clear()
                self.io.loads, gw_state._jog_leases = 0, jog_lease.LeaseTable()
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                self.table.write_text(TABLE)
                self.io.show()

                async def during(edit, how=how):
                    await how(edit)
                    await self.out((JS, 0, 0))
                self.assertTrue(self.hanging(self.jogging, during)["ok"])
                self.assertEqual((self.io.loads, gw_lane._jogs.rows), (1, {}))

    def test_a_disarms_stop_without_a_lease(self):
        """No lease's expiry beside it: the disarm's own stop comes in."""
        async def before():
            self.assertTrue((await self.command({"cmd": "jog_cont", "axis": 0, "vel": 5.0}))["ok"])

        async def during(_edit):
            gateway._revoke(self.writer, "disarm")
            await self.out((JS, 0, 0))
        self.assertTrue(self.hanging(before, during)["ok"])
        self.assertEqual((self.io.loads, gw_lane._jogs.rows), (1, {}))

    def test_the_move_offs_fence_stop(self):
        """It comes in too. Its DONE is awaited for a moment, and meanwhile no
        other write goes out: the reload says by name that it was not sent.
        What was received before it starts nothing, like at every early stop."""
        lk = gw_link.link()
        rec = gateway._sl.MoveOff("step", None, lk, lk.seq, 0, "X", 0, 1, -1., 0., -.5, 100., 1, phase="running")
        self.enterContext(mock.patch.object(gw_lane, "_move_off", rec))
        self.enterContext(mock.patch.object(gw_lane, "_sl_latch", None))

        async def before():
            gw_lane._jogs.rows[0] = (1, 0, None, next(gw_lane._jogs._generation), lk)
            self.cmd.jog(gateway.linuxcnc.JOG_INCREMENT, 1, 0, 1., .5)

        async def during(_edit):
            older = gateway._receipt_right(self.writer)
            self.fence = asyncio.create_task(gateway._sl_fence_stop(rec))
            await self.out((JS, 1, 0))
            self.assertEqual([gw_state._arrivals.holds_back(r) for r in (older, gateway._receipt_right(self.writer))],
                             [True, False])
        r = self.hanging(before, during)
        self.assertEqual((r["reload"], self.io.loads, gw_lane._jogs.rows), ("reload not sent", 0, {}), r)
        self.assertIn("T8 ", self.table.read_text())

    def test_a_change_of_direction_stops_at_once_and_starts_nothing(self):
        async def during(_edit):
            r = await asyncio.wait_for(self.command(
                {"cmd": "jog_change", "stop": [0], "axes": [{"axis": 1, "vel": 5.0}], "lease": 1}), 1)
            self.assertEqual((r, self.jogs()[1:]), ({"ok": False, "error": gw_state.STOP_CAME_FIRST}, [(JS, 0, 0)]))
        current().stat.axis_mask = 7
        self.assertTrue(self.hanging(self.jogging, during)["ok"])
        self.assertEqual((self.jogs()[1:], gw_lane._jogs.rows, self.io.loads), ([(JS, 0, 0)], {}, 1))

    def test_an_abort_that_takes_the_edit_away(self):
        """The edit's handler is cancelled, its section goes on: the abort
        first, then the one reload — and the ledger holds nothing after it."""
        async def nothing():
            pass

        async def during(edit):
            self.writer.cmd_inflight, self.writer.cmd_inflight_msg = "add_tool", {"cmd": "add_tool"}
            self.writer.cmd_inflight_task = edit
            self.assertEqual(gateway._preempt_inflight("abort", 7), 1)
            r = await asyncio.wait_for(gateway.handle_command({"cmd": "abort"}, False, None), 2)
            self.assertEqual((r, self.cmd.names(), edit.done()), ({"ok": True}, ["abort"], False))
        self.enterContext(mock.patch.object(gw_lane, "_actions", gw_lane.ActionLedger()))
        r = self.hanging(nothing, during)
        self.assertEqual((r["ok"], self.io.loads, self.cmd.names()), (True, 1, ["abort"]), r)
        self.assertIn("T8 ", self.table.read_text())
        self.assertEqual([o.what for a in gw_lane._actions._actions.values() for o in a.observers],
                         ["load_tool_table"], "its own observer, begun after the abort")

    def test_changed_while_it_hung_it_is_not_loaded(self):
        async def nothing():
            pass

        async def during(_edit):
            self.table.write_text(TABLE.replace("Z50", "Z77"))
        self.assertEqual((self.hanging(nothing, during)["reload"], self.io.loads), ("reload not sent", 0))

        async def relinked(_edit):
            link_fixture.publish(current().stat, _RecordingCmd(), gw_link.link().err)

        async def another_instance(_edit):
            self.enterContext(mock.patch.object(gw_instance, "_bound_instance", (1, 2)))
        for during in (another_instance, relinked):
            self.table.write_text(TABLE)
            self.io.show()
            with self.subTest(during=during.__name__):
                self.assertEqual((self.hanging(nothing, during)["reload"], self.io.loads), ("reload not sent", 0))

    def test_changed_under_the_second_read_it_is_not_loaded(self):
        """The same bytes out of a file replaced meanwhile prove nothing."""
        read = gw_tools._read_table_bytes

        async def nothing(*_edit):
            pass

        def torn(path):
            data, same, mtime = read(path)
            return data, same and getattr(gw_state._write_right.get(), "name", "") != "tool_table_reload", mtime
        with mock.patch.object(gw_tools, "_read_table_bytes", torn):
            r = self.hanging(nothing, nothing)
        self.assertEqual((r["reload"], self.io.loads), ("reload not sent", 0))

    def test_no_longer_the_owners_it_is_not_read_at_all(self):
        owner = gw_tools._tool_owner()
        link_fixture.publish(current().stat, _RecordingCmd(), gw_link.link().err)

        async def go():
            async with gw_link._get_cmd_lock():
                return await gw_tools._reload_tool_table(b"", owner)
        gw_link._cmd_lock = None
        with mock.patch.object(gw_tools, "_read_table_bytes", side_effect=AssertionError("read")) as read:
            job = asyncio.run(go())
        self.assertEqual((read.call_count, job.outcome), (0, "reload not sent"))


class TestHalOutputs(_Right):
    """Plan v5 §8: HAL messages ask the same right as NML."""

    def setUp(self):
        super().setUp()
        for name, value in (("_comp_open", None), ("_comp_count", itertools.repeat(4))):
            p = mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)

    def behind_the_lock(self, msg, revoke=True):
        """`msg` waits for the lock; the disarm lands before it gets it."""
        out = []

        async def outcome(*_a):
            return {"ok": True}

        async def go():
            gw_state._write_right.set(gateway._receipt_right(self.writer))
            async with gw_link._get_cmd_lock():
                t = asyncio.create_task(gateway.handle_command(msg, True, self.ck))
                await asyncio.sleep(0.01)
                if revoke:
                    self.revoke()
            out.append(await t)
            await _settled()
        gw_state._shared_status = _payload(inpos=True, current_vel=0.0)
        gw_link._cmd_lock = None
        with mock.patch.object(gateway, "_chain", link_fixture.chain(True)), \
                mock.patch.object(gateway._hb_life, "beating", True), \
                mock.patch.object(gateway, "_estop_reset_outcome", outcome), \
                mock.patch.object(gw_instance, "_request_process_shutdown", lambda why: self.hal.append({"shutdown": why})):
            asyncio.run(go())
        return out[0]

    CASES = (({"cmd": "estop_reset"}, [{"trip_reset": True}, {"connected": True}]),
             ({"cmd": "set_compensation", "enable": False}, [{"compensation_enable": False, "compensation_number": 8}]),
             ({"cmd": "shutdown"}, [{"shutdown": "web UI shutdown"}]))

    def test_disarmed_at_the_lock_nothing_leaves(self):
        for msg, _sent in self.CASES:
            with self.subTest(cmd=msg["cmd"]):
                self.hal.clear()
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                r = self.behind_the_lock(msg)
                self.assertEqual((r, self.hal, self.cmd.calls), ({"ok": False, "error": NOT_ARMED}, [], []))

    def test_armed_each_reaches_its_output(self):
        for msg, sent in self.CASES:
            with self.subTest(cmd=msg["cmd"]):
                self.hal.clear()
                self.assertTrue(self.behind_the_lock(msg, revoke=False)["ok"])
                self.assertEqual(self.hal, sent)

    def test_disarmed_during_the_admission_nothing_leaves(self):
        """The thread's LAST question: the disarm lands after every other
        check of the HAL write was passed."""
        status = dict(compensation_method=1, eoffset_enabled=False)
        for msg in ({"cmd": "set_compensation", "enable": False}, {"cmd": "set_compensation", "enable": True, "map": 7, "earlier": False},
                    {"cmd": "set_compensation_method", "method": 1}):
            with self.subTest(**msg):
                self.hal.clear()
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                real, asked = gw_link._link_is_current, []

                def current(lk, real=real, asked=asked):
                    out = real(lk)
                    if threading.current_thread() is not threading.main_thread() and not asked:
                        asked.append(lk)
                        # as _revoke does, from the thread: single assignments
                        self.writer.revocation += 1
                        self.writer.armed = False
                    return out
                with mock.patch.object(gw_link, "_link_is_current", current), \
                        mock.patch.object(gw_state, "_controller_read", lambda _a: gw_state._ControllerRead(state(), None, None, None)), \
                        mock.patch.object(gw_state, "_gate_on", lambda *_a: None), \
                        mock.patch.object(gateway, "check_command", lambda *_a, **_k: None, create=True), \
                        mock.patch.object(gateway, "_surface_map_refusal", lambda *_a: None), \
                        mock.patch.object(gw_state, "_reader_fresh_snapshot", lambda: {
                            **COMP_OFF}), \
                        mock.patch.object(gateway, "_hal_pin_vars", lambda: True):
                    r = self.act(msg, **status)
                self.assertTrue(asked, r)
                self.assertEqual((r, self.hal), ({"ok": False, "error": NOT_ARMED}, []))
                self.assertIsNone(gw_state._comp_open, "an ON that never left is not open")

    def test_an_answer_about_the_compensation_keeps_asking(self):
        """Each write of `comp_answer` asks the right: disarmed at its switch
        nothing leaves; disarmed between the OFF and the way on, the program
        stays where it stands."""
        pins = {"z_eoffset_enable": True, "z_eoffset": -0.4}
        for halt in (True, False):
            for cut in ("at the switch", "after it", None):
                asks = CompAsks()
                if halt:
                    asks.message("WEBUI_COMP_HALT=1 T5.0", (7, None))
                else:
                    for idle in (False, True):
                        asks.step(idle=idle, paused=False, program=True, comp_on=True)
                pins.update(z_eoffset_enable=True, z_eoffset=-0.4)
                self.hal.clear()
                self.cmd.calls.clear()
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                st = current().stat
                st.task_mode, st.interp_state, st.paused = (linuxcnc.MODE_AUTO, linuxcnc.INTERP_PAUSED if halt
                                                            else linuxcnc.INTERP_IDLE, halt)

                def send(m, cut=cut):
                    self.hal.append(m)
                    pins.update(z_eoffset_enable=False, z_eoffset=0.0, comp_on_done=m["compensation_number"], comp_map_on=0)
                    if cut == "after it":
                        self.writer.revocation += 1
                        self.writer.armed = False
                    return True
                msg = {"cmd": "comp_answer", "ask": asks.now.id, "choice": "off"}
                with self.subTest(halt=halt, cut=cut), mock.patch.object(gw_state, "_comp_asks", asks), \
                        mock.patch.object(gw_state, "_hal_send", send), \
                        mock.patch.object(gateway, "_COMP_PROOF_S", 0.2), \
                        mock.patch.object(gw_state, "_reader_current_now", lambda: (dict(pins), time.monotonic())), \
                        mock.patch.object(gw_state, "_reader_fresh_snapshot", lambda: dict(pins)):
                    if cut == "at the switch":
                        real = gw_state._admitted_hal_write

                        async def revoked(*a, real=real, **k):
                            self.revoke()
                            return await real(*a, **k)
                        with mock.patch.object(gw_state, "_admitted_hal_write", revoked):
                            r = self.act(msg, interp_state=st.interp_state, paused=halt)
                    else:
                        r = self.act(msg, interp_state=st.interp_state, paused=halt)
                    self.assertEqual([(m["compensation_enable"], m["compensation_number"] % 2) for m in self.hal],
                                     [] if cut == "at the switch" else [(False, 0)], r)
                    self.assertEqual("auto" in self.cmd.names(), halt and cut is None, r)
                    self.assertEqual(r["ok"], cut is None or (cut == "after it" and not halt), r)

    def test_a_reset_cut_after_its_pulse_says_so(self):
        with mock.patch.object(gateway, "_chain", link_fixture.chain(True)):
            r = self.act({"cmd": "estop_reset"}, at=lambda n, _a: n == "state", in_the_thread=True)
            self.assertEqual(r, {"ok": False, "error": "Disarmed — NML reset not sent"})
            self.assertEqual((self.hal, self.cmd.names()), ([{"trip_reset": True}], []))
            self.assertTrue(gateway._chain.held)

    def test_a_reset_on_another_connection_after_its_pulse_says_so(self):
        """R701 MT-I149: the connection changed WITH the pulse — before the
        NML write was prepared."""
        new = []

        def pulse(p):
            self.hal.append(link_fixture.hal_frame(p))
            new.append(_replace_link())
            return True
        with mock.patch.object(gateway, "_chain", link_fixture.chain(True)), mock.patch.object(gw_state, "_hal_send", pulse):
            r = self.act({"cmd": "estop_reset"})
            self.assertEqual(r, {"ok": False, "error": "Connection changed — NML reset not sent"})
            self.assertEqual((self.hal, self.cmd.calls, new[0].calls), ([{"trip_reset": True}], [], []))
            self.assertTrue(gateway._chain.held)

    def test_a_handler_without_its_own_right_is_refused_and_said(self):
        """R701 MT-I148: the pulse and the shutdown leave in the handler's own
        step: no write thread asks after them. The others: the same answer
        before anything else happens."""
        other = arming.FollowUp("g30_confirm", gw_link.link(), frozenset({gw_lane._CALL_SYNCH}))
        for msg in (self.CASES[0][0], self.CASES[2][0], {"cmd": "machine_on"}, {"cmd": "tool_change", "tool_number": 5}):
            for right, tag in ((None, "write.no_right"), (other, "write.outside_follow_up")):
                with self.subTest(cmd=msg["cmd"], right=right):
                    self.hal.clear()
                    traced = []
                    with mock.patch.object(gateway, "_receipt_right", lambda _c, right=right: right), \
                            mock.patch.object(gateway._trace, "emit", lambda t, *_a, **_k: traced.append(t)), \
                            mock.patch.object(gw_instance, "_request_process_shutdown",
                                              lambda why: self.hal.append({"shutdown": why})):
                        r = self.act(msg)
                    self.assertEqual((r, self.hal, self.cmd.calls), ({"ok": False, "error": arming.NO_RIGHT}, [], []))
                    self.assertIn(tag, traced)

    def sim_trip(self, revoke_before):
        ran = []
        real = gw_state._write_refusal
        asked = []

        def refusal(*a):
            if a:                # the handler's own first question
                return real(*a)
            asked.append(a)
            if len(asked) == revoke_before:
                self.writer.armed = False
            return real(*a)

        def run(argv, **_kw):
            ran.append(argv[1:])
            return types.SimpleNamespace(returncode=0, stderr="")
        with mock.patch.object(gw_state, "_write_refusal", refusal), mock.patch.object(gateway.subprocess, "run", run):
            r = self.act({"cmd": "simulate_probe_trip"})
        return r, ran

    def test_the_sim_trip_before_the_unlink_and_before_the_set(self):
        unlink, up, down = (["unlinkp", "qtpyvcp.probe-in.out"], ["sets", "probe-in", "1"], ["sets", "probe-in", "0"])
        self.assertEqual(self.sim_trip(1), ({"ok": False, "error": NOT_ARMED}, []))
        self.writer.armed = True
        self.assertEqual(self.sim_trip(2), ({"ok": False, "error": NOT_ARMED}, [unlink]), "nothing set: no reset")
        self.writer.armed = True
        self.assertEqual(self.sim_trip(0), ({"ok": True}, [unlink, up, down]))


class TestWhatEachRevocationLeaves(_Right):
    """Plan v5 §2's table: the stop owed, the resume entry, the number."""

    def revoked(self, why, hb_age=0.0):
        stops = []

        async def stop(lk):
            stops.append(lk)
            return []

        async def go():
            self.writer.last_hb_mono = time.monotonic() - hb_age
            gateway._revoke(self.writer, why)
            locked = gateway._resume_holds.peek(self.writer.session_id, time.monotonic(), lambda _l: True)
            await _settled()
            return locked, gateway._resume_holds.peek(self.writer.session_id, time.monotonic(), lambda _l: True)
        gw_link._cmd_lock = None
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        self.writer.session_id = "s"
        gateway._resume_holds.begin("s", gw_link.link())        # an older one
        with mock.patch.object(gateway, "_jog_stop_for_client", stop), mock.patch.object(gateway, "_shutting_down", False):
            entry = asyncio.run(go())
        return len(stops), *entry

    def test_each_way(self):
        pending, granted, none = "stop_pending", "granted", "no_match"
        for why, age, want in (("disarm", 0.0, (1, pending, granted)), ("disarm", 5.0, (1, pending, granted)),
                               ("disconnect", 0.5, (1, pending, granted)), ("disconnect", 2.5, (1, none, none)),
                               ("hb_stall", 3.5, (1, none, none)), ("not_connected", 0.0, (0, none, none)),
                               ("link_changed", 0.0, (0, none, none)), ("shutdown", 0.0, (0, none, none))):
            with self.subTest(why=why, hb_age=age):
                n = self.writer.revocation
                self.assertEqual(self.revoked(why, age), want)
                self.assertEqual((self.writer.armed, self.writer.armed_link, self.writer.revocation), (False, None, n + 1))

    def test_unarmed_it_owes_nothing_and_still_takes_an_older_arm(self):
        self.writer.armed, self.writer.armed_link = False, None
        right = gateway._receipt_right(self.writer)
        self.assertIsNone(gateway._arm_refusal(self.writer, right))
        self.revoke()
        self.assertEqual(gateway._arm_refusal(self.writer, right), arming.DISARMED_MEANWHILE)
        self.assertIsNone(gateway._arm_refusal(self.writer, gateway._receipt_right(self.writer)), "a later one arms")

    def test_armed_on_the_former_connection_it_arms_on_no_other(self):
        """The connection changed, its disarm has not run yet: an arm here
        would move the client over and the disarm would find nothing to do."""
        self.writer.armed, self.writer.armed_link = True, gw_link.link()
        self.assertIsNone(gateway._arm_refusal(self.writer, gateway._receipt_right(self.writer)), "armed already")
        _replace_link()
        right = gateway._receipt_right(self.writer)
        self.assertIs(right.link, gw_link.link())
        self.assertEqual(gateway._arm_refusal(self.writer, right), arming.DISARMED_MEANWHILE)


class TestAStopGoesToItsOwnLink(_Right):
    """R698 MT698-01, R699 MT699-03: an automatic stop is written on the Link
    its jog was booked on, or not at all — and said once."""

    def disarm_with(self, change=None, between=None):
        gw_state._shared_status = _payload(inpos=True, current_vel=0.0)

        async def go():
            async with gw_link._get_cmd_lock():
                self.revoke()
                await asyncio.sleep(0)
                if change is not None:
                    self.b = change()
            with contextlib.ExitStack() as stack:
                if between is not None:
                    stack.enter_context(_at_a_write(lambda n, a: n == "jog" and a[2] == 1, between))
                await _settled()
        gw_link._cmd_lock = None
        asyncio.run(go())

    def test_a_disarms_stop(self):
        for leased in (True, False):
            with self.subTest(leased=leased):
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                self.cmd.calls.clear()
                msg = {"cmd": "jog_cont", "axis": 0, "vel": 5.0, **({"lease": 1} if leased else {})}
                self.assertTrue(self.send_as(self.receive(msg) if leased else msg)["ok"])
                self.disarm_with()
                self.assertEqual((self.stops(), gw_lane._jogs.rows), ([(JS, 0, 0)], {}))

    def test_on_a_changed_connection_nothing_is_stopped_there(self):
        self.assertTrue(self.jog(1)["ok"])
        self.disarm_with(_replace_link)
        self.assertEqual((self.stops(), self.b.calls), ([], []))
        self.assertIn(0, gw_lane._jogs.rows, "its stop did not go out: it stays booked")

    def test_a_jog_of_the_new_connection_is_not_the_old_ones_to_stop(self):
        """Another client jogs on the new Link while the old debt still waits."""
        def then():
            b = _replace_link()
            gw_lane._jogs.rows[0] = (*row[:-1], gw_link.link()) if row[-1] is old else None
            return b
        old = gw_link.link()
        self.assertTrue(self.send_as({"cmd": "jog_cont", "axis": 0, "vel": 5.0})["ok"])
        row = gw_lane._jogs.rows[0]
        self.assertIs(gateway._jog_row_link(row), old)
        self.disarm_with(then)
        self.assertIs(gateway._jog_row_link(gw_lane._jogs.rows[0]), gw_link.link())
        self.assertEqual((self.stops(), self.b.calls), ([], []))

    def test_a_jog_of_the_former_connection_is_said_whatever_the_machine_does(self):
        """Owed on today's Link: the former one's jog is not its to stop, and
        named — with the machine off too, where nothing is stopped at all."""
        self.assertTrue(self.send_as({"cmd": "jog_cont", "axis": 0, "vel": 5.0})["ok"])
        b = _replace_link()
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                gw_link.link().stat.enabled = enabled
                gw_link._cmd_lock = None

                async def go():
                    async with gw_link._get_cmd_lock():
                        return await gateway._jog_stop_for_client(gw_link.link())
                self.assertEqual(asyncio.run(go()), [0])
                self.assertEqual((self.stops(), b.calls, 0 in gw_lane._jogs.rows), ([], [], True))

    def test_a_stop_bound_to_a_connection_writes_to_no_other(self):
        """_send_jog_stop's own check, whoever calls it: the Link named is the
        published one AND the booking's."""
        self.assertTrue(self.send_as({"cmd": "jog_cont", "axis": 0, "vel": 5.0})["ok"])
        old, row = gw_link.link(), gw_lane._jogs.rows[0]

        def stop(conn):
            async def go():
                async with gw_link._get_cmd_lock():
                    await gw_lane._send_jog_stop(0, conn=conn)
            gw_link._cmd_lock = None
            with self.assertRaises(gw_state._WriteRefused) as caught:
                asyncio.run(go())
            return str(caught.exception)
        b = _replace_link()
        # booked on the former one, the stop bound to the new one
        self.assertEqual(stop(gw_link.link()), gw_lane.JOG_STOP_LINK_CHANGED)
        # booked on the new one, the stop bound to the former
        gw_lane._jogs.rows[0] = (*row[:-1], gw_link.link())
        self.assertIn(stop(old), (gw_lane.JOG_STOP_LINK_CHANGED, gw_link.LINK_CHANGED))
        self.assertEqual((self.stops(), b.calls, 0 in gw_lane._jogs.rows), ([], [], True))

    def test_changed_between_two_axes(self):
        for ax in (0, 1):
            self.assertTrue(self.jog(1, axis=ax)["ok"])
        self.disarm_with(between=lambda: setattr(self, "b", _replace_link()))
        self.assertEqual((self.stops(), self.b.calls), ([(JS, 0, 0)], []))
        self.assertEqual(set(gw_lane._jogs.rows), {1})

    def test_the_reply_names_an_axis_that_was_not_stopped(self):
        self.assertTrue(self.jog(1)["ok"])
        told = []
        with mock.patch.object(gateway, "_client_reply", lambda _c, f: (told.append(f), True)[1]):
            async def go():
                async with gw_link._get_cmd_lock():
                    gateway._revoke(self.writer, "disarm", {"req_id": "d"})
                    _replace_link()
                await _settled()
            gw_link._cmd_lock = None
            asyncio.run(go())
        self.assertEqual([f for f in told if f.get("cmd") == "arm"],
                         [{"type": "reply", "cmd": "arm", "ok": True, "armed": False, "stop_failed": [0], "req_id": "d"}])

    def test_the_leases_expiry_tells_the_page_whatever_the_new_connection_does(self):
        for auto in (False, True):
            with self.subTest(auto=auto):
                self.notes.clear()
                gw_lane._jogs.rows.clear()
                self.writer.armed, self.writer.armed_link = True, gw_link.link()
                self.controller()
                self.assertTrue(self.jog(7 + auto)["ok"])
                self.disarm_with(_replace_link)
                if auto:
                    self.controller(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_READING)
                self.expire(7 + auto)
                self.assertIsNone(self.lease(7 + auto), "settled: no later end says it again")
                self.assertNotIn("jog", self.b.names())
                self.assertIn(0, gw_lane._jogs.rows)
                failed = [f["stop_failed"] for _ck, f in self.notes if f.get("stop_failed")]
                self.assertEqual(failed, [[0]], "said once")


class TestTheMoveOffsStop(_SL):
    """R699: the fence stop of a safe move-off, its Link replaced while it
    waits for the lock and no status cycle saw it yet."""

    def fence(self, change):
        self.at(-.5, 0., -1.)
        self.warm()
        self.assertTrue(self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5., "distance": 1.})["ok"])
        rec = gw_lane._move_off
        b = []

        async def go():
            async with gw_link._get_cmd_lock():
                job = asyncio.create_task(gateway._sl_fence_stop(rec))
                await asyncio.sleep(0)
                if change:
                    b.append(_replace_link())
            await job
        gw_link._cmd_lock = None
        asyncio.run(go())
        return b

    def test_on_its_own_connection(self):
        self.fence(False)
        self.assertEqual(len(self.stops()), 1)

    def test_a_replaced_connection_gets_nothing(self):
        b, = self.fence(True)
        self.assertEqual((self.stops(), b.calls), ([], []))
        self.assertIn(0, gw_lane._jogs.rows)


class TestAMoveOffThatMayRun(_SL):
    """R704 MT-I160's class: a move-off whose write raised, or returned no
    new serial, may move the joint — every stop must find it."""

    def setUp(self):
        super().setUp()
        self.at(-.5, 0., -1.)
        self.warm()

    def raising(self, *which):
        real = self.cmd.jog

        def jog(*a):
            real(*a)
            if a[0] in which:
                raise linuxcnc.error("no channel")
        return mock.patch.object(self.cmd, "jog", jog, create=True)

    def test_a_held_ones_refused_start_stops_it(self):
        with self.raising(JI):
            self.assertFalse(self.jog(1, axis=0, vel=5.0)["ok"])
        self.assertEqual(([w[:3] for w in self.jog_writes()], gw_lane._jogs.rows), ([(JI, 1, 0), (JS, 1, 0)], {}))
        self.assertEqual(gw_lane._move_off.phase, "unclear", "a stop is no proof of it: an Abort ends it")

    def test_a_steps_own_stop_reaches_it(self):
        with self.raising(JI):
            self.assertFalse(self.send_as({"cmd": "jog_incr", "axis": 0, "vel": 5., "distance": 1.})["ok"])
        self.assertTrue(self.send_as({"cmd": "jog_stop", "axis": 0})["ok"])
        self.assertEqual([w[:3] for w in self.jog_writes()], [(JI, 1, 0), (JS, 1, 0)])

    def test_its_own_stop_that_does_not_go_out_loses_the_writer(self):
        """… and with it the HAL chain (test_regain.py): the booking stays."""
        self.cmd.broken.add("jog")
        self.assertFalse(self.jog(1, axis=0, vel=5.0)["ok"])
        self.assertEqual((gw_lane._move_off.phase, gw_lane._jogs.rows[0][:2]), ("unclear", (1, 0)))
        self.cmd.broken.clear()
        self.assertFalse(self.send_as({"cmd": "jog_stop", "axis": 0})["ok"])
        self.assertEqual((len(self.stops()), gw_lane._jogs.rows[0][:2]), (1, (1, 0)))

    def test_a_stop_that_failed_leaves_it_unclear(self):
        with self.raising(JI, JS):
            self.jog(1, axis=0, vel=5.0)
        self.assertEqual((gw_lane._move_off.phase, 0 in gw_lane._jogs.rows), ("unclear", True))
        self.assertEqual(self.jog(2, axis=0, vel=5.0), {"ok": False, "error": gateway._sl.UNCLEAR})


# ---- the receipt, over the WebSocket -------------------------------------------

class _Wire(_Ws):
    """The real reader, FIFO, worker and lock; `zz_slow` waits for `let`."""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(gateway, "_resume_holds", arming.ResumeHolds()))
        self.enterContext(mock.patch.object(gw_state, "_unacked_trip", None))
        self.enterContext(mock.patch.object(gateway, "_shutting_down", False))
        self.began, self.let = threading.Event(), threading.Event()
        self.events = []
        emit = gateway._trace.emit
        self.enterContext(mock.patch.object(gateway._trace, "emit", lambda tag, *a, **kw: (
            self.events.append((tag, kw)), emit(tag, *a, **kw))[1]))
        real = self.real_handle

        async def handle(msg, armed, conn_key=None):
            if msg.get("cmd") != "zz_slow":
                return await real(msg, armed, conn_key)

            async def wait():
                self.began.set()
                while not self.let.is_set():
                    await asyncio.sleep(0.005)
                return {"ok": True}
            if not msg.get("lock"):
                return await wait()
            async with gw_link._get_cmd_lock():
                return await wait()
        gateway.handle_command = handle

    def tags(self, tag):
        return [kw for t, kw in self.events if t == tag]

    @contextlib.contextmanager
    def http(self):
        """A server with its own loop — and its own write lock: one that had
        to wait in an earlier server's loop stays bound to that loop."""
        gw_link._cmd_lock = None
        with TestClient(gateway.app) as http:
            yield http

    @contextlib.contextmanager
    def page(self, http):
        with http.websocket_connect("/ws") as ws:
            self.frames = []
            self.arm(ws)
            yield ws

    def client(self, session="jog-lease"):
        return next(c for c in gw_state._clients.values() if c.session_id == session)

    def slow(self, ws, lock=False):
        self.began.clear()
        self.let.clear()
        ws.send_json({"cmd": "zz_slow", "lock": lock})
        self.assertTrue(self.began.wait(2))

    def until(self, ws, cond, seconds=3.0):
        """The beater's frames keep the receive loop going until `cond`."""
        self.pump(ws, seconds, until=lambda _f: cond())
        self.assertTrue(cond())

    def answer(self, ws, *rids):
        self.until(ws, lambda: all(self.reply(r) for r in rids))
        return [self.reply(r) for r in rids]


class TestADisarmActsAtItsReceipt(_Wire):
    def test_past_a_command_in_flight_and_what_waits_behind_it(self):
        with self.http() as http, self.page(http) as ws:
            c = self.client()
            self.slow(ws)
            ws.send_json({"cmd": "arm", "armed": True, "req_id": "again"})
            ws.send_json({"cmd": "set_feed_override", "scale": .8, "req_id": "old"})
            self.until(ws, lambda: c.cmd_queue.qsize() == 2)
            ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
            off, = self.answer(ws, "off")
            self.assertEqual((off["armed"], c.armed, c.cmd_queue.qsize()), (False, False, 2))
            self.let.set()
            again, old = self.answer(ws, "again", "old")
            self.assertEqual((again["ok"], again["error"]), (False, arming.DISARMED_MEANWHILE))
            self.assertEqual((old["ok"], old["error"]), (False, NOT_ARMED))
            self.assertEqual((c.armed, "feedrate" in self.cmd.names()), (False, False))

    def test_past_a_full_queue(self):
        with self.http() as http, self.page(http) as ws:
            c = self.client()
            self.slow(ws)
            for _ in range(gateway._WS_CMD_QUEUE_MAX + 2):
                ws.send_json({"cmd": "set_feed_override", "scale": .8})
            self.until(ws, lambda: c.cmd_queue.qsize() == gateway._WS_CMD_QUEUE_MAX)
            ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
            self.assertEqual(self.answer(ws, "off")[0]["armed"], False)
            self.let.set()
            self.until(ws, lambda: c.cmd_queue.empty() and c.cmd_inflight is None)
            self.assertNotIn("feedrate", self.cmd.names())

    def test_a_lost_heartbeat_takes_what_waits_too(self):
        """R696 TestReceipt: the status loop disarmed, the FIFO kept `arm`
        and a command from before."""
        with mock.patch.object(gateway, "_HB_STALL_SEC", 0.6), self.http() as http, \
                self.page(http) as ws:
            c = self.client()
            self.slow(ws)
            ws.send_json({"cmd": "arm", "armed": True, "req_id": "again"})
            ws.send_json({"cmd": "set_feed_override", "scale": .8, "req_id": "old"})
            self.until(ws, lambda: c.cmd_queue.qsize() == 2)
            end = time.monotonic() + 4
            while c.armed and time.monotonic() < end:      # no heartbeat
                self.fresh_reader()
                time.sleep(0.02)
            self.assertEqual((c.armed, c.ending, c.cmd_queue.qsize()), (False, None, 2))
            self.let.set()
            again, old = self.answer(ws, "again", "old")
            self.assertEqual((again["ok"], old["ok"], "feedrate" in self.cmd.names()), (False, False, False))
            self.assertTrue(self.tags("safety.hb_stall_disarmed"))
            self.assertEqual(len(gateway._resume_holds), 0)

    def test_a_changed_connection_disarms_and_stops_nothing_there(self):
        with self.http() as http, self.page(http) as ws:
            c = self.client()
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "req_id": "j"})
            self.assertTrue(self.answer(ws, "j")[0]["ok"])
            b = _replace_link()
            self.until(ws, lambda: not c.armed)
            self.assertEqual([f["why"] for f in self.tags("safety.link_disarmed")], ["link_changed"])
            self.pump(ws, 0.3)
            self.assertEqual((self.writes(), b.calls), ([(JC, 0, 0, 5.0)], []))
            self.assertEqual(len(gateway._resume_holds), 0)

    def test_one_stop_however_the_connection_goes_after_it(self):
        """R697 TestClose: the disarm's stop is the gateway's — an Abort, a
        close and a full worker do not lose it, none adds a second."""
        for then in ("close", "abort", "rearm and close"):
            with self.subTest(then=then):
                self.cmd.calls.clear()
                with self.http() as http:
                    with self.page(http) as ws:
                        ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "req_id": "j"})
                        self.assertTrue(self.answer(ws, "j")[0]["ok"])
                        self.slow(ws, lock=then != "abort")
                        ws.send_json({"cmd": "arm", "armed": False})
                        if then == "abort":
                            ws.send_json({"cmd": "abort", "req_id": "ab"})
                            self.answer(ws, "ab")
                        elif then == "rearm and close":
                            ws.send_json({"cmd": "arm", "armed": True})
                        self.until(ws, lambda: bool(self.tags("safety.explicit_disarmed")))
                    self.let.set()
                    end = time.monotonic() + 3
                    while gw_lane._jogs.rows and time.monotonic() < end:
                        time.sleep(0.02)
                    time.sleep(0.2)
                self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0)])
                self.events.clear()

    def test_the_old_stop_then_the_new_jog(self):
        """R700: disarm, arm and jog in one burst behind a held lock — the
        owed stop is written before the new jog, never after it."""
        with self.http() as http, self.page(http) as ws:
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "req_id": "j"})
            self.assertTrue(self.answer(ws, "j")[0]["ok"])
            lock = http.portal.call(self._hold_the_lock)
            ws.send_json({"cmd": "arm", "armed": False})
            ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 7.0, "req_id": "k"})
            self.assertEqual(self.answer(ws, "on")[0]["armed"], True, "it waits for nothing")
            self.assertEqual(self.writes(), [(JC, 0, 0, 5.0)])
            http.portal.call(lock)
            self.assertTrue(self.answer(ws, "k")[0]["ok"])
            self.assertEqual(self.writes(), [(JC, 0, 0, 5.0), (JS, 0, 0), (JC, 0, 0, 7.0)])

    async def _hold_the_lock(self):
        lock = gw_link._get_cmd_lock()
        await lock.acquire()

        async def release():
            lock.release()
        return release



class TestAJogWhoseWriteMayHaveGoneOut(_Wire):
    def test_the_connection_ends_in_the_write_and_the_write_raises(self):
        """Codex R704 MT-I160: nobody reads that exception any more. Booked in
        the write's own thread, the axis is the disarm's to stop."""
        self.enterContext(mock.patch.object(gateway, "step_span_refusal", lambda *_a: None))
        for msg in ({"cmd": "jog_cont", "lease": 7}, {"cmd": "jog_cont"}, {"cmd": "jog_incr", "distance": 1.0}):
            for raises in (True, False):
                with self.subTest(msg=msg, raises=raises):
                    self.events.clear()
                    self.cmd.calls.clear()
                    gw_lane._jogs.rows.clear()
                    began, real = threading.Event(), self.cmd.jog

                    def jog(*a, raises=raises, began=began, real=real):
                        real(*a)
                        if a[0] != JS:
                            began.set()
                            for _ in range(400):
                                if self.tags("ws.command_cancelled_on_disconnect"):
                                    break
                                time.sleep(0.01)
                            if raises:
                                raise linuxcnc.error("no channel")
                    with mock.patch.object(self.cmd, "jog", jog, create=True), self.http() as http:
                        with self.page(http) as ws:
                            ws.send_json({"axis": 0, "vel": 5.0, **msg})
                            self.assertTrue(began.wait(2))
                        for _ in range(300):
                            if (JS, 0, 0) in self.writes() and not gw_lane._jogs.rows:
                                break        # written AND booked, a moment later
                            time.sleep(0.01)
                    self.assertEqual([w[0] for w in self.writes()], [JI if "distance" in msg else JC, JS])
                    self.assertEqual((len(self.tags("jog.write_failed")), gw_lane._jogs.rows), (int(raises), {}))


class TestBesideTheQueue(_Wire):
    """A machine setting runs beside the FIFO: the reader awaits it, or its
    own task does (`features`). The store's commit check asks the frame's own
    right."""

    def setUp(self):
        super().setUp()
        self.entered, self.go, self.saved = threading.Event(), threading.Event(), []

        def save(section, _data, admit, **_kw):
            self.entered.set()
            self.assertTrue(self.go.wait(5))
            admit()
            self.saved.append(section)
            return 3
        self.enterContext(mock.patch.object(gw_settings, "save_settings_section", save))
        # … and another device's name, the same commit check
        self.enterContext(mock.patch.object(gw_settings._settings_store, "rename_device",
                                            lambda device, _name, admit: save(device, None, admit)))

    def test_an_arm_queued_before_it_opens_nothing(self):
        for msg in ({"cmd": "save_settings", "section": "machine", "data": {}},
                    {"cmd": "device_rename", "device": "another", "name": "Panel"}):
            with self.subTest(cmd=msg["cmd"]):
                self.entered.clear()
                self.go.clear()
                with self.http() as http, self.page(http) as ws:
                    c = self.client()
                    ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
                    self.answer(ws, "off")
                    self.slow(ws)
                    ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
                    ws.send_json({**msg, "req_id": "save"})
                    self.assertTrue(self.entered.wait(2))
                    self.let.set()
                    end = time.monotonic() + 2
                    while not c.armed and time.monotonic() < end:
                        time.sleep(0.01)
                    self.assertTrue(c.armed, "the arm ran while the save waited")
                    self.go.set()
                    save, = self.answer(ws, "save")
                    self.assertEqual((save["ok"], save["error"], self.saved), (False, NOT_ARMED, []))

    def test_disarmed_and_armed_again_meanwhile_is_not_the_same(self):
        for disarm in (True, False):
            with self.subTest(disarm=disarm):
                self.entered.clear()
                self.go.clear()
                self.saved.clear()
                with self.http() as http, self.page(http) as ws:
                    ws.send_json({"cmd": "save_settings", "section": "features", "data": {}, "req_id": "save"})
                    self.assertTrue(self.entered.wait(2))
                    if disarm:
                        ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
                        ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
                        self.assertTrue(self.answer(ws, "off", "on")[1]["armed"])
                    self.go.set()
                    save, = self.answer(ws, "save")
                    self.assertEqual((save["ok"], self.saved), (not disarm, [] if disarm else ["features"]), save)

    def test_a_free_section_needs_neither(self):
        with self.http() as http, self.page(http) as ws:
            c = self.client()
            ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
            self.answer(ws, "off")
            c.device_id = "d" * 8
            self.go.set()
            ws.send_json({"cmd": "save_settings", "section": "display", "data": {}, "req_id": "save"})
            self.assertTrue(self.answer(ws, "save")[0]["ok"])
            self.assertEqual(self.saved, ["display"])


class TestAnAbortAgainstAnArm(_Wire):
    """Plan v5 §3: `arm: true` waits for nothing. What an Abort meets is
    queued, taken and not begun, or done."""

    def rearm(self, http, at, from_other):
        """`arm: true` of a disarmed page meets an Abort `at` a stage."""
        with self.page(http) as ws, contextlib.ExitStack() as stack:
            c = self.client()
            other = ws
            if from_other:
                other = stack.enter_context(http.websocket_connect("/ws"))
                other.send_json({"cmd": "hello", "session": "other", "resume_armed": False})
            ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
            self.answer(ws, "off")
            if at == "queued":
                self.slow(ws)
                ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
                self.until(ws, lambda: c.cmd_queue.qsize() == 1)
                other.send_json({"cmd": "abort"})
                self.until(ws, lambda: "abort" in self.cmd.names())
                self.let.set()
            elif at == "taken":
                # the abort's arrival in the step between the worker's take
                # and the task's first step
                execute = gateway._execute_client_command

                async def before(cid, cl, sock, msg):
                    if msg.get("req_id") == "on" and not self.began.is_set():
                        self.began.set()
                        cid = next(i for i, x in gw_state._clients.items() if (x is c) != from_other)
                        gateway._stop_arrival("abort", cid, gw_state._clients[cid], {"cmd": "abort"})
                        await asyncio.sleep(0)     # where the cancel lands: not begun
                    return await execute(cid, cl, sock, msg)
                with mock.patch.object(gateway, "_execute_client_command", before):
                    ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
                    self.answer(ws, "on")
            else:
                ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
                self.answer(ws, "on")
                other.send_json({"cmd": "abort"})
                self.until(ws, lambda: "abort" in self.cmd.names())
            return self.answer(ws, "on")[0], c.armed

    def test_each_stage_from_either_screen(self):
        for from_other in (False, True):
            who = " from another client" if from_other else ""
            for at, error, armed in (("queued", f"Superseded by abort{who}", False),
                                     ("taken", "Preempted by abort", False), ("done", None, True)):
                with self.subTest(at=at, from_other=from_other), self.http() as http:
                    self.cmd.calls.clear()
                    self.began.clear()
                    r, now = self.rearm(http, at, from_other)
                    self.assertEqual((r.get("error"), r.get("ok"), now), (error, armed, armed), r)


class TestALoadWaitsForItsDisk(_TwoPrograms, _Wire):
    """Codex R703 MT-I158 over the WebSocket: the load record's disk does not
    answer (its lock is held)."""

    @contextlib.contextmanager
    def waiting(self, ws):
        with self.rt._record_lock:
            ws.send_json({"cmd": "load_file", "path": self.b, "req_id": "load"})
            self.until(ws, lambda: gw_start._record_withdrawal is not None and gw_start._record_withdrawal.running())
            self.assertTrue(self.rt.program_changing)
            yield
        gw_start._record_withdrawal.result(5)

    def test_the_clients_own_abort_ends_it(self):
        with self.http() as http, self.page(http) as ws:
            with self.waiting(ws):
                t = time.monotonic()
                ws.send_json({"cmd": "abort", "req_id": "stop"})
                stop, load = self.answer(ws, "stop", "load")
                self.assertLess(time.monotonic() - t, gw_start.LOAD_RECORD_WAIT_S / 2)
                self.assertTrue(stop["ok"], stop)
                self.assertEqual((load["ok"], load["error"]), (False, "Preempted by abort"))
                self.assertEqual((self.cmd.names(), self.rt.program_changing), (["abort"], False))
            self.still_a()

    def test_a_jog_let_go_behind_it_stops_with_its_lease(self):
        """The release waits in the client's order, its renewals have ended:
        the lease's timer stops the axis."""
        with mock.patch.object(gw_start, "LOAD_RECORD_WAIT_S", 30), self.http() as http, self.page(http) as ws:
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 7, "req_id": "go"})
            self.pump(ws, 3.0, until=lambda _f: self.reply("go"), renew=[7])
            self.assertTrue(self.reply("go")["ok"], self.reply("go"))
            with self.waiting(ws):
                t = time.monotonic()
                ws.send_json({"cmd": "jog_lease_end", "lease": 7, "req_id": "end"})
                self.until(ws, lambda: (JS, 0, 0) in self.writes())
                self.assertLess(time.monotonic() - t, gw_state._jog_leases.ttl + 0.5)
                self.assertIsNone(self.reply("load"))
                ws.send_json({"cmd": "abort", "req_id": "stop"})
                self.answer(ws, "load", "stop")

    def test_its_other_stops_keep_their_order_behind_it(self):
        """As behind every command of its own — at most the record's wait."""
        with mock.patch.object(gw_start, "LOAD_RECORD_WAIT_S", 0.5), self.http() as http, self.page(http) as ws:
            with self.waiting(ws):
                t = time.monotonic()
                ws.send_json({"cmd": "spindle_stop", "req_id": "stop"})
                load, stop = self.answer(ws, "load", "stop")
                self.assertLess(time.monotonic() - t, 1.5)
                self.assertEqual((load["ok"], load["error"]), (False, "Load record not writable — nothing loaded"))
                self.assertTrue(stop["ok"], stop)
                self.assertEqual(self.cmd.names(), ["spindle"])


class TestAResume(_Wire):
    """Plan v5 §4: one entry per session, locked until its own stop ended,
    on its Link, for the first `hello` of a connection."""

    def hello(self, ws, resume=True):
        ws.send_json({"cmd": "hello", "session": "jog-lease", "resume_armed": resume})
        return self.pump(ws, 2, until=lambda f: "conn_key" in f)[-1]

    def left(self, why="stop_pending"):
        end = time.monotonic() + 3
        while gateway._resume_holds.peek("jog-lease", time.monotonic(), gw_link._link_is_current) == why \
                and time.monotonic() < end:
            time.sleep(0.01)
        return gateway._resume_holds.peek("jog-lease", time.monotonic(), gw_link._link_is_current)

    def test_a_reload_takes_it_up_on_the_same_connection_only(self):
        for explicit in (False, True):
            for change in (False, True):
                with self.subTest(explicit=explicit, change=change), self.http() as http:
                    with self.page(http) as ws:
                        if explicit:
                            ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
                            self.answer(ws, "off")
                    self.wait_gone()
                    self.assertEqual(self.left(), "granted")
                    if change:
                        _replace_link()
                    with http.websocket_connect("/ws") as ws:
                        self.assertEqual(self.hello(ws)["armed"], not change)
                        if not change:
                            c = self.client()
                            self.assertIs(c.armed_link, gw_link._link)
                            self.assertEqual(c.revocation, 1, "what came before it stays shut")
                    self.wait_gone()
                    gateway._resume_holds.drop("jog-lease")

    @contextlib.contextmanager
    def published_between(self, where, name, question):
        """Another connection published in a THREAD right after `question`
        was answered well — a connect runs in one."""
        real, new = getattr(where, name), []

        def asked(*a, **kw):
            answer = real(*a, **kw)
            if answer == question and not new:
                t = threading.Thread(target=lambda: new.append(_replace_link()))
                t.start()
                t.join(2)
                assert new
            return answer
        with mock.patch.object(where, name, asked):
            yield new

    def test_a_connection_published_after_the_question_arms_nothing(self):
        """Codex R701 MT-I147: the resume entry and the `arm: true` belong to
        the connection they were asked on."""
        with self.http() as http:
            with self.page(http):
                pass
            self.wait_gone()
            self.assertEqual(self.left(), "granted")
            with http.websocket_connect("/ws") as ws:
                self.frames = []
                with self.published_between(gateway._resume_holds, "peek", "granted") as new:
                    self.assertFalse(self.hello(ws)["armed"])
                c = self.client()
                self.assertEqual((c.armed, c.armed_link, len(gateway._resume_holds)), (False, None, 0))
                self.assertTrue(self.tags("session.resume_denied_link_changed"))
                self.assertFalse(self.tags("session.resume_granted"))
                ws.send_json({"cmd": "set_feed_override", "scale": .8, "req_id": "try"})
                self.assertFalse(self.answer(ws, "try")[0]["ok"])
                with self.published_between(gateway, "_arm_refusal", None) as newer:
                    ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
                    self.assertEqual(self.answer(ws, "on")[0].get("error"), arming.DISARMED_MEANWHILE)
                self.assertEqual((c.armed, c.armed_link), (False, None))
                self.assertFalse([t for t in self.tags("safety.explicit_armed") if t.get("client_id") == gateway._client_id_of(c)])
                ws.send_json({"cmd": "arm", "armed": True, "req_id": "again"})
                self.assertTrue(self.answer(ws, "again")[0]["armed"])
                self.assertIs(c.armed_link, gw_link.link())
                self.assertEqual([x.calls for x in (*new, *newer)], [[], []])

    def wait_gone(self):
        end = time.monotonic() + 3
        while gw_state._clients and time.monotonic() < end:
            time.sleep(0.01)

    def test_a_connection_whose_end_is_decided_is_armed_by_nothing(self):
        """Fable's second look, F1: its close still under way, its first hello
        arrives. The entry stays for the session's next connection."""
        with self.http() as http:
            with self.page(http):
                pass
            self.wait_gone()
            self.assertEqual(self.left(), "granted")
            with http.websocket_connect("/ws") as ws:
                self.until(ws, lambda: len(gw_state._clients) == 1)
                c = next(iter(gw_state._clients.values()))
                http.portal.call(lambda: gateway._connection_ends(c, "heartbeat timeout"))
                self.assertFalse(self.hello(ws)["armed"])
                self.assertEqual((c.armed, c.armed_link), (False, None))
                self.assertEqual(gw_state._writer_refusal(c.conn_key), "Not armed — press Arm")
                self.assertTrue(self.tags("session.resume_denied_connection_ending"))
            self.wait_gone()
            self.assertEqual(self.left(), "granted")
            with http.websocket_connect("/ws") as ws:
                self.assertTrue(self.hello(ws)["armed"])

    def test_while_its_stop_is_owed_nothing_is_taken_up(self):
        """R699 TestResume: an older entry of the session never stands in."""
        for prior in (False, True):
            with self.subTest(prior=prior), self.http() as http:
                with self.page(http) as ws:
                    if prior:
                        ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
                        ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
                        self.assertTrue(self.answer(ws, "off", "on")[1]["armed"])
                    release = http.portal.call(self._hold_the_lock)
                with http.websocket_connect("/ws") as ws:
                    self.assertEqual(self.left("no_match"), "stop_pending")
                    self.assertFalse(self.hello(ws)["armed"])
                    http.portal.call(release)
                    self.assertEqual(self.left(), "granted")
                    self.assertFalse(self.hello(ws)["armed"], "only the first hello takes it up")
                self.wait_gone()
                gateway._resume_holds.drop("jog-lease")

    _hold_the_lock = TestADisarmActsAtItsReceipt._hold_the_lock

    def test_a_second_hello_lets_nothing_old_through(self):
        """R697 TestResume: a command received disarmed, then a resume that
        overtakes the FIFO."""
        with self.http() as http, self.page(http) as ws:
            ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
            self.answer(ws, "off")
            self.slow(ws)
            ws.send_json({"cmd": "set_feed_override", "scale": .8, "req_id": "old"})
            self.until(ws, lambda: self.client().cmd_queue.qsize() == 1)
            self.assertFalse(self.hello(ws)["armed"])
            self.let.set()
            old, = self.answer(ws, "old")
            self.assertEqual((old["ok"], "feedrate" in self.cmd.names()), (False, False))
            self.assertTrue(self.tags("session.resume_denied_not_first"), [t for t, _k in self.events][-20:])

    def test_a_late_first_stop_after_a_new_arm(self):
        """The first disarm's stop ends after the page armed again: nothing
        comes back for the next reload to take up."""
        with self.http() as http, self.page(http) as ws:
            release = http.portal.call(self._hold_the_lock)
            ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
            ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
            self.assertTrue(self.answer(ws, "on")[0]["armed"])
            http.portal.call(release)
            self.answer(ws, "off")
            self.assertEqual(len(gateway._resume_holds), 0)
