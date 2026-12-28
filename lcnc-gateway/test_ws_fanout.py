"""Unit tests for ws_fanout (M3) — envelope matrix, diff, send policy.

The WebSocket is stubbed (record / hang / raise); no gateway import.
"""
import asyncio
import types
import unittest
from unittest import mock

import msgspec

import ws_fanout
from ws_fanout import ClientState, WsFanout, build_status_envelope, diff_status_data


def _noop_phase(name: str) -> None:
    pass


class TestBuildStatusEnvelope(unittest.TestCase):
    BASE = dict(status_data={"estop": False}, errors=[], clients_list=[], armed=True)

    def test_minimal_has_no_optional_sections(self):
        msg = build_status_envelope(**self.BASE)
        self.assertEqual(
            set(msg), {"type", "data", "errors", "clients", "armed"})
        self.assertEqual(msg["type"], "status")
        self.assertTrue(msg["armed"])

    def test_vis_epoch_attached_only_when_the_recording_qualifies(self):
        # plan checks v3 §2.1: absent = a frame the page's start admission
        # never opens on; 0 is an epoch
        self.assertNotIn("vis_epoch", build_status_envelope(**self.BASE))
        self.assertEqual(build_status_envelope(**self.BASE, vis_epoch=0)["vis_epoch"], 0)

    def test_safety_trip_acked_attached_only_when_present(self):
        ack = {"id": "0a1b2c3d-1"}
        self.assertIs(build_status_envelope(**self.BASE, safety_trip_acked=ack)["safety_trip_acked"], ack)
        self.assertNotIn("safety_trip_acked", build_status_envelope(**self.BASE))

    def test_safety_trip_attached_only_when_present(self):
        trip = {"ts_ns": 123, "reason": "hb"}
        msg = build_status_envelope(**self.BASE, safety_trip=trip)
        self.assertIs(msg["safety_trip"], trip)
        self.assertNotIn("safety_trip", build_status_envelope(**self.BASE))

    def test_reader_stale_flag(self):
        self.assertTrue(
            build_status_envelope(**self.BASE, reader_stale=True)["reader_stale"])

    def test_preview_table_stale_rides_only_while_marked(self):
        mark = {"reason": "table_mtime", "why": "unsupported"}
        self.assertEqual(build_status_envelope(**self.BASE, preview_table_stale=mark)["preview_table_stale"], mark)
        self.assertNotIn("preview_table_stale", build_status_envelope(**self.BASE))

    def test_preview_origin_and_run_basis_ride_while_present(self):
        # plan „Prüfung im Lauf“ 1a/1b: a client connecting late has both
        origin = {"version": 3, "for_run": None}
        rb = {"run_id": 2, "state": "sent"}
        msg = build_status_envelope(**self.BASE, preview_origin=origin, run_basis=rb)
        self.assertEqual(msg["preview_origin"], origin)
        self.assertEqual(msg["run_basis"], rb)
        msg = build_status_envelope(**self.BASE)
        self.assertNotIn("preview_origin", msg)
        self.assertNotIn("run_basis", msg)

    def test_preview_refresh_rides_only_while_a_parse_runs(self):
        pr = {"reason": "drift", "file": "a.ngc", "expected_ms": 1234,
              "started_ms": 1, "queued": False, "superseded": 0}
        self.assertEqual(build_status_envelope(**self.BASE, preview_refresh=pr)["preview_refresh"], pr)
        self.assertNotIn("preview_refresh", build_status_envelope(**self.BASE))
        self.assertNotIn(
            "reader_stale", build_status_envelope(**self.BASE, reader_stale=False))

    def test_safety_chain_reason_attached_only_when_present(self):
        msg = build_status_envelope(**self.BASE, safety_chain="watchdog down")
        self.assertEqual(msg["safety_chain_incomplete"], "watchdog down")
        self.assertNotIn(
            "safety_chain_incomplete",
            build_status_envelope(**self.BASE, safety_chain=None))

    def test_an_open_spindle_is_attached_only_while_it_is_open(self):
        open_ = {"direction": 1, "speed": 1000}
        self.assertIs(build_status_envelope(**self.BASE, rfl_spindle_open=open_)["rfl_spindle_open"], open_)
        self.assertNotIn("rfl_spindle_open", build_status_envelope(**self.BASE, rfl_spindle_open=None))

    def test_config_warning_and_rfl(self):
        warn = {"reason": "units", "units": True}
        rfl = {"phase": "measuring"}
        msg = build_status_envelope(**self.BASE, config_warning=warn, rfl_status=rfl)
        self.assertIs(msg["config_warning"], warn)
        self.assertIs(msg["rfl_status"], rfl)

    def test_empty_probe_results_omitted(self):
        self.assertNotIn(
            "probe_results", build_status_envelope(**self.BASE, probe_results={}))
        msg = build_status_envelope(**self.BASE, probe_results={"z_minus": -1.5})
        self.assertEqual(msg["probe_results"], {"z_minus": -1.5})


class TestDiffStatusData(unittest.TestCase):
    def test_changed_and_added_keys_only(self):
        last = {"a": 1, "b": [1, 2], "c": "x"}
        cur = {"a": 2, "b": [1, 2], "c": "x", "d": True}
        self.assertEqual(diff_status_data(last, cur), {"a": 2, "d": True})

    def test_changed_list_included_whole(self):
        diff = diff_status_data({"pos": [1.0, 2.0]}, {"pos": [1.0, 2.5]})
        self.assertEqual(diff, {"pos": [1.0, 2.5]})

    def test_identical_yields_empty(self):
        self.assertEqual(diff_status_data({"a": 1}, {"a": 1}), {})


class _StubWs:
    """Scriptable WebSocket stand-in: record sends, optionally hang or raise."""

    def __init__(self, mode="ok"):
        self.mode = mode
        self.sent = []
        self.closed = asyncio.Event()
        self.client = types.SimpleNamespace(host="10.0.0.7", port=4242)

    async def send_bytes(self, data):
        if self.mode == "hang":
            await asyncio.sleep(ws_fanout.WS_SEND_TIMEOUT_S + 0.15)
        elif self.mode == "raise":
            raise RuntimeError("WS closed")
        self.sent.append(data)

    async def send_text(self, data):
        await self.send_bytes(data)

    async def close(self, code=1000, reason=None):
        self.closed.set()


class TestWsSendMeasured(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fan = WsFanout(set_phase=_noop_phase)

    async def test_roundtrip_and_measurement(self):
        ws = _StubWs()
        obj = {"type": "status", "armed": True, "data": {"x": 1.5}}
        encode_ms, nbytes = await self.fan.ws_send_measured(ws, obj)
        self.assertEqual(len(ws.sent), 1)
        self.assertEqual(nbytes, len(ws.sent[0]))
        self.assertGreaterEqual(encode_ms, 0.0)
        # default wire format is msgpack — frame must decode back to the object
        self.assertEqual(msgspec.msgpack.decode(ws.sent[0]), obj)

    async def test_slow_client_dropped(self):
        ws = _StubWs(mode="hang")
        encode_ms, nbytes = await self.fan.ws_send_measured(ws, {"type": "status"})
        self.assertEqual(nbytes, 0)          # timed out → nothing counted
        self.assertEqual(ws.sent, [])
        # close is fire-and-forget — wait for the scheduled task
        await asyncio.wait_for(ws.closed.wait(), timeout=1.0)

    async def test_disconnected_mid_send_returns_zero(self):
        ws = _StubWs(mode="raise")
        encode_ms, nbytes = await self.fan.ws_send_measured(ws, {"type": "status"})
        self.assertEqual(nbytes, 0)
        self.assertFalse(ws.closed.is_set())  # RuntimeError path doesn't force-close

    async def test_ws_send_json_shim(self):
        ws = _StubWs()
        await self.fan.ws_send_json(ws, {"type": "pong"})
        self.assertEqual(msgspec.msgpack.decode(ws.sent[0]), {"type": "pong"})


class TestHiddenFlagAndRegistry(unittest.TestCase):
    def test_hidden_flag_by_ws_identity(self):
        fan = WsFanout(set_phase=_noop_phase)
        ws_a, ws_b = _StubWs(), _StubWs()
        fan.clients[1] = ClientState(ip="a", ws=ws_a, hidden=True)
        fan.clients[2] = ClientState(ip="b", ws=ws_b, hidden=False)
        self.assertTrue(fan.ws_hidden_flag(ws_a))
        self.assertFalse(fan.ws_hidden_flag(ws_b))
        self.assertFalse(fan.ws_hidden_flag(_StubWs()))  # unknown ws

    def test_client_state_defaults(self):
        c = ClientState(ip="x", ws=None)
        self.assertFalse(c.armed)
        self.assertFalse(c.viewer_init_sent)
        self.assertEqual(c.probe_results, {})
        self.assertEqual(c.hb_ring.maxlen, 12)
        # separate instances must not share the mutable defaults
        c2 = ClientState(ip="y", ws=None)
        c.probe_results["k"] = 1
        self.assertEqual(c2.probe_results, {})


class TestTheTicksCost(unittest.TestCase):
    """What the [STATUS] outlier line reads of the tick before."""

    def setUp(self):
        self.fan = WsFanout(set_phase=_noop_phase)
        for n in (1, 2):
            self.fan.join(n, ClientState(ip="x", ws=None))
        self.fan.tick_begins(7)

    def of(self, *names):
        return tuple(self.fan.tick_stats[n] for n in names)

    def test_sends_add_up_and_the_worst_stays(self):
        self.fan.tick_sent(7, 1.0, 5.0, 100, False)
        self.fan.tick_sent(7, 2.0, 3.0, 40, True)
        self.assertEqual(self.of("done", "encode_sum", "send_sum", "send_max", "bytes_sum", "bytes_max", "tool_meta_count"),
                         (2, 3.0, 8.0, 5.0, 140, 100, 1))

    def test_a_skipped_client_is_done_with_the_tick(self):
        self.fan.tick_skipped(7)
        self.assertEqual(self.of("done", "skipped", "bytes_sum"), (1, 1, 0))

    def test_another_ticks_client_counts_for_nothing(self):
        before = dict(self.fan.tick_stats)
        self.fan.tick_sent(6, 1.0, 5.0, 100, True)
        self.fan.tick_skipped(6)
        self.assertEqual(self.fan.tick_stats, before)

    def test_a_new_tick_counts_anew_in_the_same_object(self):
        stats = self.fan.tick_stats
        self.fan.tick_sent(7, 1.0, 5.0, 100, True)
        self.fan.clients[2].hidden = True      # skips the send loop on purpose
        self.fan.tick_begins(8)
        self.assertIs(self.fan.tick_stats, stats)
        self.assertEqual(self.of("gen", "expected", "done", "send_max", "bytes_max", "tool_meta_count", "skipped"), (8, 1, 0, 0.0, 0, 0, 0))

    def test_the_ticks_time_starts_before_its_clients_are_counted(self):
        """Codex R864: the outlier line's wall time holds the count too."""
        now = [100.0]

        class Slow(dict):
            def values(self):
                now[0] += 2.0
                return super().values()
        self.fan.clients = Slow(self.fan.clients)
        with mock.patch.object(ws_fanout.time, "monotonic", lambda: now[0]):
            self.fan.tick_begins(9)
        self.assertEqual(self.of("tick_start", "expected"), (100.0, 2))

    def test_who_joins_is_in_the_registry_until_it_leaves(self):
        self.fan.clients.clear()
        c, registry = ClientState(ip="x", ws=None), self.fan.clients
        self.assertIs(self.fan.join(3, c), c)
        self.assertEqual(registry, {3: c})
        self.assertIs(self.fan.leave(3), c)
        self.assertIsNone(self.fan.leave(3))
        self.assertEqual(registry, {})


if __name__ == "__main__":
    unittest.main()
