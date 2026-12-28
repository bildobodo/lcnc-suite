"""A status picture is ONE connection's (3b-4, Codex R827 Q4): the connection
to LinuxCNC is replaced or lost at every point of a status cycle at which it
can — what goes out names the Link it was read from, and every field of it is
that one's."""
import contextlib
import itertools
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import link_fixture  # noqa: E402
import test_ws_command_worker as ws_worker  # noqa: E402
from link_fixture import FakeConnection, raw_status, swap_connection  # noqa: E402

#: fields of the status, each with one value per connection
MARKS = {"g5x_index": (1, 2), "tool_in_spindle": (4, 7), "feedrate": (0.5, 0.75), "motion_mode": (1, 3),
         "g5x_offset": ((1.0,) * 9, (2.0,) * 9), "joint_actual_position": ((11.0,) * 16, (22.0,) * 16),
         "enabled": (True, False), "estop": (False, True)}


class _Counted:
    """A status channel that says when a field is read — by the cycle."""

    def __init__(self, raw, on_read):
        self.__dict__.update(raw=raw, on_read=on_read)

    def __getattr__(self, name):
        if gw_facts._in_status_cycle():
            self.on_read(name)
        return getattr(self.raw, name)

    def __setattr__(self, name, value):
        setattr(self.raw, name, value)


def connection(which):
    stat = linuxcnc.stat()
    for name, values in MARKS.items():
        setattr(stat, name, values[which])
    stat.joints, stat.axis_mask, stat.interp_state = 3, 7, linuxcnc.INTERP_IDLE
    return FakeConnection(stat=stat)


def whose(status):
    """Which connection's values stand in the published status: a set."""
    out = set()
    for field, a, b in (("g5x_index", 1, 2), ("tool_number", 4, 7), ("enabled", True, False), ("estop", False, True)):
        value = getattr(status, field)
        out.add({a: 0, b: 1}.get(value, f"{field}={value}"))
    out.add({11.0: 0, 22.0: 1}.get((status.joint_pos or [None])[0], f"joint_pos={status.joint_pos}"))
    # the fixture's number and its offset are of one poll: neither connection
    # ever has the other's X in its own fixture — also not the picture after
    for row, foreign in ((0, 2.0), (1, 1.0)):
        if status.wcs_table[row]["x"] == foreign:
            out.add(f"{status.wcs_table[row]['name']} X{foreign:g}")
    return out


class TestOneLinkOnePicture(unittest.TestCase):
    @contextlib.contextmanager
    def running(self):
        """The app with a page; the publications it makes. Links by which
        connection they are over: self.over."""
        self.made, self.probed, self.over, real = [], [], {}, gateway._ws_fanout_mod.StatusPublication

        def publication(**k):
            self.made.append((k["link"], whose(k["status"]), [text for _kind, text in k["errors"]]))
            self.probed.append(dict(k["probe_updates"]))
            return real(**k)
        with ws_worker._Harness(), patch.object(gateway._ws_fanout_mod, "StatusPublication", publication), \
                patch.object(gw_instance, "check_lcnc_instance", lambda *_a: False), \
                patch.object(gw_instance, "try_connect_lcnc", lambda: False), \
                patch.object(gateway, "_poll_is_active", lambda *_a: True):
            self.swap(0)
            with ws_worker.TestClient(gateway.app) as client, client.websocket_connect("/ws") as self.page:
                self.more(3)
                yield

    def swap(self, which):
        swap_connection(connection(which))
        self.over[gw_link._link] = which
        return gw_link._link

    def until(self, true, seconds=4):
        """… with the page alive."""
        end = time.monotonic() + seconds
        while not true() and time.monotonic() < end:
            self.page.send_json({"cmd": "heartbeat"})
            ws_worker._until(true, 0.3)
        return true()

    def more(self, n):
        at = len(self.made)
        self.assertTrue(self.until(lambda: len(self.made) >= at + n), "the status goes on")

    def judged(self, gone, at):
        """Everything from `at` on: whole, and nothing of the Link that is gone."""
        for owner, values, _errs in self.made[at:]:
            self.assertEqual(values, {self.over[owner]}, "every field of one connection")
            self.assertIsNot(owner, gone, "nothing for the connection that is gone")

    def test_replaced_at_every_field_the_cycle_reads(self):
        """The n-th read of a poll finds the connection just replaced."""
        with self.running():
            for n in itertools.count(1):
                first, state, which = gw_link._link, {}, self.over[gw_link._link]

                def on_read(name, state=state, n=n, which=which):
                    if name == "poll":
                        state["left"], state["polls"] = n, state.get("polls", 0) + 1
                    elif state.get("left"):
                        state["left"] -= 1
                        if not state["left"] and "at" not in state:
                            state["at"] = len(self.made)
                            self.swap(1 - which)
                object.__setattr__(first, "status", _Counted(raw_status(first.status), on_read))
                self.assertTrue(self.until(lambda s=state: "at" in s or s.get("polls", 0) > 2, 3))
                if "at" not in state:
                    self.assertGreater(n, 30, "a poll reads more fields than that")
                    return
                with self.subTest(read=n):
                    self.more(2)
                    self.judged(first, state["at"])

    def test_replaced_while_the_messages_are_read(self):
        """… and what they said goes out all the same, once."""
        with self.running():
            first, real, told = gw_link._link, gateway._err_read, []

            async def read(src, wants):
                batch = await real(src, wants)
                if not told:
                    told.append(len(self.made))
                    self.swap(1)
                    batch = replace(batch, messages=[(11, "joint 0 following error")])
                return batch
            with patch.object(gateway, "_err_read", read):
                self.assertTrue(self.until(lambda: bool(told), 3))
                self.more(3)
            self.judged(first, told[0])
            self.assertEqual([text for m in self.made for text in m[2]], ["joint 0 following error"])

    def test_a_dropped_cycles_messages_go_out_with_the_next_picture(self):
        """Taken, then the connection replaced before the publication: errors
        and probe values join the next cycle's own, the newer value stands,
        each is told once and counted once — and the drop is on record."""
        def value(widget, number):
            return (13, f'EVAL[vcp.getWidget{{"{widget}"}}.setValue{{{number}}}]')
        said = [[(11, "first"), value("x_probed_width", 1), value("x_center_probed", 2)],
                [(11, "second"), value("x_probed_width", 3)]]
        with self.running():
            read, quiet, state = gateway._err_read, gw_state._quiet_step, {"cycle": 0}
            counted, dropped = gw_state._err_notes.total, []

            async def reading(src, wants):
                batch = await read(src, wants)
                if said:
                    state["cycle"] += 1
                    batch = replace(batch, messages=said.pop(0))
                return batch

            def step(st, queued):
                if state["cycle"] == 1 and "at" not in state:
                    state["at"] = len(self.made)
                    self.swap(1)
                    state["counted"] = gw_state._err_notes.total
                return quiet(st, queued)

            def emit(tag, **k):
                if tag == "poller.cycle_dropped":
                    dropped.append(k["at"])
            with patch.object(gateway, "_err_read", reading), patch.object(gw_state, "_quiet_step", step), \
                    patch.object(gateway._trace, "emit", emit):
                self.assertTrue(self.until(lambda: "at" in state and len(self.made) >= state["at"] + 3))
            at = state["at"]
            self.assertEqual([errs for _l, _v, errs in self.made[at:at + 3]], [["first", "second"], [], []])
            self.assertEqual(self.probed[at:at + 3], [{"x_width": 3.0, "x_center": 2.0}, {}, {}])
            self.assertEqual((state["counted"], gw_state._err_notes.total), (counted, counted + 2))
            self.assertEqual(dropped, ["publication"])

    def test_a_cycle_dropped_at_the_poll_is_on_record(self):
        with self.running():
            first, dropped, polls = gw_link._link, [], []

            def on_read(name):
                if name == "poll" and not polls:
                    polls.append(1)
                    self.swap(1)

            def emit(tag, **k):
                if tag == "poller.cycle_dropped":
                    dropped.append(k["at"])
            object.__setattr__(first, "status", _Counted(raw_status(first.status), on_read))
            with patch.object(gateway._trace, "emit", emit):
                self.assertTrue(self.until(lambda: bool(dropped)))
                self.more(2)
            self.assertEqual(dropped, ["poll"])

    def test_a_poll_keeps_nothing_for_a_connection_that_is_gone(self):
        """Its picture is dropped — and the row it would leave for the next
        one with it (Codex R835 MT-I337)."""
        kept = []
        stat = gw_link._link.status if gw_link._link is not None else None
        gw_link._store_polled(linuxcnc.stat(), lambda: kept.append("another's"))
        self.assertEqual(kept, [])
        if stat is None:
            swap_connection(connection(0))
            self.addCleanup(swap_connection, None)
            stat = gw_link._link.status
        gw_link._store_polled(stat, lambda: kept.append("its own"))
        self.assertEqual(kept, ["its own"])

    def test_a_poll_reads_all_of_its_own_connection(self):
        """Replaced at the poll itself: every field is still the polled one's,
        the derived ones too, and its fixture row is not kept."""
        self.addCleanup(swap_connection, None)
        first, second = connection(0), connection(1)
        ones, others = ({"speed": 0.0, "direction": 0, "brake": 0, "override": o, "override_enabled": e} for o, e in ((0.5, True), (0.9, False)))
        for conn, joints, spindle in ((first, 3, ones), (second, 5, others)):
            conn.stat.homed, conn.stat.joints, conn.stat.spindle = (1, 1, 1) + (0,) * 13, joints, (spindle,)
        swap_connection(first)

        def on_read(name):
            if name == "poll":
                swap_connection(second)
                gw_state._status_runtime.wcs_cache[0]["x"] = -9.0
        polled = gw_link._link
        object.__setattr__(polled, "status", _Counted(raw_status(polled.status), on_read))
        with patch.object(gw_facts, "_in_status_cycle", lambda: True):
            status = gateway.poll_status()
        self.assertIsNot(gw_link._link, polled, "the case")
        self.assertEqual((status.g5x_index, status.tool_number, status.enabled, status.estop, status.joint_pos[0]),
                         (1, 4, True, False, 11.0))
        self.assertEqual((status.homed, status.spindle_override, status.spindle_override_enabled), (True, 0.5, True))
        self.assertEqual(gw_state._status_runtime.wcs_cache[0]["x"], -9.0, "the next connection's row stands")

    def test_replaced_or_lost_in_a_later_part(self):
        with self.running():
            for part in ("_comp_ask_step", "_surface_step", "_preview_step", "_reserved_fixture_heal_tick", "_quiet_step"):
                for lost in (False, True):
                    first, real, told = gw_link._link, getattr(link_fixture.home(part), part), []
                    which = self.over[first]

                    def step(*a, real=real, told=told, lost=lost, which=which, **k):
                        if not told:
                            told.append(len(self.made))
                            if lost:
                                swap_connection(None)
                            else:
                                self.swap(1 - which)
                        return real(*a, **k)
                    with self.subTest(part=part, lost=lost), patch.object(link_fixture.home(part), part, step):
                        self.assertTrue(self.until(lambda t=told: bool(t), 3))
                        if lost:
                            self.swap(1 - which)
                        self.more(2)
                        self.judged(first, told[0])


if __name__ == "__main__":
    unittest.main()
