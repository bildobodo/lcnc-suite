"""One write belongs to ONE connection (package 2b, plan vor-maschine R352/R353
VM352-02 — Codex R352's probe `vor-maschine.r352.codex-connection.py` as the
acceptance): the admission read, the write, the serial the start claim books
and every wait slice go to the connection the write was prepared on. A
connection replaced before the write thread runs refuses the write — nothing
reaches either channel; one replaced during the wait never confirms the old
write with the new channel's answer.

Before the Link (package 2b) the gateway's _cmd_blocking read the module's
STAT / CMD at each step: the probe saw the admission poll the NEW status, the
write go to the OLD channel and the claim book the NEW channel's serial —
these tests are expected failures until then."""
import asyncio
import contextlib
import os
import subprocess
import sys
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import pytest

import fake_linuxcnc

fake_linuxcnc.install()

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_machine  # noqa: E402
import gw_instance  # noqa: E402
import gw_toolsetter  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_files  # noqa: E402
import gw_sources  # noqa: E402
import gw_params  # noqa: E402
import gw_g30  # noqa: E402
import gw_preview  # noqa: E402
import gateway_source  # noqa: E402
import linuxcnc  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import (FakeConnection, connect_fake, current, disconnect, raw_status, restore_after,  # noqa: E402
                          swap_connection)

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest


class _Chan:
    """A command channel that books what reached it."""

    def __init__(self, name: str, serial: int, events: list, waits_running: int = 0):
        self.name, self.serial, self.events = name, serial, events
        self.waits_running = waits_running   # slices answered "still running" (-1) first
        self.on_wait = None

    def mdi(self, text, /):
        self.serial += 1
        self.events.append(("write", self.name, text, self.serial))

    def wait_complete(self, timeout=5.0, /):
        self.events.append(("wait", self.name, self.serial))
        if self.on_wait is not None:
            hook, self.on_wait = self.on_wait, None
            hook()
        if self.waits_running > 0:
            self.waits_running -= 1
            return -1
        return linuxcnc.RCS_DONE


class _Stat:
    def __init__(self, name: str, events: list):
        self.name, self.events = name, events
        self.interp_state = linuxcnc.INTERP_IDLE

    def poll(self):
        self.events.append(("admit_poll", self.name))


def _claim():
    return types.SimpleNamespace(serial=None, state="pending", sent_t=None)


class LinkOwnership(unittest.TestCase):

    def setUp(self):
        self.events: list = []
        self.old = FakeConnection(stat=_Stat("old", self.events), cmd=_Chan("old", 40, self.events))
        self.new = FakeConnection(stat=_Stat("new", self.events), cmd=_Chan("new", 80, self.events))
        connect_fake(self, stat=self.old.stat, cmd=self.old.cmd)

    def _admit(self):
        gw_link.link().stat.poll()   # the admission reads the controller in the write's thread
        return None

    def _write(self, claim, wait=1.0):
        async def go():
            async with gw_link._get_cmd_lock():
                return await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G4 P0"), wait=wait,
                                                   claim=claim, admit=self._admit)
        return asyncio.run(go())

    def test_a_connection_replaced_before_the_thread_refuses_the_write(self):
        real = gw_link._in_command_thread

        async def replaced_at_dispatch(fn):
            swap_connection(self.new)
            return await real(fn)

        claim = _claim()
        with mock.patch.object(gw_link, "_in_command_thread", replaced_at_dispatch):
            with self.assertRaises(PermissionError):
                self._write(claim)
        self.assertEqual([e for e in self.events if e[0] in ("write", "wait")], [],
                         "nothing may reach either channel")
        self.assertEqual((self.old.cmd.serial, self.new.cmd.serial), (40, 80))
        self.assertEqual(claim.state, "unsent")

    def test_a_connection_replaced_during_the_wait_never_answers_for_the_old_write(self):
        self.old.cmd.waits_running = 2
        self.old.cmd.on_wait = lambda: swap_connection(self.new)
        claim = _claim()
        rc = self._write(claim)
        self.assertEqual(rc, linuxcnc.RCS_DONE)
        self.assertEqual([e[1] for e in self.events if e[0] in ("write", "wait")],
                         ["old", "old", "old", "old"], self.events)
        self.assertEqual(claim.serial, 41)   # the serial of the write that went out

    def test_without_a_replacement_everything_is_the_one_connection(self):
        claim = _claim()
        rc = self._write(claim)
        self.assertEqual(rc, linuxcnc.RCS_DONE)
        self.assertEqual(self.events, [("admit_poll", "old"), ("write", "old", "G4 P0", 41),
                                       ("wait", "old", 41)])
        self.assertEqual((claim.serial, claim.state), (41, "sent"))


class EntryPathsWithoutConnection(unittest.TestCase):
    """What each entry path does without a connection — pinned before the
    Link changes how "no connection" is represented (package 2b step 2)."""

    def test_a_dispatched_command_and_a_stop_answer_not_connected(self):
        disconnect(self)
        for msg in ({"cmd": "mdi", "command": "G0 X1"}, {"cmd": "abort"}, {"cmd": "jog_stop", "axis": 0}):
            r = asyncio.run(gateway.handle_command(msg, True))
            self.assertEqual(r, {"ok": False, "error": "LinuxCNC not connected"}, msg)

    def test_the_disconnect_jog_stop_does_nothing_without_a_connection(self):
        disconnect(self)
        saved = dict(gw_lane._jogs.rows)
        gw_lane._jogs.rows[0] = (0, 0)
        self.addCleanup(lambda: (gw_lane._jogs.rows.clear(), gw_lane._jogs.rows.update(saved)))
        asyncio.run(gateway._jog_stop_for_client(gw_link.current_link()))   # no exception, nothing sent
        self.assertEqual(gw_lane._jogs.rows, {0: (0, 0)})

    def test_a_write_whose_connection_is_gone_before_the_thread_is_refused(self):
        events: list = []
        old = FakeConnection(stat=_Stat("old", events), cmd=_Chan("old", 40, events))
        connect_fake(self, stat=old.stat, cmd=old.cmd)
        real = gw_link._in_command_thread

        async def gone_at_dispatch(fn):
            swap_connection(None)
            return await real(fn)

        async def go():
            async with gw_link._get_cmd_lock():
                return await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G4 P0"), wait=1.0, claim=_claim())
        with mock.patch.object(gw_link, "_in_command_thread", gone_at_dispatch):
            with self.assertRaises(PermissionError):
                asyncio.run(go())
        self.assertEqual([e for e in events if e[0] == "write"], [], "the stale channel took the write")


class TheLinkContracts(unittest.TestCase):
    """The Link's own contracts (package 2b, VM352-02)."""

    def test_op_names_only_a_known_command_and_takes_no_keyword(self):
        self.assertEqual(gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_RUN, 3),
                         gw_link.CmdOp("auto", (linuxcnc.AUTO_RUN, 3)))
        with self.assertRaises(ValueError):
            gw_link.op(len, [1])                       # not a LinuxCNC command
        with self.assertRaises(TypeError):
            gw_link.op(linuxcnc.command.mdi, command="G0")   # the binding takes no keyword

    def test_the_start_kind_reads_the_ops_name(self):
        for code, kind in ((linuxcnc.AUTO_RUN, "auto"), (linuxcnc.AUTO_STEP, "auto"),
                           (linuxcnc.AUTO_RESUME, "auto"), (linuxcnc.AUTO_PAUSE, None)):
            c = gw_link.op(linuxcnc.command.auto, code) if code != linuxcnc.AUTO_RUN \
                else gw_link.op(linuxcnc.command.auto, code, 0)
            self.assertEqual(gw_start._start_kind(c.name, c.args), kind, code)
        m = gw_link.op(linuxcnc.command.mdi, "G0 X1")
        self.assertEqual(gw_start._start_kind(m.name, m.args), "mdi")

    def test_the_link_lock_is_never_held_across_a_write_or_a_wait(self):
        events: list = []
        held = []

        class _Watching(_Chan):
            def mdi(self, text, /):
                held.append(("write", gw_link._link_lock.locked()))
                super().mdi(text)

            def wait_complete(self, timeout=5.0, /):
                held.append(("wait", gw_link._link_lock.locked()))
                return super().wait_complete(timeout)
        conn = FakeConnection(stat=_Stat("one", events), cmd=_Watching("one", 1, events))
        connect_fake(self, stat=conn.stat, cmd=conn.cmd)

        async def go():
            async with gw_link._get_cmd_lock():
                return await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G4 P0"),
                                                   wait=1.0, claim=_claim())
        self.assertEqual(asyncio.run(go()), linuxcnc.RCS_DONE)
        self.assertEqual(held, [("write", False), ("wait", False)])

    def test_a_failed_connect_publishes_nothing_and_revokes_the_old_link(self):
        connect_fake(self)
        from link_fixture import is_connected, restore_after
        restore_after(self)
        self.assertTrue(is_connected())

        class _Dead:
            def poll(self):
                raise linuxcnc.error("no status channel")
        with mock.patch.object(gw_instance, "_nml_connectable", lambda: True), \
                mock.patch.object(gateway.linuxcnc, "stat", _Dead):
            self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertFalse(is_connected())

    def test_a_ws_command_whose_connection_went_away_answers_not_connected(self):
        connect_fake(self)
        replies = []

        def reply(_client, m):   # the handler's reply into its outbox (central Abort, R506)
            replies.append(m)
            return True

        async def revoked_during(msg, armed, conn_key=None):
            gw_link._revoke_link("test: the connection went away")
            gw_link.link()   # the handler needs it now

        client = types.SimpleNamespace(armed=True, conn_key="k", cmd_preempted_by=None, stop_came=0, passed_by=0)
        with mock.patch.object(gateway, "handle_command", revoked_during), \
                mock.patch.object(gateway, "_client_reply", reply):
            asyncio.run(gateway._execute_client_command(7, client, None, {"cmd": "mdi", "req_id": 3}))
        self.assertEqual(replies[-1]["ok"], False)
        self.assertEqual(replies[-1]["error"], "LinuxCNC not connected")

    def test_an_http_route_without_a_connection_answers_503(self):
        from fastapi.testclient import TestClient

        def needs_it():
            raise gw_link.NotConnected()
        with mock.patch.object(gw_files, "get_nc_files_dir", needs_it):
            r = TestClient(gateway.app).get("/files")
        self.assertEqual((r.status_code, r.json()), (503, {"ok": False, "error": "LinuxCNC not connected"}))


class _CountedStat:
    """A status channel that counts its polls and can refuse them."""

    def __init__(self, **fields):
        self.polls, self.fails = 0, False
        self.__dict__.update(fields)

    def poll(self):
        self.polls += 1
        if self.fails:
            raise linuxcnc.error("no status")


class TheWritersOwnStatus(unittest.TestCase):
    """Codex R695 MT-I145: the thread that writes reads a status channel no
    other thread polls; what it reads is what a poll of THIS write gave."""

    def setUp(self):
        self.stat = _CountedStat(interp_state=linuxcnc.INTERP_IDLE, task_mode=linuxcnc.MODE_MANUAL)
        self.conn = connect_fake(self, stat=self.stat)

    def write(self, fn):
        """`fn(stat)` as a write's thread runs it."""
        return asyncio.run(gw_link._in_write_status(gw_link.link(), lambda: fn(gw_link.link().stat)))

    def test_a_connect_publishes_four_proven_channels(self):
        restore_after(self)
        made = []

        class Stat(_CountedStat):
            def __init__(self):
                super().__init__()
                self.fails = len(made) in refusing
                made.append(self)
        for refusing in ((), (1,), (2,), (3,)):
            made.clear()
            with self.subTest(refusing=refusing), mock.patch.object(gateway.linuxcnc, "stat", Stat), \
                    mock.patch.object(gw_instance, "_nml_connectable", lambda: True):
                self.assertEqual(gw_instance.try_connect_lcnc(), not refusing)
                self.assertEqual([s.polls for s in made], [1] * (refusing[0] + 1 if refusing else 4)
                                 + [0] * (3 - refusing[0] if refusing else 0))
                if refusing:
                    self.assertIsNone(gw_link._link, "half a connection is none")
                else:
                    lk = gw_link._link
                    self.assertEqual([lk.status, lk.write_status, lk.watch_status, lk.file_status], made)

    def test_the_first_read_polls_once_and_what_changes_later_waits_for_a_poll(self):
        def fn(st):
            first = st.interp_state, st.task_mode
            self.stat.interp_state = linuxcnc.INTERP_READING
            held = st.interp_state
            st.poll()
            return first, held, st.interp_state
        self.assertEqual(self.write(fn), ((linuxcnc.INTERP_IDLE, linuxcnc.MODE_MANUAL), linuxcnc.INTERP_IDLE,
                                          linuxcnc.INTERP_READING))
        self.assertEqual(self.stat.polls, 2)

    def test_after_a_failed_poll_nothing_is_known_never_an_earlier_writes_value(self):
        self.assertEqual(self.write(lambda st: st.interp_state), linuxcnc.INTERP_IDLE)
        self.stat.fails = True

        def fn(st):
            with self.assertRaises(linuxcnc.error):
                st.poll()
            return getattr(st, "interp_state", None), gw_link.safe_get("interp_state", "unread")
        for name, read in {"asked": fn,
                           "by itself": lambda st: (getattr(st, "interp_state", None),
                                                    gw_link.safe_get("interp_state", "unread"))}.items():
            polls = self.stat.polls
            with self.subTest(name):
                self.assertEqual(self.write(read), (None, "unread"))
                self.assertEqual(self.stat.polls, polls + 1, "unread stays unread: not asked for every field")

        def again(st):
            with self.assertRaises(linuxcnc.error):
                st.poll()
            self.stat.fails = False
            st.poll()
            return st.interp_state
        self.assertEqual(self.write(again), linuxcnc.INTERP_IDLE)

    def test_the_ini_is_asked_once_per_write_question_and_link(self):
        """_WriteIni (3b-2 B, Codex R750 MT-I209): one write asks the file
        once per question, also one it could not answer; a new write, and a
        new Link inside one (another LinuxCNC's file under the same name),
        asks anew. Outside a write's thread every call opens."""
        asked = []

        class Ini:
            def __init__(self, path):
                asked.append("open")

            def find(self, section, key):
                asked.append(key)
                if key == "BAD":
                    raise linuxcnc.error("not readable")
                return key.lower()

        def twice(_st):
            for _ in range(2):
                ini = gw_facts._ini_open("/x/machine.ini")
                self.assertEqual(ini.find("S", "GOOD"), "good")
                with self.assertRaises(linuxcnc.error):
                    ini.find("S", "BAD")

        def across_links(st):
            twice(st)
            link_fixture.swap_connection(link_fixture.FakeConnection())
            twice(st)
        once = ["open", "GOOD", "BAD"]
        with mock.patch.object(linuxcnc, "ini", Ini):
            for job, want in ((twice, once), (twice, once), (across_links, once * 2)):
                asked.clear()
                self.write(job)
                self.assertEqual(asked, want)
            asked.clear()
            gw_facts._ini_open("/x/machine.ini")
            gw_facts._ini_open("/x/machine.ini")
            self.assertEqual(asked, ["open", "open"])

    def test_the_ini_facts_do_not_hang_on_a_writes_poll(self):
        """The INI's name is a constant of the instance, read from the Link's
        SHARED status (3b-2 B, Codex R749 MT-I208/209: read through the
        write's own channel it took the decision's image before the INI
        wait): a write whose own poll failed reads the same facts, and a name
        that was read is read once."""
        self.stat.ini_filename = "/x/machine.ini"
        opened = []

        class Ini:
            def __init__(self, path):
                opened.append(path)

            def find(self, section, key):
                return {"ON_ABORT_COMMAND": None, "LINEAR_UNITS": "mm"}.get(key)

            def findall(self, _section, _key):
                return ["M6 modalgroup=6"]

        def facts(st):
            if self.stat.fails:
                with self.assertRaises(linuxcnc.error):
                    st.poll()
            cfg = gw_state._coord_config(gw_link.link())
            return cfg["hook"], cfg["remapped"], cfg["unit_mm"]
        with mock.patch.object(gw_state, "_coord_cfg", None), mock.patch.object(linuxcnc, "ini", Ini):
            self.stat.fails = True
            self.assertEqual(self.write(facts), (False, frozenset({"M6"}), 1.0))
            self.stat.fails = False
            self.assertEqual([self.write(facts) for _ in range(2)], [(False, frozenset({"M6"}), 1.0)] * 2)
        self.assertEqual(opened, ["/x/machine.ini"], "a name that was read is read once")

    def test_an_ini_that_cannot_be_read_is_asked_once_for_its_link(self):
        """The name was read, the file was not: that is the Link's answer —
        the conservative facts stand, not one attempt per write."""
        self.stat.ini_filename = "/x/machine.ini"
        opened = []

        def unreadable(path):
            opened.append(path)
            raise OSError("not readable")

        def facts(_st):
            cfg = gw_state._coord_config(gw_link.link())
            return cfg["hook"], cfg["remapped"], cfg["unit_mm"]
        with mock.patch.object(gw_state, "_coord_cfg", None), mock.patch.object(linuxcnc, "ini", unreadable):
            self.assertEqual([self.write(facts) for _ in range(2)], [(True, None, None)] * 2)
        self.assertEqual(opened, ["/x/machine.ini"])

    def test_the_thread_is_everyones_again_after_every_end(self):
        """The next one in the thread — the next write, the poller in the
        common ones: a mark left behind would give it this writer's status."""
        conn = gw_link.link()

        def seen():
            return conn.stat is conn.status, conn.write_status_lock.locked() or conn.file_status_lock.locked()

        def refused():
            raise gw_state._WriteRefused("no")

        async def go(files):
            loop = asyncio.get_running_loop()
            with ThreadPoolExecutor(1) as one:
                loop.set_default_executor(one)

                def after():
                    return loop.run_in_executor(one if files else gw_link._command_pool, seen)
                for end in (lambda: conn.stat.interp_state, refused, lambda: 1 / 0):
                    with contextlib.suppress(gw_state._WriteRefused, ZeroDivisionError):
                        await gw_link._in_write_status(conn, end, files=files)
                    self.assertEqual(await after(), (True, False))
                held = threading.Event()
                job = asyncio.ensure_future(gw_link._in_write_status(conn, held.wait, 5.0, on_cancel=held.set, files=files))
                while not (conn.file_status_lock if files else conn.write_status_lock).locked():
                    await asyncio.sleep(0.001)
                job.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await job
                self.assertTrue(held.is_set(), "a cancel waits for the thread's end")
                self.assertEqual(await after(), (True, False))
        for files in (False, True):
            with self.subTest(files=files):
                asyncio.run(go(files))

    def test_the_loop_reads_the_shared_one_also_in_a_callback_the_writer_sends(self):
        conn, seen = gw_link.link(), []

        async def go():
            loop = asyncio.get_running_loop()

            def fn():
                seen.append(conn.stat is conn.status)
                loop.call_soon_threadsafe(lambda: seen.append(conn.stat is conn.status))
            await gw_link._in_write_status(conn, fn)
            await asyncio.sleep(0)
        asyncio.run(go())
        self.assertEqual(seen, [False, True])

    def test_a_stop_beside_a_file_write_reads_a_channel_of_its_own(self):
        conn, seen = gw_link.link(), {}
        there, on = threading.Event(), threading.Event()

        def files():
            seen["file"] = conn.stat
            there.set()
            self.assertTrue(on.wait(5))
            seen["still"] = conn.stat

        async def go():
            async with gw_link._get_cmd_lock():
                job = asyncio.ensure_future(gw_link._in_write_status(conn, files, files=True))
                with gw_link._get_cmd_lock().by(job):
                    while not there.is_set():
                        await asyncio.sleep(0.001)
                    async with gw_link._get_cmd_lock().stop() as guest:
                        seen["guest"] = guest
                        await gw_link._in_write_status(conn, lambda: seen.update(stop=conn.stat))
                    on.set()
                    await job
        with mock.patch.object(gateway._trace, "emit") as said, mock.patch.object(gw_link, "_cmd_lock", None):
            asyncio.run(go())
        self.assertTrue(seen["guest"])
        self.assertIs(seen["still"], seen["file"])
        self.assertEqual(len({id(seen["file"]), id(seen["stop"]), id(conn.status)}), 3)
        self.assertNotIn("lcnc.write_status_in_use", [c.args[0] for c in said.call_args_list])

    def test_another_links_status_stays_the_shared_one(self):
        other = link_fixture.link_over(_CountedStat(), self.conn.cmd, self.conn.err, 1)
        self.assertTrue(self.write(lambda _st: other.stat is other.status))

    def test_a_second_writer_reads_nothing_and_a_stop_still_goes_out(self):
        """A defect by itself (one `_cmd_lock`): said, never shared, never
        waited for."""
        conn = gw_link.link()

        async def both():
            stop = gw_state._stop_write.set(True)
            try:
                await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.abort), wait=None)
            finally:
                gw_state._stop_write.reset(stop)
            with self.assertRaises(gw_state._WriteRefused) as e:
                await gw_lane._cmd_blocking(conn, gw_link.op(linuxcnc.command.mdi, "G4 P0"), wait=None,
                                            admit=gw_lane._interp_idle_refusal)
            return str(e.exception)
        gw_state._shared_status = None
        with conn.write_status_lock, mock.patch.object(gateway._trace, "emit") as said:
            why = asyncio.run(both())
        self.assertTrue(why)
        self.assertEqual(self.conn.cmd.serial, 1, "the abort alone")
        self.assertEqual([c.kwargs["level"] for c in said.call_args_list if c.args[0] == "lcnc.write_status_in_use"],
                         ["error", "error"])

    def test_without_a_connection_the_work_runs_and_reads_none(self):
        self.assertIs(asyncio.run(gw_link._in_write_status(None, lambda: gw_link._writing.__dict__.get("mine"))), None)

    def test_the_fixture_notes_a_shared_read_in_a_write(self):
        self.write(lambda _st: gw_link.link().status.interp_state)
        self.assertEqual(link_fixture.SHARED_READS, ["interp_state"])
        link_fixture.SHARED_READS.clear()
        self.assertEqual(gw_link.link().stat.interp_state, linuxcnc.INTERP_IDLE)
        self.assertEqual(link_fixture.SHARED_READS, [])

    def test_the_fixture_notes_a_write_that_never_asked_for_its_own_channel(self):
        def read():
            return gw_link.link().stat.interp_state

        def poll_status():
            return read()

        async def run(fn, held):
            async with (gw_link._get_cmd_lock() if held else contextlib.nullcontext()):
                await asyncio.to_thread(fn)
            return link_fixture.SHARED_READS[:]
        for name, fn, held, noted in (("a worker under the command lock", read, True, ["interp_state"]),
                                      ("the poller", poll_status, True, []),
                                      ("no command runs", read, False, [])):
            with self.subTest(name), mock.patch.object(gw_link, "_cmd_lock", None):
                got = asyncio.run(run(fn, held))
                link_fixture.SHARED_READS.clear()
                self.assertEqual(got, noted)


class OneLinkPerCommand(unittest.TestCase):
    """A command runs on ONE Link (Fable's review of R359): handle_command
    pins the published Link; a reconnect while the command runs makes its
    next link() NotConnected(LINK_CHANGED) — it never continues on the new
    Link with what it read from the old one."""

    def test_a_command_that_outlives_its_link_answers_link_changed(self):
        connect_fake(self)
        new = FakeConnection()
        seen = {}

        async def impl(msg, armed, conn_key=None):
            seen["first"] = gw_link.link()
            swap_connection(new)                   # a reconnect while the command runs
            seen["stat"] = gw_link._stat_now()     # a tolerant read: no connection for this command
            gw_link.link()                         # needs it now
        with mock.patch.object(gateway, "_handle_command_impl", impl):
            with self.assertRaises(gw_link.NotConnected) as cm:
                asyncio.run(gateway.handle_command({"cmd": "x"}, True))
        self.assertEqual(str(cm.exception), gw_link.LINK_CHANGED)
        self.assertIsNone(seen["stat"])
        self.assertIs(current().stat, new.stat)   # outside the command: the new Link

    def test_without_a_reconnect_the_command_reads_its_own_link(self):
        conn = connect_fake(self)

        async def impl(msg, armed, conn_key=None):
            return {"ok": raw_status(gw_link.link().stat) is conn.stat and raw_status(gw_link._stat_now()) is conn.stat}
        with mock.patch.object(gateway, "_handle_command_impl", impl):
            self.assertEqual(asyncio.run(gateway.handle_command({"cmd": "x"}, True)), {"ok": True})

    def test_a_command_that_began_without_a_connection_never_takes_a_later_one(self):
        disconnect(self)
        new = FakeConnection()
        seen = {}

        async def impl(msg, armed, conn_key=None):
            swap_connection(new)                   # the poller connects while the command runs
            seen["stat"] = gw_link._stat_now()     # not this command's connection
            gw_link.link()
        with mock.patch.object(gateway, "_handle_command_impl", impl):
            with self.assertRaises(gw_link.NotConnected) as cm:
                asyncio.run(gateway.handle_command({"cmd": "x"}, True))
        self.assertEqual(str(cm.exception), gw_link.LINK_CHANGED)
        self.assertIsNone(seen["stat"])
        self.assertIs(current().stat, new.stat)   # outside the command: the new Link

    def test_without_a_connection_throughout_it_is_not_connected(self):
        disconnect(self)

        async def impl(msg, armed, conn_key=None):
            gw_link.link()
        with mock.patch.object(gateway, "_handle_command_impl", impl):
            with self.assertRaises(gw_link.NotConnected) as cm:
                asyncio.run(gateway.handle_command({"cmd": "x"}, True))
        self.assertEqual(str(cm.exception), "LinuxCNC not connected")


class AStopOnAChangedLink(unittest.TestCase):
    """A stop whose Link changed before its write is refused like any write
    (it used to go out on the stale channel through the bound method); the
    next press goes out on the new Link."""

    def test_an_abort_on_a_changed_link_is_refused_and_the_next_goes_out(self):
        class _Aborts:
            serial = 0

            def __init__(self):
                self.aborts = 0

            def abort(self):
                self.aborts += 1
                self.serial += 1

            def wait_complete(self, timeout=5.0, /):
                return linuxcnc.RCS_DONE
        old_cmd, new_cmd = _Aborts(), _Aborts()
        connect_fake(self, cmd=old_cmd)
        new = FakeConnection(cmd=new_cmd)
        real = gw_link._in_command_thread

        async def replaced_at_dispatch(fn):
            swap_connection(new)
            return await real(fn)
        with mock.patch.object(gw_link, "_in_command_thread", replaced_at_dispatch):
            r = asyncio.run(gateway.handle_command({"cmd": "abort"}, True))
        self.assertEqual((r["ok"], r.get("error")), (False, gw_link.LINK_CHANGED))
        self.assertEqual((old_cmd.aborts, new_cmd.aborts), (0, 0))
        r = asyncio.run(gateway.handle_command({"cmd": "abort"}, True))
        self.assertTrue(r["ok"], r)
        self.assertEqual((old_cmd.aborts, new_cmd.aborts), (0, 1))


class ClaimsOfAnEarlierLink(unittest.TestCase):
    """A start claim written on an earlier Link is never released by its
    serial against this Link's echo; the quiet controller, held for the
    error proof's window, releases it."""

    def setUp(self):
        self.conn = connect_fake(self)
        saved = list(gw_start._source_claims)
        self.addCleanup(lambda: gw_start._source_claims.__setitem__(slice(None), saved))
        gw_start._source_claims.clear()
        c = gw_start._StartClaim("mdi")
        c.state, c.serial, c.sent_t, c.link_seq = "sent", 5, 0.0, -1   # an earlier Link
        gw_start._source_claims.append(c)
        self.claim = c

    def status(self, *, echo, state, interp, queued=0, exec_state=None):
        s = self.conn.stat
        s.echo_serial_number, s.state, s.interp_state = echo, state, interp
        s.queued_mdi_commands = queued
        s.exec_state = linuxcnc.EXEC_DONE if exec_state is None else exec_state

    def test_a_matching_serial_on_this_link_releases_nothing(self):
        self.status(echo=9, state=linuxcnc.RCS_DONE, interp=linuxcnc.INTERP_READING)
        gw_start._release_start_claims(1.0)
        self.assertEqual(gw_start._source_claims, [self.claim])

    def test_the_quiet_controller_held_for_the_window_releases_it(self):
        self.status(echo=0, state=linuxcnc.RCS_DONE, interp=linuxcnc.INTERP_IDLE)
        gw_start._release_start_claims(1.0)
        self.assertEqual(gw_start._source_claims, [self.claim])          # the window starts
        gw_start._release_start_claims(1.0 + gw_start._CLAIM_ERROR_PROOF_S)
        self.assertEqual(gw_start._source_claims, [])

    def test_a_queued_mdi_keeps_it(self):
        self.status(echo=0, state=linuxcnc.RCS_DONE, interp=linuxcnc.INTERP_IDLE, queued=1)
        gw_start._release_start_claims(1.0)
        gw_start._release_start_claims(1.0 + gw_start._CLAIM_ERROR_PROOF_S)
        self.assertEqual(gw_start._source_claims, [self.claim])

    # Codex R360 VM-I09: written at 100.100, window 20 ms
    def test_a_poll_begun_before_the_write_does_not_start_the_window(self):
        self.claim.sent_t = 100.100
        self.status(echo=0, state=linuxcnc.RCS_ERROR, interp=linuxcnc.INTERP_IDLE)
        gw_start._release_start_claims(100.000)          # begun before the write, evaluated after
        gw_start._release_start_claims(100.105)          # the first poll after it: the window starts
        self.assertEqual(gw_start._source_claims, [self.claim], "released 5 ms after its write")
        gw_start._release_start_claims(100.130)          # after the full window from 100.105
        self.assertEqual(gw_start._source_claims, [])

    def test_a_mark_of_another_proof_does_not_shorten_the_window(self):
        self.claim.sent_t = 100.100
        self.claim.err_since = 99.0                     # left by an earlier proof
        self.status(echo=0, state=linuxcnc.RCS_ERROR, interp=linuxcnc.INTERP_IDLE)
        gw_start._release_start_claims(100.2)
        self.assertEqual(gw_start._source_claims, [self.claim], "the window ran from another proof's mark")
        gw_start._release_start_claims(100.225)          # after the full window from 100.2
        self.assertEqual(gw_start._source_claims, [])

    # Codex R361 VM-I09 rest: the evaluation belongs to the polled Link to
    # its end — a publish or revoke from the connect thread between its reads
    class _HookStat:
        """A status whose `trigger` field runs `hook` once when it is read."""

        def __init__(self, trigger, hook, **fields):
            object.__setattr__(self, "_trigger", trigger)
            object.__setattr__(self, "_hook", hook)
            object.__setattr__(self, "_fields", fields)

        def __getattr__(self, name):
            fields = object.__getattribute__(self, "_fields")
            if name not in fields:
                raise AttributeError(name)
            if name == object.__getattribute__(self, "_trigger"):
                hook = object.__getattribute__(self, "_hook")
                if hook is not None:
                    object.__setattr__(self, "_hook", None)
                    hook()
            return fields[name]

        def poll(self):
            pass

    QUIET = dict(echo_serial_number=0, state=linuxcnc.RCS_DONE, interp_state=linuxcnc.INTERP_IDLE,
                 queued_mdi_commands=0, exec_state=linuxcnc.EXEC_DONE)

    def test_a_link_published_while_a_poll_is_read_starts_no_window_for_it(self):
        self.claim.sent_t = 99.0
        quiet_b = types.SimpleNamespace(**self.QUIET)
        busy_a = dict(self.QUIET, interp_state=linuxcnc.INTERP_READING)
        published = {}

        def publish_b():
            published["b"] = link_fixture.publish(quiet_b)
        a = link_fixture.publish(self._HookStat("echo_serial_number", publish_b, **busy_a))
        gw_start._release_start_claims(100.000, a)        # A's poll; B published while it is read
        self.assertIsNone(self.claim.err_since, "A's poll started a window for B")
        b = published["b"]
        gw_start._release_start_claims(100.025, b)        # B's own first poll: the window starts
        self.assertEqual(gw_start._source_claims, [self.claim], "released without B's full window")
        gw_start._release_start_claims(100.050, b)
        self.assertEqual(gw_start._source_claims, [])

    def test_a_link_revoked_after_its_last_field_releases_nothing(self):
        self.claim.sent_t, self.claim.serial = 99.0, 5
        a = link_fixture.publish(self._HookStat("exec_state", lambda: gw_link._revoke_link("test"),
                                                 **dict(self.QUIET, echo_serial_number=5)))
        gw_start._release_start_claims(100.000, a)
        self.assertEqual(gw_start._source_claims, [self.claim], "a revoked Link's echo released an earlier claim")
        self.assertIsNone(self.claim.err_since, "and it starts no window")

    def test_a_finished_start_of_a_link_revoked_meanwhile_stays_claimed(self):
        """The poll proves the start done; the Link goes before that is booked."""
        for revoked in (False, True):
            with self.subTest(revoked=revoked):
                gw_start._source_claims[:] = [self.claim]
                a = link_fixture.publish(self._HookStat("exec_state", (lambda: gw_link._revoke_link("test")) if revoked else None,
                                                        **dict(self.QUIET, echo_serial_number=5)))
                self.claim.sent_t, self.claim.serial, self.claim.link_seq = 99.0, 5, a.seq
                gw_start._release_start_claims(100.000, a)
                self.assertEqual(gw_start._source_claims, [self.claim] if revoked else [])

    def test_a_poll_that_read_no_link_proves_nothing(self):
        # Fable's check of 7c16f5e9: no Link at the poll's start, one
        # published while it ran — its quiet status is not this poll's
        self.status(echo=0, state=linuxcnc.RCS_DONE, interp=linuxcnc.INTERP_IDLE)
        gateway._release_after_poll(1.0, None)
        gateway._release_after_poll(1.0 + gw_start._CLAIM_ERROR_PROOF_S, None)
        self.assertEqual(gw_start._source_claims, [self.claim])
        self.assertIsNone(self.claim.err_since)

    def test_a_poll_of_a_replaced_link_proves_nothing(self):
        polled = gw_link._link
        swap_connection(FakeConnection(stat=self.conn.stat))   # replaced while that poll ran
        self.status(echo=0, state=linuxcnc.RCS_DONE, interp=linuxcnc.INTERP_IDLE)
        gw_start._release_start_claims(1.0, polled)
        gw_start._release_start_claims(1.0 + gw_start._CLAIM_ERROR_PROOF_S, polled)
        self.assertEqual(gw_start._source_claims, [self.claim])
        self.assertIsNone(self.claim.err_since)


class OneConnectAtATime(unittest.TestCase):
    def test_a_failing_attempt_revokes_only_the_link_it_found(self):
        connect_fake(self)
        from link_fixture import restore_after
        restore_after(self)
        published = {}
        real_stat = gateway.linuxcnc.stat

        class _Dead:
            def __init__(self):
                assert gw_instance._connect_lock.locked(), "a connect runs under _connect_lock"
                # someone else publishes while this attempt runs
                published["link"] = link_fixture.publish(real_stat())

            def poll(self):
                raise linuxcnc.error("no status channel")
        with mock.patch.object(gw_instance, "_nml_connectable", lambda: True), \
                mock.patch.object(gateway.linuxcnc, "stat", _Dead):
            self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertIs(gw_link._link, published["link"])


def _heal_read(case):
    """The heal's ONE current read (admission package stage 1, Codex R683
    MT683-01): the fixture from a poll of the current Link's status, the
    plane from the test's reader (`case.plane`, the live connection's fresh
    snapshot); its gate is `case.not_ready` (_gate_on patched beside it)."""
    def read(armed):
        st = gw_link.link().stat
        st.poll()
        return gw_state._ControllerRead(types.SimpleNamespace(g5x_index=getattr(st, "g5x_index", None)),
                                       case.plane, None)
    return read


class _ModeStat:
    """A status whose task mode the test sets; poll() runs a hook once."""

    def __init__(self, task_mode):
        self.task_mode = task_mode
        self.interp_state = linuxcnc.INTERP_IDLE
        self.g5x_index = 7          # G59.1 — the TWP scratch row the heal leaves
        self.on_poll = None

    def poll(self):
        if self.on_poll is not None:
            hook, self.on_poll = self.on_poll, None
            hook()


class _ModeCmd:
    """A command channel: mode() moves its status only when `obeys`; mdi
    writes are booked; a hook may run after the Nth write."""

    def __init__(self, stat, name, events, obeys=True, serial=40):
        self.stat, self.name, self.events, self.obeys, self.serial = stat, name, events, obeys, serial
        self.after_write = None

    def _wrote(self, what):
        self.serial += 1
        self.events.append((self.name, what, self.serial))
        if self.after_write is not None:
            hook, self.after_write = self.after_write, None
            hook()

    def mode(self, m, /):
        if self.obeys:
            self.stat.task_mode = m
        self._wrote(("mode", m))

    def mdi(self, text, /):
        self._wrote(("mdi", text))

    def task_plan_synch(self):
        self._wrote(("task_plan_synch",))

    def wait_complete(self, timeout=5.0, /):
        return linuxcnc.RCS_DONE


class SetModeReadsItsOwnLink(unittest.TestCase):
    """set_mode polls AND reads its own Link (Codex R359 VM-I05): a Link
    replaced meanwhile confirms nothing and books nothing."""

    def setUp(self):
        self.events = []
        saved = dict(gw_lane._jogs.rows)
        self.addCleanup(lambda: (gw_lane._jogs.rows.clear(), gw_lane._jogs.rows.update(saved)))
        gw_lane._jogs.rows.clear()

    def run_set_mode(self, mode=linuxcnc.MODE_MDI):
        async def go():
            async with gw_link._get_cmd_lock():
                await gw_lane.set_mode(mode)
        asyncio.run(go())

    def test_an_ignored_switch_on_the_old_link_is_not_confirmed_by_the_new(self):
        old_stat = _ModeStat(linuxcnc.MODE_MANUAL)
        old = _ModeCmd(old_stat, "old", self.events, obeys=False)     # keeps MANUAL
        connect_fake(self, stat=old_stat, cmd=old)
        new_stat = _ModeStat(linuxcnc.MODE_MDI)
        old.after_write = lambda: swap_connection(FakeConnection(stat=new_stat, cmd=_ModeCmd(new_stat, "new", self.events)))
        with self.assertRaises(PermissionError) as cm:
            self.run_set_mode()
        self.assertEqual(str(cm.exception), gw_link.LINK_CHANGED)

    def test_the_ignored_switch_without_a_replacement_is_still_refused(self):
        old_stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=old_stat, cmd=_ModeCmd(old_stat, "old", self.events, obeys=False))
        with self.assertRaises(ValueError) as cm:
            self.run_set_mode()
        self.assertIn("MANUAL", str(cm.exception))

    def test_a_replacement_before_the_early_return_books_nothing(self):
        stat = _ModeStat(linuxcnc.MODE_MDI)       # already in MDI: the early return
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        gw_lane._jogs.rows[0] = (0, 0)
        # the new Link shows MDI too: before VM-I05 its status confirmed the
        # early return for the OLD Link and cleared that Link's jogs
        stat.on_poll = lambda: swap_connection(FakeConnection(stat=_ModeStat(linuxcnc.MODE_MDI)))
        with self.assertRaises(PermissionError):
            self.run_set_mode()
        self.assertEqual(gw_lane._jogs.rows, {0: (0, 0)}, "a replaced Link must not clear this one's jogs")

    def test_a_mode_there_already_ends_the_jogs_task_cannot_have(self):
        """No switch is written: MDI and AUTO refuse to run beside a jog, so a
        booking left over is of a jog that ended. MANUAL says nothing."""
        for mode, left in ((linuxcnc.MODE_MDI, {}), (linuxcnc.MODE_AUTO, {}), (linuxcnc.MODE_MANUAL, {0: (0, 0)})):
            with self.subTest(mode):
                stat = _ModeStat(mode)
                connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
                gw_lane._jogs.rows[0] = (0, 0)
                self.run_set_mode(mode)
                self.assertEqual((gw_lane._jogs.rows, self.events), (left, []))

    def test_the_switch_on_an_unchanged_link_goes_through(self):
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        self.run_set_mode()
        self.assertEqual(stat.task_mode, linuxcnc.MODE_MDI)


class MultiStepCommandsKeepTheirLink(unittest.TestCase):
    """A command of several writes keeps its Link (Codex R359 VM-I06):
    after a reconnect the rest is refused, what went out stays booked."""

    def setUp(self):
        self.events = []
        for name, value in (("_start_guard", None), ("reject_if_auto_running", None)):
            orig = getattr(link_fixture.home(name), name)
            self.addCleanup(setattr, link_fixture.home(name), name, orig)

        async def no_guard(armed, **_k):
            return None
        gateway._start_guard = no_guard
        gw_params.reject_if_auto_running = lambda: None
        gw_state._shared_status = None   # (handlers called directly below)
        # the class on a current read (3b-2 B) is not this test's subject:
        # with no status at all it would refuse every handler here
        p = mock.patch.object(gw_state, "_controller_gate_refusal", lambda gate, armed: None)
        p.start()
        self.addCleanup(p.stop)

    def test_mode_then_mdi(self):
        old_stat = _ModeStat(linuxcnc.MODE_MANUAL)
        old = _ModeCmd(old_stat, "old", self.events)
        connect_fake(self, stat=old_stat, cmd=old)
        new_stat = _ModeStat(linuxcnc.MODE_MDI)
        old.after_write = lambda: swap_connection(FakeConnection(stat=new_stat, cmd=_ModeCmd(new_stat, "new", self.events)))

        async def go():
            async with gw_link._get_cmd_lock():
                with gw_link._pinned_link():
                    await gw_lane.set_mode(linuxcnc.MODE_MDI)
                    await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=None)
        with self.assertRaises((PermissionError, gw_link.NotConnected)):
            asyncio.run(go())
        self.assertEqual([e[1] for e in self.events], [("mode", linuxcnc.MODE_MDI)], "the MDI text went to the new Link")

    def test_m6_then_g43_through_the_real_handler(self):
        stat = _ModeStat(linuxcnc.MODE_MDI)
        old = _ModeCmd(stat, "old", self.events)
        connect_fake(self, stat=stat, cmd=old)
        new_stat = _ModeStat(linuxcnc.MODE_MDI)
        old.after_write = lambda: swap_connection(FakeConnection(stat=new_stat, cmd=_ModeCmd(new_stat, "new", self.events, serial=80)))

        async def go():
            async with gw_link._get_cmd_lock():
                with gw_link._pinned_link():
                    return await gateway._cmds_tool_table("tool_change", {"cmd": "tool_change", "tool_number": 7}, True, None)
        # the change is LinuxCNC's: the reply says what is missing (R701 MT-I149)
        self.assertEqual(asyncio.run(go()),
                         {"ok": False, "error": "T7 sent, length offset not set — connection changed"})
        self.assertEqual(self.events, [("old", ("mdi", "T7 M6"), 41)], "G43 H7 went to the new Link")

    def test_m6_then_g43_without_a_reconnect_both_on_one_link(self):
        stat = _ModeStat(linuxcnc.MODE_MDI)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))

        async def go():
            async with gw_link._get_cmd_lock():
                with gw_link._pinned_link():
                    return await gateway._cmds_tool_table("tool_change", {"cmd": "tool_change", "tool_number": 7}, True, None)
        self.assertEqual(asyncio.run(go()), {"ok": True})
        self.assertEqual(self.events, [("old", ("mdi", "T7 M6"), 41), ("old", ("mdi", "G43 H7"), 42)])


class BackgroundSequencesKeepTheirLink(unittest.TestCase):
    """The same rule outside a command (Codex R359 VM-I06, "the other
    multi-step sequences"): the reserved-fixture heal (MDI, then G54) and
    the toolsetter read-back (the synch's mode check, the synch, the file)
    run on ONE Link; the heal also holds _cmd_lock, as set_mode requires."""

    def setUp(self):
        self.events = []
        for name in ("reject_if_auto_running", "_reserved_heal_pending", "_reserved_fixture_warning",
                     "_reserved_heal_inflight", "_reserved_heal_last_try"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        gw_params.reject_if_auto_running = lambda: None
        gateway._reserved_heal_pending = 7
        gateway._reserved_heal_inflight = False
        # a fresh _cmd_lock for this test's loop (a Lock binds to the loop of
        # its first contention — an earlier test's)
        self.addCleanup(setattr, gw_link, "_cmd_lock", gw_link._cmd_lock)
        gw_link._cmd_lock = None
        # the heal's current read: a TWP machine, no plane active (fresh
        # reader), ready
        self.plane = {"twp_active": 0}
        self.not_ready = None
        for name, value in (("_controller_read", _heal_read(self)),
                            ("_gate_on", lambda gate, read, armed: self.not_ready),
                            ("_twp_capability", lambda: True)):
            p = mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_the_heal_refuses_its_g54_after_a_reconnect(self):
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        new_stat = _ModeStat(linuxcnc.MODE_MDI)
        real_set_mode = gw_lane.set_mode

        async def then_reconnect(*a, **k):
            await real_set_mode(*a, **k)
            swap_connection(FakeConnection(stat=new_stat, cmd=_ModeCmd(new_stat, "new", self.events)))
        with mock.patch.object(gw_lane, "set_mode", then_reconnect):
            asyncio.run(gateway._reserved_fixture_heal(gw_link.current_link()))
        self.assertEqual(self.events, [("old", ("mode", linuxcnc.MODE_MDI), 41)], "G54 went to the new Link")
        self.assertEqual(gateway._reserved_heal_pending, 7, "a refused heal is not healed")

    def test_a_link_replaced_in_the_g54_wait_heals_nothing(self):
        stat = _ModeStat(linuxcnc.MODE_MDI)              # already MDI: the G54 is the first write
        cmd = _ModeCmd(stat, "old", self.events)
        connect_fake(self, stat=stat, cmd=cmd)
        gateway._reserved_fixture_warning = "G59.1 active at the last shutdown"
        cmd.after_write = lambda: swap_connection(FakeConnection(stat=_ModeStat(linuxcnc.MODE_MDI)))
        asyncio.run(gateway._reserved_fixture_heal(gw_link.current_link()))
        self.assertEqual(self.events, [("old", ("mdi", "G54"), 41)])
        self.assertEqual(gateway._reserved_heal_pending, 7, "the replaced Link's G54 declared the row healed")
        self.assertEqual(gateway._reserved_fixture_warning, "G59.1 active at the last shutdown")

    def test_the_heal_on_one_link_writes_both(self):
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        asyncio.run(gateway._reserved_fixture_heal(gw_link.current_link()))
        self.assertEqual(self.events, [("old", ("mode", linuxcnc.MODE_MDI), 41), ("old", ("mdi", "G54"), 42)])
        self.assertIsNone(gateway._reserved_heal_pending)

    def run_behind_a_command(self, stat, during):
        """The heal queued behind a command holding _cmd_lock; `during` is
        what that command does to the machine before it releases."""
        async def go():
            lock = gw_link._get_cmd_lock()
            await lock.acquire()
            heal = asyncio.ensure_future(gateway._reserved_fixture_heal(gw_link.current_link()))
            for _ in range(20):
                await asyncio.sleep(0)
            during()
            lock.release()
            await heal
        asyncio.run(go())

    def test_a_fixture_selected_ahead_of_the_heal_supersedes_it(self):
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        self.run_behind_a_command(stat, lambda: setattr(stat, "g5x_index", 1))   # G54 selected
        self.assertEqual(self.events, [], "the heal wrote over the fixture the command selected")
        self.assertIsNone(gateway._reserved_heal_pending)

    def test_a_plane_oriented_ahead_of_the_heal_supersedes_it(self):
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        self.run_behind_a_command(stat, lambda: self.plane.update(twp_active=1))
        self.assertEqual(self.events, [], "the heal wrote G54 over the oriented plane")
        self.assertIsNone(gateway._reserved_heal_pending)

    def test_a_machine_no_longer_ready_defers_it(self):
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        self.run_behind_a_command(stat, lambda: setattr(self, "not_ready", "Machine busy"))
        self.assertEqual(self.events, [])
        self.assertEqual(gateway._reserved_heal_pending, 7, "a deferred heal stays pending")

    def test_a_fixture_selected_at_the_write_is_refused_there(self):
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        cmd = _ModeCmd(stat, "old", self.events)
        connect_fake(self, stat=stat, cmd=cmd)
        cmd.after_write = lambda: setattr(stat, "g5x_index", 1)   # another GUI, after the switch
        asyncio.run(gateway._reserved_fixture_heal(gw_link.current_link()))
        self.assertEqual(self.events, [("old", ("mode", linuxcnc.MODE_MDI), 41)], "G54 written over G54's selection")
        self.assertEqual(gateway._reserved_heal_pending, 7, "refused at the write: tried again, then superseded")

    def test_the_heal_waits_for_a_command_in_flight(self):
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))

        async def go():
            lock = gw_link._get_cmd_lock()
            await lock.acquire()                   # a client's command holds it
            heal = asyncio.ensure_future(gateway._reserved_fixture_heal(gw_link.current_link()))
            for _ in range(20):
                await asyncio.sleep(0)
            during = list(self.events)
            lock.release()
            await heal
            return during
        self.assertEqual(asyncio.run(go()), [], "the heal wrote while a command held _cmd_lock")
        self.assertEqual(len(self.events), 2)

    def test_the_read_back_refuses_its_synch_after_a_reconnect(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        var = f"{tmp.name}/m.var"
        with open(var, "w") as f:
            f.write("".join(f"{k}\t1.000000\n" for k in gateway.TOOLSETTER_BASIS_KEYS))
        stat = _ModeStat(linuxcnc.MODE_MDI)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        new_stat = _ModeStat(linuxcnc.MODE_MDI)
        real_read = gw_preview.read_var_snapshot
        reads = []

        def first_read_then_reconnect(*a, **k):
            out = real_read(*a, **k)
            if not reads:
                swap_connection(FakeConnection(stat=new_stat, cmd=_ModeCmd(new_stat, "new", self.events)))
            reads.append(out)
            return out
        booked = []
        with mock.patch.object(gw_state, "_resolve_var_file_path", lambda: var), \
                mock.patch.object(gw_preview, "read_var_snapshot", first_read_then_reconnect), \
                mock.patch.object(gw_toolsetter, "_ts_book", lambda *a, **k: booked.append(a)):
            asyncio.run(gw_preview._ts_read_back("prog.ngc", None, gw_link.current_link()))
        self.assertEqual(self.events, [], "the synch went to the new Link")
        self.assertEqual(booked, [])


class _Synch:
    """The interpreter at a synch: writes the parameter file afresh (a new
    inode) with `value`; its wait runs `on_wait` once."""

    def __init__(self, path, value, events, keys=None):
        self.path, self.value, self.events, self.serial = path, value, events, 40
        self.keys = list(keys) if keys is not None else list(gateway.TOOLSETTER_BASIS_KEYS)
        self.on_wait = None

    def task_plan_synch(self):
        import os
        self.serial += 1
        self.events.append(("task_plan_synch", self.serial))
        tmp = self.path + ".new"
        with open(tmp, "w") as f:
            f.write("".join(f"{k}\t{self.value:.6f}\n" for k in self.keys))
        os.replace(tmp, self.path)

    def wait_complete(self, timeout=5.0, /):
        if self.on_wait is not None:
            hook, self.on_wait = self.on_wait, None
            hook()
        return linuxcnc.RCS_DONE


class CompletionsKeepTheirLink(unittest.TestCase):
    """Codex R360 VM-I06 rest: the background sequences keep their Link to
    the END — the read-back books, the heal declares its row healed, only
    while the Link that wrote and waited is still the published one."""

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.var = f"{tmp.name}/m.var"
        with open(self.var, "w") as f:
            f.write("".join(f"{k}\t1.000000\n" for k in gateway.TOOLSETTER_BASIS_KEYS))
        self.events, self.booked = [], []
        self.addCleanup(setattr, gw_link, "_cmd_lock", gw_link._cmd_lock)
        gw_link._cmd_lock = None
        for name, value in (("_resolve_var_file_path", lambda: self.var),
                            ("_ts_book", lambda values, origin: self.booked.append((origin, values)))):
            p = mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)
        self.cmd = _Synch(self.var, 2.0, self.events)
        connect_fake(self, stat=_ModeStat(linuxcnc.MODE_MDI), cmd=self.cmd)

    def replaced(self):
        swap_connection(FakeConnection(stat=_ModeStat(linuxcnc.MODE_MDI)))

    def test_unchanged_the_read_back_books_the_synched_values(self):
        asyncio.run(gw_preview._ts_read_back("prog.ngc", None, gw_link.current_link()))
        self.assertEqual([(o, set(v.values())) for o, v in self.booked], [("read", {2.0})])

    def test_a_link_replaced_in_the_synchs_wait_books_nothing(self):
        self.addCleanup(setattr, gw_toolsetter, "_ts_readback_tried", gw_toolsetter._ts_readback_tried)
        gw_toolsetter._ts_readback_tried = (1, "prog.ngc")     # the once-per-version-and-program latch
        self.cmd.on_wait = self.replaced
        asyncio.run(gw_preview._ts_read_back("prog.ngc", None, gw_link.current_link()))
        self.assertEqual(len(self.events), 1)            # the synch went out, on its Link
        self.assertEqual(self.booked, [], "a completion of a replaced Link was booked")
        self.assertIsNone(gw_toolsetter._ts_readback_tried, "not tried again on the new Link")

    def test_a_file_permission_error_is_the_files_and_keeps_the_latch(self):
        # Fable's check of f4ba0f31: `except PermissionError` took a real file
        # refusal for a Link refusal and released the latch (due on every poll)
        self.addCleanup(setattr, gw_toolsetter, "_ts_readback_tried", gw_toolsetter._ts_readback_tried)
        gw_toolsetter._ts_readback_tried = (1, "prog.ngc")
        traced = []

        def denied(*a, **k):
            raise PermissionError(13, "Permission denied", self.var)
        with mock.patch.object(gw_preview, "read_var_snapshot", denied), \
                mock.patch.object(gateway._trace, "emit", lambda name, **kw: traced.append((name, kw))):
            asyncio.run(gw_preview._ts_read_back("prog.ngc", None, gw_link.current_link()))
        whys = [kw.get("why") for n, kw in traced if n == "toolsetter.read_back_failed"]
        self.assertEqual(whys, ["file"])
        self.assertEqual(gw_toolsetter._ts_readback_tried, (1, "prog.ngc"), "a file refusal released the latch")

    def test_a_link_replaced_at_the_last_file_read_books_nothing(self):
        real = gw_preview.read_var_snapshot
        reads = []

        def second_read_replaces(*a, **k):
            out = real(*a, **k)
            reads.append(1)
            if len(reads) == 2:
                self.replaced()
            return out
        with mock.patch.object(gw_preview, "read_var_snapshot", second_read_replaces):
            asyncio.run(gw_preview._ts_read_back("prog.ngc", None, gw_link.current_link()))
        self.assertEqual(self.booked, [], "a completion of a replaced Link was booked")


class TheSkipFlagClearOnAReplacedLink(unittest.TestCase):
    """The run-from-line flag clear (#3116=0 after a sequence that armed it)
    confirmed by an MDI whose Link a reconnect replaced vouches nothing: the
    flag stays unknown and the next start clears it first (VM-I06 class)."""

    def setUp(self):
        for name in ("_skip_flag_unknown", "_rfl_flag_task"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        gw_start._skip_flag_unknown = True
        stat = _ModeStat(linuxcnc.MODE_MDI)
        stat.task_state = linuxcnc.STATE_ON
        stat.joint, stat.joints = ({"homing": 0},) * 3, 3
        connect_fake(self, stat=stat)
        self.stat = stat

    def run_clear(self, replace):
        async def step(text, timeout_s=10.0, admit=None):
            if replace:
                swap_connection(FakeConnection(stat=self.stat))
            return True, ""

        async def go():
            with gw_link._pinned_link(), mock.patch.object(gateway, "_rfl_mdi_step", step), \
                    mock.patch.object(gw_start, "_rfl_phase", lambda *a, **k: None):
                gateway._rfl_clear_flag()
                await gw_start._rfl_flag_task
        asyncio.run(go())

    def test_cleared_on_its_own_link_the_flag_is_known(self):
        self.run_clear(replace=False)
        self.assertFalse(gw_start._skip_flag_unknown)

    def test_cleared_on_a_replaced_link_the_flag_stays_unknown(self):
        self.run_clear(replace=True)
        self.assertTrue(gw_start._skip_flag_unknown, "a replaced Link's #3116=0 vouched the flag")


class TheG30ConfirmedReadKeepsItsLink(unittest.TestCase):
    """read_g30 / set_g30 / capture_g30 confirm from _g30_synch_read — the
    read-back's shape (synch, wait, file read): a confirmation through a
    Link replaced meanwhile is none (Fable's check of f4ba0f31)."""

    KEYS = ["5181", "5182", "5183"]

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.var = f"{tmp.name}/m.var"
        with open(self.var, "w") as f:
            f.write("".join(f"{k}\t1.000000\n" for k in self.KEYS))
        self.events = []
        for name in ("_cmd_lock", "_var_file_lock"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        gw_link._cmd_lock = gw_params._var_file_lock = None
        self.cmd = _Synch(self.var, 2.0, self.events, keys=self.KEYS)
        connect_fake(self, stat=_ModeStat(linuxcnc.MODE_MDI), cmd=self.cmd)

    def read(self):
        async def go():
            with gw_link._pinned_link():
                return await gw_g30._g30_synch_read(self.var, self.KEYS)
        return asyncio.run(go())

    def replaced(self):
        swap_connection(FakeConnection(stat=_ModeStat(linuxcnc.MODE_MDI)))

    def test_unchanged_the_synched_values_are_confirmed(self):
        self.assertEqual(set(self.read().values()), {2.0})

    def test_a_link_replaced_in_the_synchs_wait_confirms_nothing(self):
        self.cmd.on_wait = self.replaced
        with self.assertRaises(gw_g30._G30Unconfirmed):
            self.read()

    def test_a_link_replaced_at_the_last_file_read_confirms_nothing(self):
        real, reads = gw_g30.read_var_snapshot, []

        def second_read_replaces(*a, **k):
            out = real(*a, **k)
            reads.append(1)
            if len(reads) == 2:
                self.replaced()
            return out
        with mock.patch.object(gw_g30, "read_var_snapshot", second_read_replaces):
            with self.assertRaises(gw_g30._G30Unconfirmed):
                self.read()


class TheViewerInitCacheIsTheLinks(unittest.TestCase):
    """build_viewer_init reads the status (axis mask, limits) and the INI:
    its cache entries belong to the Link read through (VM-I08)."""

    def setUp(self):
        saved = dict(gw_facts._session.viewer_init)
        self.addCleanup(lambda: (gw_facts._session.viewer_init.clear(), gw_facts._session.viewer_init.update(saved)))
        gw_facts._session.viewer_init.clear()

    def test_an_old_build_never_publishes_for_the_new_link(self):
        connect_fake(self)
        real_cfg = gw_machine.get_machine_cfg

        def cfg_then_reconnect():
            out = real_cfg()
            link_fixture.publish(linuxcnc.stat())
            return out
        with mock.patch.object(gw_machine, "get_machine_cfg", cfg_then_reconnect):
            mine = gw_machine.build_viewer_init("/assets/")
        self.assertIsInstance(mine, dict)                  # its own answer
        self.assertEqual(gw_facts._session.viewer_init, {}, "an old build published for the new Link")

    def test_a_link_change_clears_it_and_a_current_build_stores(self):
        connect_fake(self)
        gw_machine.build_viewer_init("/assets/")
        self.assertEqual(len(gw_facts._session.viewer_init), 1)
        link_fixture.publish(linuxcnc.stat())
        self.assertEqual(gw_facts._session.viewer_init, {}, "a Link change left the old Link's entries")


class ReservedRowsOnlyOnATwpMachine(unittest.TestCase):
    """G59–G59.3 are reserved only where TWP rules apply (TWP-08 / TWP-08a,
    the ONE predicate _twp_capable): on a switchable machine without the
    TWP stack — a TCP trunnion — they are ordinary fixtures, and the boot
    heal must leave them (it decided by "switchable" and would have put an
    operator's G59 back to G54; Fable's check of 3e3ec6ed). On a TWP
    machine an unread plane state defers the heal."""

    def setUp(self):
        for name in ("_reserved_heal_checked", "_reserved_heal_pending", "_reserved_fixture_warning",
                     "_reserved_heal_inflight", "_reserved_heal_last_try", "reject_if_auto_running",
                     "_cmd_lock"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        # (getattr with a default: the red check runs these tests against
        # the product before the retry cadence existed)
        self.addCleanup(setattr, gateway, "_reserved_heal_decl_tried",
                        getattr(gateway, "_reserved_heal_decl_tried", 0.0))
        gateway._reserved_heal_checked = False
        gateway._reserved_heal_decl_tried = 0.0
        gateway._reserved_heal_pending = None
        gateway._reserved_fixture_warning = ""
        gateway._reserved_heal_inflight = False
        gw_link._cmd_lock = None
        gw_params.reject_if_auto_running = lambda: None
        self.events = []

    TWP, TCP = {"type": "xyzacb-trsrn"}, {"type": "xyzac-trt"}

    def boot_tick(self, capable, decl=True, parse=None):
        """The first tick with G59.1 active, read through the test's Link;
        `decl`: the kins declaration read (TWP or a TCP trunnion)."""
        if gw_link._link is None:
            connect_fake(self)
        st = types.SimpleNamespace(g5x_index=7, twp_active=False, permissions={})
        if parse is None:
            def parse():
                return (self.TWP if capable else self.TCP) if decl else None
        with mock.patch.object(gw_facts, "_kins_is_switchable", lambda: True), \
                mock.patch.object(gw_facts, "_parse_kins_decl", parse):
            gateway._reserved_fixture_heal_tick(st)

    def test_a_boot_read_that_loses_its_link_decides_nothing(self):
        # Codex R361 VM-I10: the first read succeeded, its Link was revoked
        # meanwhile — the old tick spent the one-shot and a second look read
        # "unknown" as "not TWP": no banner, no heal, for good
        connect_fake(self)
        calls = []

        def read_then_revoked():
            calls.append(1)
            if len(calls) == 1:
                swap_connection(None)          # revoked while the INI was read
                return self.TWP                # its own, local result
            return self.TWP if gw_link._link is not None else None
        self.boot_tick(capable=True, parse=read_then_revoked)
        self.assertFalse(gateway._reserved_heal_checked, "the one-shot spent on a read whose Link was lost")
        self.assertIsNone(gateway._reserved_heal_pending)
        swap_connection(FakeConnection())      # reconnected
        gateway._reserved_heal_decl_tried = 0.0
        self.boot_tick(capable=True)
        self.assertEqual(gateway._reserved_heal_pending, 7)
        self.assertIn("TWP scratch row", gateway._reserved_fixture_warning)

    def test_a_pinned_out_heal_keeps_its_job_and_banner(self):
        # Fable's check of fd1153fc: the heal's "superseded" was cleared with
        # no owner check — read through the NEW Link's declaration, a heal
        # whose own Link was replaced dropped the job
        gateway._reserved_heal_pending = 7
        gateway._reserved_fixture_warning = "G59.1 active at the last shutdown"
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))

        def replaced_then_read_tcp():
            swap_connection(FakeConnection(stat=stat))
            return False                       # the new Link's declaration: a TCP trunnion
        with mock.patch.object(gw_facts, "_twp_capability", replaced_then_read_tcp):
            asyncio.run(gateway._reserved_fixture_heal(gw_link.current_link()))
        self.assertEqual(self.events, [])
        self.assertEqual(gateway._reserved_heal_pending, 7, "a pinned-out heal dropped its job")
        self.assertEqual(gateway._reserved_fixture_warning, "G59.1 active at the last shutdown")

    def test_a_replaced_links_snapshot_spends_no_boot_check(self):
        connect_fake(self)
        polled = gw_link._link
        swap_connection(FakeConnection())      # replaced after the poll that made `st`
        st = types.SimpleNamespace(g5x_index=7, twp_active=False, permissions={})
        with mock.patch.object(gw_facts, "_parse_kins_decl", lambda: self.TWP):
            gateway._reserved_fixture_heal_tick(st, polled)
        self.assertFalse(gateway._reserved_heal_checked, "a replaced Link's snapshot spent the one-shot")
        self.assertIsNone(gateway._reserved_heal_pending)

    def test_a_replaced_links_snapshot_clears_no_job(self):
        connect_fake(self)
        polled = gw_link._link
        gateway._reserved_heal_checked = True
        gateway._reserved_heal_pending = 7
        gateway._reserved_fixture_warning = "G59.1 active at the last shutdown"
        swap_connection(FakeConnection())      # replaced after the poll
        st = types.SimpleNamespace(g5x_index=1, twp_active=False, permissions={})   # "G54 selected"
        gateway._reserved_fixture_heal_tick(st, polled)
        self.assertEqual(gateway._reserved_heal_pending, 7, "a replaced Link's snapshot cleared the job")
        self.assertEqual(gateway._reserved_fixture_warning, "G59.1 active at the last shutdown")

    def test_a_queued_heal_with_an_unknown_declaration_keeps_its_job_and_banner(self):
        # Codex R361 VM-I10: no Link / an unreadable INI is "unknown", never
        # "no TWP" — the heal waits and keeps the job and its banner
        gateway._reserved_heal_pending = 7
        gateway._reserved_fixture_warning = "G59.1 active at the last shutdown"
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        with mock.patch.object(gw_facts, "_parse_kins_decl", lambda: None):
            asyncio.run(gateway._reserved_fixture_heal(gw_link.current_link()))
        self.assertEqual(self.events, [])
        self.assertEqual(gateway._reserved_heal_pending, 7, "an unknown declaration dropped the heal")
        self.assertEqual(gateway._reserved_fixture_warning, "G59.1 active at the last shutdown")

    def test_an_unread_declaration_does_not_spend_the_boot_check(self):
        # Fable's check of 7c16f5e9: an unread declaration reads "not TWP"
        self.boot_tick(capable=False, decl=False)
        self.assertFalse(gateway._reserved_heal_checked, "the one-shot spent on an unread declaration")
        self.assertIsNone(gateway._reserved_heal_pending)
        gateway._reserved_heal_decl_tried = 0.0          # the retry cadence has passed
        self.boot_tick(capable=True)                     # read now: a TWP machine
        self.assertEqual(gateway._reserved_heal_pending, 7)

    def test_a_tcp_trunnions_g59_1_is_an_ordinary_fixture(self):
        self.boot_tick(capable=False)
        self.assertIsNone(gateway._reserved_heal_pending, "an ordinary G59.1 set to be healed")
        self.assertEqual(gateway._reserved_fixture_warning, "")

    def test_a_twp_machines_g59_1_is_its_scratch_row(self):
        self.boot_tick(capable=True)
        self.assertEqual(gateway._reserved_heal_pending, 7)
        self.assertIn("TWP scratch row", gateway._reserved_fixture_warning)

    def test_the_heal_on_a_machine_without_twp_writes_nothing(self):
        gateway._reserved_heal_pending = 7
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        with mock.patch.object(gw_facts, "_twp_capability", lambda: False):
            asyncio.run(gateway._reserved_fixture_heal(gw_link.current_link()))
        self.assertEqual(self.events, [])
        self.assertIsNone(gateway._reserved_heal_pending)

    def test_an_unread_plane_state_on_a_twp_machine_defers(self):
        gateway._reserved_heal_pending = 7
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", self.events))
        with mock.patch.object(gw_facts, "_twp_capability", lambda: True), \
                mock.patch.object(gw_state, "_reader_fresh_get", lambda f: None):
            asyncio.run(gateway._reserved_fixture_heal(gw_link.current_link()))
        self.assertEqual(self.events, [])
        self.assertEqual(gateway._reserved_heal_pending, 7, "unknown defers, never heals or drops")


class _SlowG54(_ModeCmd):
    """The heal's G54 runs on (wait_complete: -1 per slice, as LinuxCNC
    answers a running MDI) until `done`; an abort is booked and answered."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        import threading
        self.g54_written = threading.Event()
        self.done = threading.Event()

    def mdi(self, text, /):
        super().mdi(text)
        if text == "G54":
            self.g54_written.set()

    def abort(self):
        self._wrote(("abort",))
        self.done.set()

    def wait_complete(self, timeout=5.0, /):
        if self.g54_written.is_set() and not self.done.is_set():
            self.done.wait(timeout)
            return -1 if not self.done.is_set() else linuxcnc.RCS_DONE
        return linuxcnc.RCS_DONE


class AnAbortDuringTheHeal(unittest.TestCase):
    """The heal holds _cmd_lock (package 2b), so an abort must not queue
    behind its G54 wait: _preempt_inflight cancels it like a client's
    handler; the abort goes out after the current wait slice."""

    def setUp(self):
        self.events = []
        for name in ("reject_if_auto_running", "_reserved_heal_pending", "_reserved_fixture_warning",
                     "_reserved_heal_inflight", "_reserved_heal_last_try", "_reserved_heal_task"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        gw_params.reject_if_auto_running = lambda: None
        gateway._reserved_heal_pending = 7
        gateway._reserved_heal_inflight = False
        # a fresh _cmd_lock for this test's loop (a Lock binds to the loop of
        # its first contention — an earlier test's)
        self.addCleanup(setattr, gw_link, "_cmd_lock", gw_link._cmd_lock)
        gw_link._cmd_lock = None
        # the heal's current read: a TWP machine, no plane active (fresh
        # reader), ready
        self.plane = {"twp_active": 0}
        self.not_ready = None
        for name, value in (("_controller_read", _heal_read(self)),
                            ("_gate_on", lambda gate, read, armed: self.not_ready),
                            ("_twp_capability", lambda: True)):
            p = mock.patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_the_abort_goes_out_within_a_slice(self):
        import time
        stat = _ModeStat(linuxcnc.MODE_MDI)
        cmd = _SlowG54(stat, "old", self.events)
        connect_fake(self, stat=stat, cmd=cmd)

        async def go():
            gateway._reserved_heal_task = asyncio.ensure_future(gateway._reserved_fixture_heal(gw_link.current_link()))
            deadline = time.monotonic() + 10.0
            while not cmd.g54_written.is_set():
                self.assertLess(time.monotonic(), deadline, "the heal never wrote its G54")
                self.assertFalse(gateway._reserved_heal_task.done(), "the heal ended without its G54")
                await asyncio.sleep(0.01)
            t0 = time.monotonic()
            gateway._preempt_inflight("abort", 0)
            reply = await gateway.handle_command({"cmd": "abort"}, True)
            took = time.monotonic() - t0
            with self.assertRaises(asyncio.CancelledError):
                await gateway._reserved_heal_task
            return reply, took
        reply, took = asyncio.run(go())
        self.assertTrue(reply["ok"], reply)
        self.assertLess(took, 1.0, "the abort waited behind the heal's G54 (5 s)")
        self.assertEqual([e[1] for e in self.events], [("mdi", "G54"), ("abort",)])
        self.assertEqual(gateway._reserved_heal_pending, 7, "a cancelled heal is not healed")


class TheReadBackOnAChangedLinkAtItsWrite(unittest.TestCase):
    """The synch's own write refused (_WriteRefused, a PermissionError) when
    the Link changes at its dispatch: traced, nothing synched — never an
    unhandled task exception."""

    def test_refused_and_traced(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        var = f"{tmp.name}/m.var"
        with open(var, "w") as f:
            f.write("".join(f"{k}\t1.000000\n" for k in gateway.TOOLSETTER_BASIS_KEYS))
        events = []
        stat = _ModeStat(linuxcnc.MODE_MDI)
        connect_fake(self, stat=stat, cmd=_ModeCmd(stat, "old", events))
        new_stat = _ModeStat(linuxcnc.MODE_MDI)
        real = gw_link._in_command_thread

        async def replaced_at_the_write(fn):
            swap_connection(FakeConnection(stat=new_stat, cmd=_ModeCmd(new_stat, "new", events)))
            return await real(fn)
        traced = []
        with mock.patch.object(gw_state, "_resolve_var_file_path", lambda: var), \
                mock.patch.object(gw_link, "_in_command_thread", replaced_at_the_write), \
                mock.patch.object(gateway._trace, "emit", lambda name, **kw: traced.append((name, kw))):
            asyncio.run(gw_preview._ts_read_back("prog.ngc", None, gw_link.current_link()))
        self.assertEqual(events, [])
        failed = [kw for name, kw in traced if name == "toolsetter.read_back_failed"]
        self.assertEqual([(kw["why"], kw["msg"]) for kw in failed], [("link", gw_link.LINK_CHANGED)])


class CachesFilledOnTheirOwnLink(unittest.TestCase):
    """A reconnect clears the session caches; a caller whose pinned Link it
    replaced reads no status afterwards (Fable's check of 211ecc45). What it
    computes then is its own fallback — never cached for the new Link."""

    def setUp(self):
        for name in ("machine_limits", "ini_config", "joint_jog", "kins_decl", "_nc_files_dir",
                     "coord_without_homing", "spindle_before_homing"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        gw_facts._session.machine_limits = None
        gw_facts._session.joint_jog = None
        gw_facts._session.ini_config = {"linear_units": "mm"}    # the INI read; the status is the question

    def reconnect(self, stat):
        """A reconnect through the real publish (it clears the caches in the
        same step) — restored with the test's connection."""
        return link_fixture.publish(stat)

    def test_an_old_poll_never_publishes_its_bounds_for_the_new_link(self):
        old_stat, new_stat = _ModeStat(linuxcnc.MODE_MANUAL), _ModeStat(linuxcnc.MODE_MANUAL)
        old_stat.axis_mask, old_stat.joints = 0b11111, 5
        new_stat.axis_mask, new_stat.joints = 0b111, 3
        connect_fake(self, stat=old_stat)
        gw_facts._session.ini_config = {"max_jog_velocity": 2.0}          # the old Link's INI

        def reconnect_and_a_new_reader():
            self.reconnect(new_stat)
            gw_facts._session.ini_config = {"max_jog_velocity": 100.0}    # a reader of the new Link has its INI
        old_stat.on_poll = reconnect_and_a_new_reader
        mine = gw_facts.get_machine_limits()                      # the old call: its own bounds
        self.assertEqual((mine.n_axes, mine.max_jog_velocity), (5, 2.0))
        self.assertIsNone(gw_facts._session.machine_limits, "the old call's bounds published for the new Link")
        now = gw_facts.get_machine_limits()
        self.assertEqual((now.n_axes, now.n_joints, now.max_jog_velocity), (3, 3, 100.0))

    def test_an_old_ini_read_never_publishes_its_kins_mode_commands_for_the_new_link(self):
        self.addCleanup(setattr, gw_facts._session, "kins_mode_commands", gw_facts._session.kins_mode_commands)
        gw_facts._session.kins_mode_commands = None
        conn = connect_fake(self)
        conn.stat.ini_filename = "/old.ini"
        new_stat = linuxcnc.stat()
        new_stat.ini_filename = "/new.ini"
        test = self
        traced = []

        class _Ini:
            def __init__(self, path):
                if path == "/old.ini" and gw_link._link is not None and current().stat is conn.stat:
                    test.reconnect(new_stat)               # replaced while the old INI is read

            def find(self, section, key):
                return None

            def findall(self, section, key):
                return []
        with mock.patch.object(gateway.linuxcnc, "ini", _Ini, create=True), \
                mock.patch.object(gw_facts, "kins_mode_commands", lambda remaps, source: {0: "M428"}), \
                mock.patch.object(gateway._trace, "emit", lambda name, **kw: traced.append((name, kw))):
            mine = gw_facts._kins_mode_commands()
        self.assertEqual(mine, {0: "M428"})               # the old read's own answer
        self.assertIsNone(gw_facts._session.kins_mode_commands, "the old INI's commands published for the new Link")
        self.assertIn(("lcnc.cache_store_refused", "kins_mode_commands"),
                      [(n, kw.get("cache")) for n, kw in traced], "a refused store is said")

    def test_an_old_ini_read_never_publishes_its_joint_jog_facts_for_the_new_link(self):
        conn = connect_fake(self)
        conn.stat.ini_filename, conn.stat.joints, conn.stat.axis_mask = "/old.ini", 3, 7
        new_stat = linuxcnc.stat()
        new_stat.ini_filename, new_stat.joints, new_stat.axis_mask = "/new.ini", 3, 7
        on = {("DISPLAY", "WEBUI_JOINT_JOG_BEFORE_HOMING"): "1", ("DISPLAY", "WEBUI_JOINT_AXES"): "X Y Z",
              ("JOINT_0", "MAX_VELOCITY"): "10", ("JOINT_1", "MAX_VELOCITY"): "10",
              ("JOINT_2", "MAX_VELOCITY"): "10"}
        test = self

        class _Ini:
            def __init__(self, path):
                self.values = on if path == "/old.ini" else {}
                if path == "/old.ini" and gw_link._link is not None and current().stat is conn.stat:
                    test.reconnect(new_stat)               # replaced while the old INI is read

            def find(self, section, key):
                return self.values.get((section, key))
        with mock.patch.object(gateway.linuxcnc, "ini", _Ini, create=True):
            mine = gw_facts._joint_jog_facts()
            self.assertTrue(mine["enabled"])               # the old read's own answer
            self.assertIsNone(gw_facts._session.joint_jog, "the old INI's facts published for the new Link")
            now = gw_facts._joint_jog_facts()
        self.assertFalse(now["enabled"], "the new INI switches the jog before homing off")
        self.assertIs(gw_facts._session.joint_jog, now)

    def test_the_payload_bounds_are_not_cached_by_a_pinned_out_caller(self):
        conn = connect_fake(self)
        conn.stat.axis_mask, conn.stat.joints = 7, 3
        with gw_link._pinned_link():
            swap_connection(FakeConnection(stat=conn.stat))   # the reconnect ...
            gw_facts._session.machine_limits = None                    # ... cleared the cache
            mine = gw_facts.get_machine_limits()
        self.assertIsNone(mine.n_axes)
        self.assertIsNone(gw_facts._session.machine_limits, "fallback bounds cached for the new Link")
        self.assertEqual(gw_facts.get_machine_limits().n_axes, 3)   # read on the new Link: cached
        self.assertIsNotNone(gw_facts._session.machine_limits)

    def test_the_joint_jog_facts_read_one_status(self):
        conn = connect_fake(self)
        conn.stat.ini_filename, conn.stat.joints, conn.stat.axis_mask = "/m.ini", 3, 7
        values = {("DISPLAY", "WEBUI_JOINT_JOG_BEFORE_HOMING"): "1", ("DISPLAY", "WEBUI_JOINT_AXES"): "X Y Z",
                  ("JOINT_0", "MAX_VELOCITY"): "10", ("JOINT_1", "MAX_VELOCITY"): "10",
                  ("JOINT_2", "MAX_VELOCITY"): "10"}

        class _Ini:
            def __init__(self, path):
                swap_connection(FakeConnection(stat=conn.stat))   # a reconnect while the INI is read

            def find(self, section, key):
                return values.get((section, key))
        with gw_link._pinned_link(), mock.patch.object(gateway.linuxcnc, "ini", _Ini, create=True):
            facts = gw_facts._joint_jog_facts()
        self.assertTrue(facts["enabled"], facts)
        self.assertEqual([(r["letter"], r["joint"]) for r in facts["axes"]], [("X", 0), ("Y", 1), ("Z", 2)])


class TheBootConnectAtImport(unittest.TestCase):
    """The gateway connects AT IMPORT when it finds an instance; the publish
    clears the session caches — every name it touches must exist by then
    (58010ecb declared the viewer's cache below the boot connect: the import-
    time connect failed with a NameError after publishing, Fable's check of
    fd1153fc). No test saw it: conftest hides the host's instance. This one
    imports the gateway in a fresh process with an instance of its own (the
    process itself) and a stub binding for the NML check's subprocess."""

    def test_the_boot_connect_publishes_and_succeeds(self):
        import os
        import subprocess
        import sys
        import tempfile
        here = os.path.dirname(os.path.abspath(gateway.__file__))
        with tempfile.TemporaryDirectory() as tmp:
            stub = os.path.join(tmp, "stub")
            os.makedirs(stub)
            with open(os.path.join(stub, "linuxcnc.py"), "w") as f:
                # what _nml_connectable's subprocess imports: a status that polls
                f.write("class stat:\n    def poll(self):\n        pass\n")
            code = (
                "import os\n"
                "import fake_linuxcnc\n"
                "fake_linuxcnc.install()\n"
                "import session_bind\n"
                "inst = session_bind.instance_for_pid(os.getpid())\n"
                "session_bind.discover_instance = lambda *a, **k: (inst, [inst])\n"
                "import linuxcnc\n"
                "import gw_instance\n"
                "gw_instance._start_writer = lambda _instance: linuxcnc.command()\n"
                "class Ini:\n"
                "    def __init__(self, path): pass\n"
                "    def find(self, s, k): return 'XYZ' if k == 'WEBUI_JOINT_AXES' else None\n"
                "    def findall(self, *a): return []\n"
                "linuxcnc.ini = Ini\n"
                "linuxcnc.stat.ini_filename, linuxcnc.stat.axis_mask, linuxcnc.stat.joints = '/x/m.ini', 7, 3\n"
                "import gateway\nimport gw_facts\nimport gw_instance\nimport gw_link\n"
                "print('MAP', [r['joint'] for r in (gw_facts._session.axis_joint_map or {'axes': []})['axes']])\n"
                "print('BOOT', gw_link._link is not None, gw_instance._lcnc_pid == os.getpid(), gw_instance._ever_connected)\n")
            env = dict(os.environ, PYTHONPATH=os.pathsep.join([stub, here]),
                       LCNC_LOG_DIR=os.path.join(tmp, "logs"), LCNC_NO_BINDING="1")
            r = subprocess.run([sys.executable, "-c", code], cwd=here, env=env,
                               capture_output=True, text=True, timeout=120)
        out = r.stdout + r.stderr
        self.assertNotIn("try_connect_lcnc FAILED", out, out[-2000:])
        self.assertIn("try_connect_lcnc OK", out, out[-2000:])
        self.assertIn("BOOT True True True", out, out[-2000:])
        self.assertIn("MAP [0, 1, 2]", out, "the Link brings its joint mapping, at the import too: " + out[-2000:])


class ConnectLifecycle(unittest.TestCase):
    """Codex R359 VM-I07: a failed pre-check revokes the Link it found; a
    connect that began before the bound instance ended never publishes after."""

    def setUp(self):
        from link_fixture import restore_after
        restore_after(self)
        for name in ("_instance_ended", "_bound_instance", "_hal_disconnect", "_request_process_shutdown",
                     "_nml_connectable"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        gw_instance._hal_disconnect = lambda: None
        gw_instance._request_process_shutdown = lambda reason: None

    def test_a_failed_precheck_revokes_the_link_it_found(self):
        connect_fake(self)
        gw_instance._nml_connectable = lambda: False
        self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertIsNone(gw_link._link)

    def test_an_instance_end_during_the_connect_publishes_nothing(self):
        connect_fake(self)
        gw_link._instance_ended = False
        gw_instance._bound_instance = (424242, 1)
        gw_instance._nml_connectable = lambda: True
        real_stat = gateway.linuxcnc.stat

        class _EndsDuringConnect(real_stat):
            def poll(self):
                gw_instance._on_instance_ended("test: the instance ended during the connect")
        with mock.patch.object(gateway.linuxcnc, "stat", _EndsDuringConnect), \
                mock.patch.object(gateway._session_bind, "instance_for_pid", lambda pid: (424242, 1)), \
                mock.patch.object(gw_instance, "_get_lcnc_pid", lambda: 424242):
            self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertTrue(gw_link._instance_ended)
        self.assertIsNone(gw_link._link)


class EveryChangeOfTheLinkForgetsWhatWasItsOwn(unittest.TestCase):
    """Published, revoked, its instance ended: the same step takes the Link and
    all that was read through it (_link_tells), while _link_lock is held."""

    def setUp(self):
        restore_after(self)
        for name in ("_instance_ended", "_shutdown_deadline", "_nc_files_dir", "_nc_files_ini", "_request_process_shutdown",
                     "_hal_disconnect", "_arm_shutdown_deadline"):
            self.addCleanup(setattr, link_fixture.home(name), name, getattr(link_fixture.home(name), name))
        self.addCleanup(gw_state._status_runtime.invalidate_var_file_path)
        gw_link._instance_ended = False
        gw_instance._hal_disconnect = lambda: None
        gw_instance._request_process_shutdown = lambda reason: None
        gw_instance._arm_shutdown_deadline = lambda: True
        self.ini = "/tmp/one-and-the-same.ini"
        stat = _ModeStat(linuxcnc.MODE_MANUAL)
        stat.ini_filename = self.ini
        self.old = link_fixture.publish(stat)
        self.fill()

    def fill(self):
        owner = gw_link.current_link()
        for name in gw_facts._session.ONE:
            self.assertTrue(gw_facts._keep(name, owner, {"read through": "the old one"}), name)
        gw_facts._session.keep_viewer_init("ini", {"x": 1})
        gw_facts._session.prove(3, {"a": 0.0})
        gw_facts._session.rows_are_there("row")
        gw_files._nc_files_dir = "/the/old/one"
        gw_state._status_runtime._var_file_path_cache = (self.ini, "/the/old/one.var")

    def kept(self):
        caches = gw_facts._session
        out = {name: value for name in caches.__slots__ if (value := getattr(caches, name))}
        paths = {"folder": gw_files._nc_files_dir, "parameter file": gw_state._status_runtime._var_file_path_cache[1]}
        return {**out, **{name: path for name, path in paths.items() if path}}

    def test_revoked_without_a_successor(self):
        self.assertGreater(len(self.kept()), 5)
        gw_link._revoke_link("test")
        self.assertIsNone(gw_link._link)
        self.assertEqual(self.kept(), {})
        # … and what the old Link's reader still brings is nobody's
        self.assertFalse(gw_facts._keep("ini_config", self.old, {"late": 1}))
        self.assertEqual(self.kept(), {})

    def test_another_link_of_the_same_ini_starts_with_its_own_joints_only(self):
        self.enterContext(mock.patch.object(gw_facts, "_read_joint_map", lambda *_a: {"axes": "the new one's"}))
        new = link_fixture.publish(self.old.status)
        self.assertIs(gw_link._link, new)
        # what is kept by a Link's number (the INI of a command, the coordinate
        # config, a side read) is no other Link's, one gone in between or not
        gw_link._revoke_link("test")
        third = link_fixture.publish(self.old.status)
        self.assertLess(self.old.seq, new.seq)
        self.assertLess(new.seq, third.seq)
        self.assertEqual(self.kept(), {"axis_joint_map": {"axes": "the new one's"}})
        self.assertFalse(gw_facts._keep("ini_config", self.old, {"late": 1}))

    def test_the_instance_ended(self):
        order = []
        gw_instance._arm_shutdown_deadline = lambda: order.append((gw_link._link is self.old, bool(self.kept())))
        gw_instance._on_instance_ended("test")
        self.assertEqual(order, [(True, True)], "the deadline before anything else")
        self.assertEqual((gw_link._link, self.kept()), (None, {}))
        self.assertIsNone(link_fixture.publish(self.old.status), "for good")
        self.assertEqual((gw_link._link, self.kept()), (None, {}), "a refused publish leaves nothing of its own")
        gw_instance._on_instance_ended("again")
        self.assertEqual(len(order), 1)

    def test_told_in_one_step_with_the_change(self):
        seen = []
        with mock.patch.object(gw_link, "_on_link_change", (lambda: seen.append((gw_link._link_lock.locked(), gw_link._link)),)):
            new = link_fixture.publish(self.old.status)
            gw_link._revoke_link("test")
            gw_instance._on_instance_ended("test")
        self.assertEqual(seen, [(True, new), (True, None), (True, None)])

    def test_who_is_told_is_fixed_before_the_first_connect(self):
        with self.assertRaises(RuntimeError):
            gw_link._link_tells(lambda: None)
        with mock.patch.object(gw_link, "_on_link_change", ()), self.assertRaises(RuntimeError):
            gw_link._link_tells(lambda: None)       # a Link was published already


class TheTestSessionHasNoHostConnection(unittest.TestCase):
    """CI on 999a8ca9: eight tests passed on the dev box because the gateway
    connected at import to the host's running sim (the fake binding, the
    real linuxcncsvr pid) — and failed where no LinuxCNC runs. Under pytest
    (conftest.py) the host's /proc yields no instance, so no test starts
    with a connection it did not install. Meaningful where a LinuxCNC runs
    on the host (the dev box's sim); trivially true elsewhere. Its NML is
    not reached either (_nml_connectable asks it through the REAL binding)."""

    def setUp(self):
        if not getattr(gateway.linuxcnc, "__lcnc_fake__", False):
            self.skipTest("needs the fake binding (run under pytest)")

    def test_no_connection_without_the_tests_own(self):
        self.assertIsNone(gw_link._link, "a Link no test installed — the gateway connected to the host?")

    def test_the_hosts_proc_yields_no_instance(self):
        import session_bind
        self.assertEqual(session_bind.discover_instance(), (None, []))
        with mock.patch.object(gw_instance, "_lcnc_pid", None):
            self.assertIsNone(gw_instance._get_lcnc_pid())

    def test_a_run_without_the_conftest_is_deaf_to_the_host_too(self):
        # a probe outside this folder, a plain unittest run: the fake's
        # install() alone isolates (2026-11-25: such a probe took the HAL
        # watchdog's gateway slot of a sim that was just starting)
        code = ("import fake_linuxcnc, session_bind\n"
                "fake_linuxcnc.install(); fake_linuxcnc.install()\n"
                "print(session_bind.discover_instance())\n")
        r = subprocess.run([sys.executable, "-B", "-c", code], cwd=os.path.dirname(os.path.abspath(__file__)),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "(None, [])"), r.stderr)

    def test_the_hosts_nml_never_answers(self):
        self.assertFalse(gw_instance._nml_connectable(), "the host's NML answered — a WS connect in a test would connect")
        self.assertFalse(gw_instance.try_connect_lcnc())
        self.assertIsNone(gw_link._link)


if __name__ == "__main__":
    unittest.main()


@pytest.mark.parametrize("found, seen", [(11, 12), (11, None), (None, None)])
def test_another_linuxcnc_asks_the_ini_for_its_tool_table(tmp_path, monkeypatch, found, seen):
    """The path is kept while LinuxCNC is the same, through a connection lost
    and made anew too; a changed INI counts once it is another one, or gone."""
    now = ["a.tbl"]
    for name in ("a.tbl", "b.tbl"):
        (tmp_path / name).write_text("")
    monkeypatch.setenv("LCNC_INI_FILE", str(tmp_path / "m.ini"))
    monkeypatch.setattr(gw_facts, "_ini_open", lambda _p: types.SimpleNamespace(find=lambda *_a: now[0]))
    gw_sources._forget_the_tool_table()
    assert gw_sources.get_tool_tbl_path() == str(tmp_path / "a.tbl")
    now[0] = "b.tbl"
    assert gw_sources.get_tool_tbl_path() == str(tmp_path / "a.tbl")
    gw_link._revoke_link("a test")
    assert gw_sources.get_tool_tbl_path() == str(tmp_path / "a.tbl")
    link_fixture.publish(_ModeStat(linuxcnc.MODE_MANUAL))
    assert gw_sources.get_tool_tbl_path() == str(tmp_path / "a.tbl")
    with link_fixture.replaced(_lcnc_pid=found, _hal_disconnect=lambda: None):
        assert gw_instance.check_lcnc_instance(seen)
    assert gw_sources.get_tool_tbl_path() == str(tmp_path / "b.tbl")
    link_fixture.swap_connection(None)


def test_what_the_gateway_keeps_of_a_connection_is_put_back_after_each_test():
    """What a change of the Link clears is what a test can leave to whichever
    file its process runs next (scripts/backend_pool.py shares the files out):
    conftest.py names every one of them."""
    import ast

    import conftest
    import session_caches
    assert gw_link._on_link_change == (gw_facts._session.clear, gw_files._forget_the_program_folder,
                                       gw_state._status_runtime.invalidate_var_file_path)
    assert gw_instance._instance_told.let_go is gw_sources._forget_the_tool_table
    for forgets in ("_forget_the_program_folder", "_forget_the_tool_table"):
        body = ast.parse(gateway_source.source_of(forgets)).body[0]
        named = {name for node in ast.walk(body) if isinstance(node, ast.Global) for name in node.names}
        assert named and named <= set(conftest.KEPT_PER_LINK), forgets
    # … and of the caches all, whatever a later one is called
    caches = session_caches.SessionCaches()
    back = conftest._session_as_found(caches)
    objects = {name: getattr(caches, name) for name in caches.__slots__ if name not in caches.ONE}
    for name in caches.ONE:
        caches.keep(name, 1)
    for kept in objects.values():
        kept.add("x") if isinstance(kept, set) else kept.update(x=1)
    back()
    assert {name: getattr(caches, name) for name in caches.ONE} == dict.fromkeys(caches.ONE)
    assert all(getattr(caches, name) is kept and not kept for name, kept in objects.items())
