"""The status cycle goes on without a part that fails, and says when it does
not go on (status truth stage 3, G1): each side part's fault is named and ends
the part; only a poll LinuxCNC does not answer speaks against the connection;
a cycle that publishes nothing for 5 s is said by a task of its own."""
import asyncio
import contextlib
import json
import re
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import msgspec

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import cycle_parts  # noqa: E402
import side_read  # noqa: E402
import bulk_pipeline  # noqa: E402
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import gw_scan  # noqa: E402
import gateway_source  # noqa: E402
import status_runtime  # noqa: E402
import test_ws_command_worker as ws_worker  # noqa: E402
from err_client import Batch  # noqa: E402
import link_fixture  # noqa: E402
from link_fixture import connect_fake  # noqa: E402


@contextlib.contextmanager
def _traced():
    """What the trace says meanwhile: (tag, its fields)."""
    said = []
    real, real_tb = cycle_parts._trace.emit, cycle_parts._trace.emit_exc_tb
    with patch.object(gateway._trace, "emit", lambda tag, *a, **k: (said.append((tag, k)), real(tag, *a, **k))), \
            patch.object(cycle_parts._trace, "emit_exc_tb",
                         lambda tag, e, *a, **k: (said.append((tag, k)), real_tb(tag, e, *a, **k))), \
            patch.object(gateway._PARTS, "_said", {}):
        yield said


def _boom(*_a, **_k):
    raise ValueError("part broken")


#: every part of the cycle: its name in the trace, and what breaks it
PARTS = [
    ("macro folder", "_check_macro_folder", _boom),
    ("spindle record", "_rfl_spindle_tick", _boom),
    ("messages", "_take_messages", _boom),
    ("compensation question", "_comp_ask_step", _boom),
    ("calibration record", "_cal_migrate_step", _boom),
    ("start record", "_coord_instance_step", _boom),
    ("surface data", "_surface_step", _boom),
    ("compensation data", "_comp_grid_step", _boom),
    ("idle edge", "_dd_idle_edge", _boom),
    ("preview", "_preview_step", _boom),
    ("preview", "_preview_wait_tick", _boom),
    ("fixture restore", "_reserved_fixture_heal_tick", _boom),
    ("console line", "_tick_outlier_print", _boom),
    ("quiet send", "_quiet_step", _boom),
    ("poll rate", "_poll_is_active", _boom),
]


class TestAPartThatFails(unittest.TestCase):

    def test_the_status_goes_out_without_it(self):
        """Over the app: the part throws in EVERY cycle; the publication goes on,
        its status is the machine's, the trace names the part."""
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            owner = gw_link.current_link()
            for name, fn, broken in PARTS:
                with self.subTest(part=name, by=fn), _traced() as said, patch.object(link_fixture.home(fn), fn, broken), \
                        patch.object(gw_state, "_ADAPTIVE_POLL_ENABLED", True):
                    ws.send_json({"cmd": "heartbeat"})      # (a page that says nothing is closed)
                    at = gw_state._published.gen
                    self.assertTrue(ws_worker._until(lambda at=at: gw_state._published.gen >= at + 7), "no publication")
                    self.assertIn(name, [k.get("part") for tag, k in said if tag == "poller.part_failed"])
                    self.assertFalse([t for t, _k in said if t == "poller.cycle_failed"], said)
                    self.assertIs(gw_link.current_link(), owner)
                    self.assertIsNotNone(gw_state._published.status)

    def test_every_part_in_the_source_has_its_row(self):
        src = gateway_source.source_of("_status_poller")
        named = set(re.findall(r'_PARTS\.(?:part|failed)\("([^"]+)"', src))
        self.assertEqual(named, {name for name, _f, _b in PARTS})

    def test_a_quiet_decision_that_failed_is_never_quiet(self):
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            with patch.object(gw_state, "_quiet_step", _boom), patch.object(gw_state, "_ADAPTIVE_POLL_ENABLED", True):
                at = gw_state._published.gen
                self.assertTrue(ws_worker._until(lambda: gw_state._published.gen >= at + 3))
                self.assertFalse(gw_state._published.p1_quiet)
                self.assertEqual(gw_state._published.quiet_reason, "decision_failed")

    def test_it_says_so_every_10_s_with_the_count(self):
        now, said = [100.0], []
        parts = cycle_parts.CycleParts(clock=lambda: now[0])
        with patch.object(cycle_parts._trace, "emit_exc_tb", lambda tag, e, **k: said.append((k["part"], k["unsaid"]))):
            for _ in range(5):
                with parts.part("a"):
                    raise ValueError("x")
            with parts.part("a"):
                raise KeyError("another fault of the same part")
            now[0] += 10.0
            with parts.part("a"):
                raise ValueError("x")
        self.assertEqual(said, [("a", 0), ("a", 0), ("a", 4)])

    def test_a_cancel_is_no_fault_of_the_part(self):
        with self.assertRaises(asyncio.CancelledError), cycle_parts.CycleParts().part("a"):
            raise asyncio.CancelledError


class TestTheMessages(unittest.TestCase):

    def test_a_batch_no_one_could_sort_is_given_up_not_proven(self):
        given_up = []

        async def read(_src, _drain):
            gw_state._err_notes.failed.clear()
            return Batch([(11, "x")])
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            with patch.object(gateway, "_err_read", read), patch.object(gateway, "_take_messages", _boom), \
                    patch.object(gateway, "_err_abandon", lambda _s, _b, why: given_up.append(why)):
                self.assertTrue(ws_worker._until(lambda: given_up))
        self.assertIn("message center failed", given_up[0])


class TestTheSurfaceData(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.b = bulk_pipeline.BulkPipeline(get_stat=lambda: None, get_machine_units=lambda: "mm",
                                            build_wcs_rotation_patches=dict)
        for name, value in dict(surface_pending=["old"], surface_bytes=b"old", surface_version=3,
                                surface_initialized=False, caches_ini=None, grid_pending=["g"], grid_bytes=b"g",
                                grid_version=5, grid_initialized=True, last_comp_hal_ver=1,
                                read_probe_results_file=lambda _ini: [object()],
                                read_comp_grid_file=lambda _ini: {"z": object()}).items():
            self.assertTrue(hasattr(self.b, name), name)
            setattr(self.b, name, value)
        p = patch.object(gw_state, "_bulk", self.b)
        p.start()
        self.addCleanup(p.stop)

    async def test_a_part_that_failed_leaves_no_mark_that_reads_as_done(self):
        """What cannot be encoded (a bare object) is published by no half."""
        with patch.object(gw_link, "_stat_now", lambda: SimpleNamespace(ini_filename="/m.ini")):
            with _traced() as said:
                gateway._surface_step()
                gateway._comp_grid_step(SimpleNamespace(comp_grid_version=2))
        self.assertEqual([k["read"] for t, k in said if t == "side_read.failed"], ["surface points", "compensation grid"])
        self.assertEqual((self.b.surface_pending, self.b.surface_bytes, self.b.surface_version), (["old"], b"old", 3))
        self.assertFalse(self.b.surface_initialized)
        self.assertEqual((self.b.grid_pending, self.b.grid_bytes, self.b.grid_version), (["g"], b"g", 5))
        self.assertEqual(self.b.last_comp_hal_ver, 1, "the new grid is still owed")

    async def test_another_ini_voids_what_the_first_one_showed(self):
        self.b.read_probe_results_file = lambda _ini: []
        with patch.object(gw_link, "_stat_now", lambda: SimpleNamespace(ini_filename="/a.ini")):
            gateway._surface_step()
        self.assertEqual((self.b.caches_ini, self.b.grid_bytes, self.b.grid_version), ("/a.ini", b"g", 5))
        with patch.object(gw_link, "_stat_now", lambda: SimpleNamespace(ini_filename="/b.ini")):
            gateway._surface_step()
        self.assertEqual((self.b.caches_ini, self.b.grid_bytes, self.b.grid_version), ("/b.ini", None, 6))
        self.assertIsNone(self.b.grid_pending)

    async def test_the_other_inis_scan_is_shown_in_the_same_step(self):
        """First what the old one showed is void, then its file is read."""
        self.b.read_probe_results_file = lambda ini: [[1.0, 2.0, 3.0]] if ini == "/b.ini" else []
        for ini in ("/a.ini", "/b.ini"):
            with patch.object(gw_link, "_stat_now", lambda ini=ini: SimpleNamespace(ini_filename=ini)):
                gateway._surface_step()
        self.assertEqual((self.b.surface_pending, self.b.surface_version, self.b.surface_initialized), ([[1.0, 2.0, 3.0]], 5, True))

    async def test_the_compensation_hears_of_the_scan_all_the_same(self):
        asked = []
        self.b.surface_initialized = True

        async def request(*a, **k):
            asked.append(k.get("pin"))
        with patch.object(gw_state, "_reader_request", request), patch.object(gw_state, "_write_refusal", lambda *_a: None):
            scans = gw_scan._surface_scans
            gw_scan._surface_scan_ended()
            await asyncio.gather(*[t for t in gw_state._bg_tasks if t.get_coro().__name__ == "_comp_reload"])
        self.assertEqual(asked, ["compensation.reload-req"])
        self.assertEqual((gw_scan._surface_scans, self.b.surface_initialized), (scans + 1, False), "its file is read anew")


class TestThePollItself(unittest.TestCase):

    def test_only_an_unanswered_poll_is_a_poll_that_failed(self):
        connect_fake(self)
        run = gw_state._status_runtime
        stat = run._get_stat()
        self.assertIsNotNone(stat)
        with patch.object(run, "_get_stat", lambda: SimpleNamespace(poll=_boom)), \
                self.assertRaises(status_runtime.PollFailed):
            run.poll_status()
        with patch.object(run, "_get_stat", lambda: None), self.assertRaises(status_runtime.PollFailed):
            run.poll_status()
        for what in ("on_poll", "_wcs_from_file"):
            with self.subTest(what), _traced() as said, patch.object(run, "_get_stat", lambda: stat), \
                    patch.object(run, what, _boom):
                self.assertIsNotNone(run.poll_status())
                self.assertIn("poller.part_failed", [t for t, _k in said])

    def test_a_fault_of_the_gateway_leaves_the_connection(self):
        """The core throws in every cycle: nothing is published — and the
        connection, and with it every stop, stays (it was revoked after five)."""
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            owner = gw_link.current_link()
            with _traced() as said, patch.object(gateway, "_sl_tick", _boom), \
                    patch.object(gateway, "_STATUS_STOPPED_S", 0.6):
                time.sleep(0.1)
                at = gw_state._published.gen
                frame = {}
                deadline = time.monotonic() + 8
                while frame.get("type") != "status_stopped" and time.monotonic() < deadline:
                    raw = ws.receive()
                    frame = msgspec.msgpack.decode(raw["bytes"]) if raw.get("bytes") else json.loads(raw["text"])
                self.assertGreater(frame.pop("at"), gw_state._published.trip_basis["t_pub"])
                self.assertEqual(frame, {"type": "status_stopped", "part": "poll_and_serialize",
                                         "why": "ValueError: part broken"})
                self.assertEqual(gw_state._published.gen, at)
                self.assertIs(gw_link.current_link(), owner)
                self.assertIn("poller.cycle_failed", [t for t, _k in said])
            self.assertTrue(ws_worker._until(lambda: gw_state._published.gen > at), "it goes on by itself")
            self.assertIsNone(gateway._cycle_fault)

    def test_an_abandoned_cycle_leaves_the_next_one_nothing(self):
        """A consumer failed and the cycle broke before its settle: the batch
        was given up with it, and the next cycle's messages are its own."""
        settle, seen, broken = gateway._err_settle, [], []

        def once(*a):
            if not broken:
                gw_state._err_notes.consumer_failed("coordinates")
                broken.append(list(gw_state._err_notes.failed))
                raise ValueError("before anything was settled")
            seen.append(list(gw_state._err_notes.failed))
            return settle(*a)
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            with patch.object(gateway, "_err_settle", once):
                self.assertTrue(ws_worker._until(lambda: seen))
        self.assertEqual((broken, seen[0]), ([["coordinates"]], []))

    def test_five_unanswered_polls_end_the_connection(self):
        def unanswered():
            raise status_runtime.PollFailed("no answer")
        revoked = []
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            with patch.object(gw_link, "_revoke_link", revoked.append), \
                    patch.object(gateway, "_poll_and_serialize", unanswered):
                self.assertTrue(ws_worker._until(lambda: revoked))
        self.assertIn("5 status polls failed", revoked[0])

    def test_a_fault_after_the_poll_is_an_answered_poll(self):
        """Neither alone in every cycle nor between unanswered ones: the five
        are five in a row (Codex R810)."""
        for name, row in (("always", ["answered"]), ("between", ["not"] * 4 + ["answered"])):
            with self.subTest(name), ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, \
                    client.websocket_connect("/ws"):
                self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
                revoked, n = [], [0]

                def poll(row=row, n=n):
                    n[0] += 1
                    if row[(n[0] - 1) % len(row)] == "not":
                        raise status_runtime.PollFailed("no answer")
                    raise ValueError("what is read cannot be made a status")
                with patch.object(gw_link, "_revoke_link", revoked.append), \
                        patch.object(gateway, "_poll_and_serialize", poll):
                    self.assertTrue(ws_worker._until(lambda n=n: n[0] >= 15))
                self.assertEqual(revoked, [])

    def test_a_fault_before_the_poll_says_nothing_about_the_last_one(self):
        """The instance check breaks after each unanswered poll: named as the
        connection's, and the five in a row still end it (Fable, stage 3)."""
        def unanswered():
            raise status_runtime.PollFailed("no answer")
        turns, revoked = [0], []

        def every_other(*_a):
            turns[0] += 1
            if turns[0] % 2:
                raise ValueError("part broken")
            return False
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))
            with _traced() as said, patch.object(gw_link, "_revoke_link", revoked.append), \
                    patch.object(gw_instance, "_instance_look", SimpleNamespace(
                        ask=lambda _key: side_read.Answer(True, 1))), \
                    patch.object(gw_instance, "check_lcnc_instance", every_other), \
                    patch.object(gateway, "_poll_and_serialize", unanswered):
                self.assertTrue(ws_worker._until(lambda: revoked))
        self.assertIn("5 status polls failed", revoked[0])
        self.assertIn("connection", [k.get("part") for t, k in said if t == "poller.cycle_failed"])

    def test_a_poller_that_ended_is_started_again(self):
        with ws_worker._Harness(), ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws"):
            self.assertTrue(ws_worker._until(lambda: gw_state._published is not None))

            class Ended(BaseException):
                pass

            def end(*_a):
                raise Ended
            with _traced() as said:
                with patch.object(gateway, "_sl_tick", end):
                    self.assertTrue(ws_worker._until(lambda: gw_facts._status_poller_task.done()))
                at = gw_state._published.gen
                self.assertTrue(ws_worker._until(lambda: gw_state._published.gen > at))
                self.assertIn("poller.ended", [t for t, _k in said])


class TestTheWatch(unittest.TestCase):

    def setUp(self):
        self.link, self.sent = object(), []
        self.clients = {1: self.page()}
        for name, val in (("_clients", self.clients), ("current_link", lambda: self.link),
                          ("_status_awaited", (None, 0.0)), ("_status_stands", None), ("_cycle_fault", None),
                          ("_cycle_phase", "read_errors"), ("_published", None),
                          ("_client_reply", lambda c, f: self.sent.append((c, f)))):
            p = patch.object(link_fixture.home(name), name, val)
            p.start()
            self.addCleanup(p.stop)

    def page(self):
        return SimpleNamespace(ip="10.0.0.1", status_stopped_said=None)

    def published(self, at, link=None):
        gw_state._published = SimpleNamespace(link=link or self.link, trip_basis={"t_pub": at})

    def look(self, *times):
        for t in times:
            gateway._watch_status(t)
        n, self.sent[:] = [f for _c, f in self.sent], []
        return n

    def test_two_looks_at_the_same_standstill_say_it_once_to_each_page(self):
        self.look(100.0)
        self.published(100.0)
        self.assertEqual(self.look(104.9), [])
        self.assertEqual(self.look(105.0), [], "one look: a pause of the process looks the same")
        self.assertEqual(self.look(105.5), [{"type": "status_stopped", "at": 105.5, "part": "read_errors", "why": "no answer"}])
        self.assertEqual(self.look(106.0, 200.0), [])
        self.clients[2] = self.page()
        self.assertEqual(len(self.look(201.0)), 1, "the page that came meanwhile")
        self.published(202.0)
        self.assertEqual(self.look(203.0, 206.0), [])
        self.assertEqual(self.look(207.0), [], "another standstill has its own two looks")
        self.assertEqual(len(self.look(207.5)), 2)

    def test_a_publication_between_two_looks_begins_anew(self):
        self.look(100.0)
        self.published(100.0)
        self.assertEqual(self.look(106.0), [])
        self.published(106.1)
        self.assertEqual(self.look(106.5, 111.0), [])

    def test_a_connection_that_never_published_is_awaited_from_its_begin(self):
        self.look(100.0)
        self.published(104.0, link=object())      # another connection's proves nothing of this one
        self.assertEqual(self.look(104.9), [])
        self.assertEqual(len(self.look(105.1, 105.6)), 1)

    def test_a_connection_that_replaced_another_has_its_own_5_s(self):
        self.look(100.0)
        self.link = object()
        self.assertEqual(self.look(104.0, 105.1, 108.9), [])
        self.assertEqual(len(self.look(109.0, 109.5)), 1)

    def test_without_a_page_or_a_connection_nothing_is_awaited(self):
        self.look(100.0)
        self.link = None
        self.assertEqual(self.look(110.0, 116.0, 117.0), [], "each page is told of the lost connection as ever")
        self.link = object()
        page = dict(self.clients)
        self.clients.clear()
        self.assertEqual(self.look(118.0, 124.0, 125.0), [])
        self.clients.update(page)
        self.assertEqual(self.look(126.0, 130.9), [], "with the page its own 5 s begin")


if __name__ == "__main__":
    unittest.main()
