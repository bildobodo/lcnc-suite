"""Device profiles over the real WebSocket path (settings split, operator
2026-11-07, plan Codex R335–R337; M8 device list, operator 2026-12-06, plan
Codex R622–R626): a connection is bound to its device by its FIRST hello —
never swapped inside it —, the first settings it gets are its own device's, a
device's change reaches only that device's connections, an unbound connection
saves no device section, and GET /settings and GET /devices read without
making a profile. M8: a token the gateway does not know makes NO profile —
the connection is UNSAVED (the template's view, device saves refused) until
the device's own "Save device" (`device_save`) makes the profile and binds
every unsaved tab of that browser."""
import asyncio
import errno
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

from fastapi.testclient import TestClient  # noqa: E402

import gateway  # noqa: E402
from settings_store import SettingsStore, token_hash  # noqa: E402
from test_ws_command_worker import _Harness, _drain  # noqa: E402

TOK_A = "a" * 32
TOK_B = "b" * 32


def _hello(ws, token=None, session="dev"):
    msg = {"cmd": "hello", "session": session, "resume_armed": False}
    if token is not None:
        msg["device_token"] = token
    ws.send_json(msg)
    frames = _drain(ws, 4.0, 0.5, stop=lambda f: f.get("type") == "settings_init")
    return frames[-1][1]


def _settings_frames(ws, seconds):
    return [f for _, f in _drain(ws, seconds, 0.5) if f.get("type") in ("settings_init", "settings_changed")]


def _reply(ws, req_id):
    return [f for _, f in _drain(ws, 4.0, 0.5, stop=lambda f: f.get("req_id") == req_id)][-1]


class TestDeviceBinding(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name, "settings.json")
        self.store = SettingsStore(self.path, lambda: "dev.ini")
        p = unittest.mock.patch.object(gateway, "_settings_store", self.store)
        p.start()
        self.addCleanup(p.stop)
        h = _Harness()
        h.__enter__()
        self.addCleanup(h.__exit__)
        # these tabs send no heartbeat, a page does: an evicted one leaves at
        # once (the harness restores it)
        gateway._HB_STALL_SEC = 60.0

    def saved(self, token, name="Dev"):
        """A saved device (M8: only its own "Save device" makes a profile)."""
        return self.store.save_device(token_hash(token), name, None)

    def test_no_settings_before_the_hello_then_the_own_devices(self):
        pid = self.saved(TOK_A)
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:
                early = _settings_frames(ws, 1.0)
                self.assertEqual(early, [], "settings before the hello bound the connection")
                init = _hello(ws, TOK_A)
                self.assertEqual(init["device"], {"id": pid, "name": "Dev"})
                self.assertEqual(init["settings"]["simulation"], {"enabled": False})   # OP1
                self.assertIn("simulation", init["revs"])

    # M8: a token the gateway does not know is an UNSAVED device
    def test_an_unknown_token_is_an_unsaved_device_and_saves_no_device_section(self):
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:
                init = _hello(ws, TOK_A)
                self.assertEqual(init["device"], {"id": None, "name": "", "unsaved": True, "address": "testclient"})
                self.assertEqual(init["settings"]["display"], {}, "the template's view, every device section")
                ws.send_json({"cmd": "save_settings", "section": "display", "data": {"theme": "dark"},
                              "base_rev": 0, "req_id": "d"})
                r = _reply(ws, "d")
                self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_UNSAVED), r)
                # a machine change reaches it: its device part still says unsaved
                self.store.save_section("keyboard", {"jogEnabled": False}, base_rev=0, writer="t")
                pushed = _settings_frames(ws, 2.0)
                self.assertTrue(pushed, "the machine change reached the unsaved tab")
                self.assertEqual(pushed[-1]["device"], init["device"], "the reconcile's frame keeps the state")
        self.assertEqual(self.store.list_devices(), [])
        self.assertIsNone(self.store.find_device(TOK_A))
        self.assertFalse(self.path.exists() and self.store.list_devices(), "no profile was made")

    def test_save_device_binds_this_tab_and_every_tab_of_the_browser(self):
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as w1, client.websocket_connect("/ws") as w2, \
                    client.websocket_connect("/ws") as other:
                _hello(w1, TOK_A, "w1")
                _hello(w2, TOK_A, "w2")
                _hello(other, TOK_B, "other")
                w1.send_json({"cmd": "device_save", "name": "  Panel  ", "req_id": "save"})
                frames = [f for _, f in _drain(w1, 4.0, 0.5, stop=lambda f: f.get("req_id") == "save")]
                reply = frames[-1]
                self.assertTrue(reply["ok"], reply)
                pid = reply["device"]
                inits = [f for f in frames if f.get("type") == "settings_init"]
                self.assertEqual([f["device"] for f in inits], [{"id": pid, "name": "Panel"}],
                                 "the sender's new settings come BEFORE its reply")
                # the save's settings_init — the reconcile (the store's version
                # moved) may have sent the same view as settings_changed first
                sib = [f for f in _settings_frames(w2, 2.0) if f["device"].get("id") == pid]
                self.assertIn("settings_init", [f["type"] for f in sib], "the sibling tab got the profile")
                self.assertEqual([f for f in _settings_frames(other, 1.0) if f["device"].get("id")], [],
                                 "another browser is not bound")
                devs = client.get("/devices", headers={"X-Device-Token": TOK_A}).json()["devices"]
                self.assertEqual([(d["id"], d["name"], d["tabs"], d["this"], d["last_address"]) for d in devs],
                                 [(pid, "Panel", 2, True, "testclient")])
                # the sibling's own save now: already saved, nothing written
                w2.send_json({"cmd": "device_save", "name": "Again", "req_id": "again"})
                r = _reply(w2, "again")
                self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_ALREADY_SAVED), r)
                # and its device saves land in the profile
                w2.send_json({"cmd": "save_settings", "section": "display", "data": {"theme": "dark"},
                              "base_rev": 0, "req_id": "d"})
                self.assertTrue(_reply(w2, "d")["ok"])
        self.assertEqual([d["id"] for d in self.store.list_devices()], [pid])
        self.assertEqual(self.store.view_for(pid)["settings"]["display"], {"theme": "dark"})

    def test_a_hello_after_the_save_binds_the_profile(self):
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as w1:
                _hello(w1, TOK_A, "w1")
                w1.send_json({"cmd": "device_save", "name": "Panel", "req_id": "save"})
                pid = _reply(w1, "save")["device"]
            with client.websocket_connect("/ws") as w2:
                self.assertEqual(_hello(w2, TOK_A, "w2")["device"], {"id": pid, "name": "Panel"})

    def test_device_save_needs_a_name_and_reads_nothing_else(self):
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:
                _hello(ws, TOK_A)
                for i, extra in enumerate(({}, {"name": 5}, {"name": ""}, {"name": "   "}, {"name": "x" * 41})):
                    ws.send_json({"cmd": "device_save", "req_id": f"r{i}", **extra})
                    r = _reply(ws, f"r{i}")
                    self.assertFalse(r["ok"], (extra, r))
                self.assertEqual(self.store.list_devices(), [])
                # sections, a simulation or another device sent along take no
                # effect (Codex R622 Q-M8-2): the profile starts from the
                # template, simulation off, and it is THIS connection's
                ws.send_json({"cmd": "device_save", "req_id": "s", "name": "Panel", "device": "x",
                              "sections": {"simulation": {"enabled": True}, "display": {"theme": "dark"}}})
                r = _reply(ws, "s")
                self.assertTrue(r["ok"], r)
        [row] = self.store.list_devices()
        self.assertEqual((row["id"], row["name"], row["simulation"]), (r["device"], "Panel", False))
        view = self.store.view_for(r["device"])["settings"]
        self.assertEqual(view["display"], self.store.view_for(None)["settings"]["display"])

    def test_an_unbound_connection_reads_the_template_and_saves_no_device_section(self):
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:
                init = _hello(ws, None)
                self.assertEqual(init["device"], {"id": None, "name": ""})
                ws.send_json({"cmd": "save_settings", "section": "display", "data": {"theme": "dark"},
                              "base_rev": 0, "req_id": "d"})
                r = _reply(ws, "d")
                self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_UNBOUND), r)
                ws.send_json({"cmd": "device_save", "name": "Panel", "req_id": "s"})
                r = _reply(ws, "s")
                self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_UNBOUND), r)
        self.assertEqual(self.store.list_devices(), [])

    def test_the_same_token_is_the_same_device_on_every_connection(self):
        pid = self.saved(TOK_A)
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as w1, client.websocket_connect("/ws") as w2:
                a1 = _hello(w1, TOK_A, "s1")["device"]["id"]
                a2 = _hello(w2, TOK_A, "s2")["device"]["id"]
                self.assertEqual((a1, a2), (pid, pid))
                devs = client.get("/devices", headers={"X-Device-Token": TOK_A}).json()["devices"]
                self.assertEqual([(d["id"], d["tabs"], d["online"], d["this"]) for d in devs], [(a1, 2, True, True)])
                self.assertNotIn("token_sha256", json.dumps(devs))

    def test_a_devices_change_reaches_only_its_own_connections(self):
        self.saved(TOK_A)
        self.saved(TOK_B)
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as a1, client.websocket_connect("/ws") as a2, \
                    client.websocket_connect("/ws") as b:
                _hello(a1, TOK_A, "a1")
                _hello(a2, TOK_A, "a2")
                _hello(b, TOK_B, "b")
                a1.send_json({"cmd": "save_settings", "section": "simulation", "data": {"enabled": True},
                              "base_rev": 0, "req_id": "sim"})
                reply = _reply(a1, "sim")
                self.assertEqual((reply["ok"], reply["rev"]), (True, 1), reply)
                pushed = _settings_frames(a2, 2.0)
                self.assertTrue(pushed and pushed[-1]["settings"]["simulation"] == {"enabled": True}, pushed)
                self.assertEqual(_settings_frames(b, 2.0), [], "another device saw this device's change")

    def test_a_machine_change_reaches_every_device(self):
        self.saved(TOK_A)
        self.saved(TOK_B)
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                _hello(a, TOK_A, "a")
                _hello(b, TOK_B, "b")
                self.store.save_section("keyboard", {"jogEnabled": False}, base_rev=0, writer="t")
                pushed = _settings_frames(b, 2.0)
                self.assertTrue(pushed and pushed[-1]["settings"]["keyboard"] == {"jogEnabled": False}, pushed)

    def test_a_later_hello_never_swaps_the_binding(self):
        first = self.saved(TOK_A)
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as ws:
                self.assertEqual(_hello(ws, TOK_A)["device"]["id"], first)
                ws.send_json({"cmd": "hello", "session": "dev", "resume_armed": False, "device_token": TOK_B})
                ws.send_json({"cmd": "get_settings"})
                again = [f for _, f in _drain(ws, 4.0, 0.5, stop=lambda f: f.get("type") == "settings_init")][-1]
                self.assertEqual(again["device"]["id"], first)
        self.assertIsNone(self.store.find_device(TOK_B), "a second hello made a profile")

    def test_the_settings_read_never_makes_a_profile(self):
        with TestClient(gateway.app) as client:
            r = client.get("/settings", headers={"X-Device-Token": TOK_A}).json()
            self.assertEqual(r["device"], {"id": None, "name": ""})
            self.assertEqual(r["settings"]["simulation"], {"enabled": False})
            self.assertFalse(self.path.exists())
            pid = self.saved(TOK_A)
            self.store.save_section("display", {"theme": "dark"}, device=pid, base_rev=0, writer="t")
            r = client.get("/settings", headers={"X-Device-Token": TOK_A}).json()
            self.assertEqual((r["device"]["id"], r["settings"]["display"]), (pid, {"theme": "dark"}))
            r = client.get("/settings").json()
            self.assertEqual(r["settings"]["display"], {})

    def test_a_connected_device_is_never_deleted_and_an_offline_one_only_armed(self):
        self.saved(TOK_A)
        b_id = self.saved(TOK_B)
        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                _hello(a, TOK_A, "a")
                self.assertEqual(_hello(b, TOK_B, "b")["device"]["id"], b_id)
                a.send_json({"cmd": "device_delete", "device": b_id, "req_id": "x"})
                r = _reply(a, "x")
                self.assertFalse(r["ok"], r)    # not armed — and B is connected
            # B is gone now; A comes back disarmed
            with client.websocket_connect("/ws") as a:
                _hello(a, TOK_A, "a2")
                a.send_json({"cmd": "device_delete", "device": b_id, "req_id": "y"})
                r = _reply(a, "y")
                self.assertEqual((r["ok"], r["error"]), (False, gateway.NOT_ARMED), r)
        self.assertIn(b_id, [d["id"] for d in self.store.list_devices()])


class _Connections(unittest.TestCase):
    """The binding and the save without a socket: ClientState objects in
    `_clients`, the gateway's handlers called directly (their outboxes hold
    what they would send)."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store = SettingsStore(Path(d.name, "settings.json"), lambda: "dev.ini")
        p = unittest.mock.patch.object(gateway, "_settings_store", self.store)
        p.start()
        self.addCleanup(p.stop)
        saved = dict(gateway._clients)
        self.addCleanup(lambda: (gateway._clients.clear(), gateway._clients.update(saved)))
        gateway._clients.clear()
        self.admin = gateway.ClientState(ip="a", ws=None, armed=True)
        gateway._clients[1] = self.admin
        self._next = 2

    def connect(self, token=None, ip="10.0.0.7"):
        """A registered connection whose hello ran (bound, unsaved or unbound)."""
        c = gateway.ClientState(ip=ip, ws=None)
        gateway._clients[self._next] = c
        msg = {"device_token": token} if token is not None else {}
        asyncio.run(gateway._bind_device(c, self._next, ip, msg))
        self._next += 1
        return c

    def save(self, client, name="Panel", **extra):
        return asyncio.run(gateway._ws_device_save(client, {"cmd": "device_save", "name": name, "req_id": "s",
                                                            **extra}))

    @staticmethod
    def sent(client):
        """The frames in the connection's outbox (taken out)."""
        out = []
        while not client.outbox.empty():
            f = dict(client.outbox.get_nowait())
            f.pop(gateway._OUTBOX_ON_SENT, None)
            out.append(f)
        return out


class TestBindAndDelete(_Connections):
    """R338 SS-I04: a bound connection always points at a stored profile —
    the binding is claimed under the store's lock, so a delete either sees
    the connection (refused) or ran before (M8: the bind finds no profile —
    the connection is UNSAVED, nothing is made on its own)."""

    def test_a_delete_after_the_bind_is_refused(self):
        old = self.store.save_device(token_hash(TOK_B), "Old", None)
        c = gateway.ClientState(ip="b", ws=None)
        gateway._clients[2] = c
        real = self.store.bind
        seen = []

        def bind(token, address, claim=None, claim_unsaved=None):
            def claim_then_try_delete(pid):
                claim(pid)
                # inside the lock, right after the claim: the delete's
                # admission (asked under the same lock) sees the connection
                seen.append(any(x.device_id == pid for x in gateway._clients.values()))
            return real(token, address, claim_then_try_delete, claim_unsaved)
        with unittest.mock.patch.object(self.store, "bind", bind):
            asyncio.run(gateway._bind_device(c, 2, "10.0.0.7", {"device_token": TOK_B}))
        self.assertEqual(seen, [True])
        r = asyncio.run(gateway._ws_device_command(self.admin, {"cmd": "device_delete", "device": old}))
        self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_CONNECTED))
        self.assertEqual(self.store.find_device(TOK_B), c.device_id)

    def test_a_delete_before_the_bind_leaves_the_browser_unsaved(self):
        old = self.store.save_device(token_hash(TOK_B), "Old", None)
        r = asyncio.run(gateway._ws_device_command(self.admin, {"cmd": "device_delete", "device": old}))
        self.assertTrue(r["ok"], r)
        c = self.connect(TOK_B)
        self.assertIsNone(c.device_id)
        self.assertEqual((c.device_unsaved_hash, c.device_unsaved_address), (token_hash(TOK_B), "10.0.0.7"))
        self.assertIsNone(self.store.find_device(TOK_B), "nothing is made on its own")
        self.assertEqual(gateway.connection_settings_view(c)["device"],
                         {"id": None, "name": "", "unsaved": True, "address": "10.0.0.7"})

    def test_a_connection_gone_during_its_bind_holds_nothing(self):
        old = self.store.save_device(token_hash(TOK_B), "Old", None)
        c = gateway.ClientState(ip="b", ws=None)   # never registered: it left during the bind
        asyncio.run(gateway._bind_device(c, 9, "10.0.0.7", {"device_token": TOK_B}))
        r = asyncio.run(gateway._ws_device_command(self.admin, {"cmd": "device_delete", "device": old}))
        self.assertTrue(r["ok"], "a profile no live connection holds may go")


class TestDeviceSave(_Connections):
    """M8 · Q-M8-1 (Codex R622/R624): the save is ONE step under the store's
    lock — the sender still connected and still unsaved, read there; the
    bindings published only after the write; each bound connection's new
    settings_init through its own settings lock and outbox afterwards."""

    def test_the_save_binds_every_unsaved_tab_of_the_browser_and_sends_each_its_settings(self):
        c1, c2 = self.connect(TOK_A, "10.0.0.5"), self.connect(TOK_A, "10.0.0.6")
        other = self.connect(TOK_B)
        r = self.save(c1, "  Panel  ")
        self.assertTrue(r["ok"], r)
        pid = r["device"]
        self.assertEqual((c1.device_id, c2.device_id, other.device_id), (pid, pid, None))
        self.assertIsNone(c1.device_unsaved_hash)
        self.assertEqual(other.device_unsaved_hash, token_hash(TOK_B), "another browser stays unsaved")
        for c in (c1, c2):
            [init] = self.sent(c)
            self.assertEqual((init["type"], init["device"]), ("settings_init", {"id": pid, "name": "Panel"}))
        self.assertEqual(self.sent(other), [])
        [d] = self.store.list_devices()
        self.assertEqual((d["name"], d["last_address"]), ("Panel", "10.0.0.5"), "the SENDER's hello address")

    def test_hello_before_and_after_the_save(self):
        c1 = self.connect(TOK_A)
        pid = self.save(c1)["device"]
        late = self.connect(TOK_A)            # its hello after the save: the profile is found
        self.assertEqual((late.device_id, late.device_unsaved_hash), (pid, None))

    def test_a_second_save_is_already_saved_and_writes_nothing(self):
        c1, c2 = self.connect(TOK_A), self.connect(TOK_A)
        pid = self.save(c1)["device"]
        self.sent(c2)
        with unittest.mock.patch.object(gateway._trace, "emit") as emit:
            r = self.save(c2, "Again")
        self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_ALREADY_SAVED))
        self.assertIn("device.save_refused", [c.args[0] for c in emit.call_args_list], "traced")
        self.assertEqual([(d["id"], d["name"]) for d in self.store.list_devices()], [(pid, "Panel")])
        self.assertEqual(self.sent(c2), [])

    def test_a_delete_after_the_save_is_refused_the_device_is_connected(self):
        c1 = self.connect(TOK_A)
        pid = self.save(c1)["device"]
        r = asyncio.run(gateway._ws_device_command(self.admin, {"cmd": "device_delete", "device": pid}))
        self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_CONNECTED))

    def test_a_sender_gone_before_the_admission_makes_nothing(self):
        c1, c2 = self.connect(TOK_A), self.connect(TOK_A)
        for k in [k for k, v in gateway._clients.items() if v is c1]:
            del gateway._clients[k]             # the disconnect: no store lock
        r = self.save(c1)
        self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_SAVE_GONE))
        self.assertEqual(self.store.list_devices(), [])
        self.assertIsNone(c2.device_id, "nothing bound")

    def test_a_sender_gone_after_the_admission_may_still_end_with_a_profile(self):
        c1, c2 = self.connect(TOK_A), self.connect(TOK_A)
        real = self.store._save_all

        def gone_while_writing(data):
            for k in [k for k, v in gateway._clients.items() if v is c1]:
                del gateway._clients[k]
            real(data)
        with unittest.mock.patch.object(self.store, "_save_all", gone_while_writing):
            r = self.save(c1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(c2.device_id, r["device"], "the tab still connected is bound")
        self.assertIsNone(c1.device_id, "the gone one is no longer a connection")
        later = self.connect(TOK_A)
        self.assertEqual(later.device_id, r["device"], "a later hello finds the profile")

    def test_a_failed_write_binds_nothing(self):
        c1, c2 = self.connect(TOK_A), self.connect(TOK_A)
        with unittest.mock.patch("settings_store.atomic_write_bytes", side_effect=OSError(errno.ENOSPC, "full")):
            r = self.save(c1)
        self.assertFalse(r["ok"], r)
        self.assertEqual((c1.device_id, c2.device_id), (None, None))
        self.assertEqual((c1.device_unsaved_hash, c2.device_unsaved_hash), (token_hash(TOK_A),) * 2)
        self.assertEqual(self.sent(c1) + self.sent(c2), [])
        self.assertEqual(self.store.list_devices(), [])

    def test_an_older_template_view_in_flight_lands_before_the_profile(self):
        """A settings read of the sibling (its reconcile, a get_settings)
        holds its settings lock with the TEMPLATE's view: the save's
        settings_init waits for that lock — the outbox order is the read
        order, never the template after the profile."""
        c1, c2 = self.connect(TOK_A), self.connect(TOK_A)

        async def run():
            await c2.settings_lock.acquire()           # the sibling's read in progress
            template = gateway.connection_settings_view(c2)
            task = asyncio.ensure_future(gateway._ws_device_save(c1, {"cmd": "device_save", "name": "Panel"}))
            for _ in range(200):
                if c2.device_id is not None:
                    break
                await asyncio.sleep(0.01)
            self.assertIsNotNone(c2.device_id, "bound by the save meanwhile")
            await asyncio.sleep(0.05)
            gateway._queue_settings(c2, {"type": "settings_changed", "device": template["device"]}, lambda: None)
            c2.settings_lock.release()
            return await task
        r = asyncio.run(run())
        self.assertTrue(r["ok"], r)
        frames = self.sent(c2)
        self.assertEqual([(f["type"], f["device"].get("id")) for f in frames],
                         [("settings_changed", None), ("settings_init", r["device"])])

    def test_a_device_without_a_token_or_a_profile_already_is_refused(self):
        bare = self.connect(None)
        r = self.save(bare)
        self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_UNBOUND))
        pid = self.store.save_device(token_hash(TOK_B), "Saved", None)
        bound = self.connect(TOK_B)
        self.assertEqual(bound.device_id, pid)
        r = self.save(bound)
        self.assertEqual((r["ok"], r["error"]), (False, gateway.DEVICE_ALREADY_SAVED))

    def test_nothing_sent_along_takes_effect(self):
        # a reader frame like device_rename: the name is the ONE field read
        # (Codex R622 Q-M8-2) — sections, another device, an address sent
        # along change nothing: the template's sections, simulation off, this
        # connection's profile, the hello's address
        c1 = self.connect(TOK_A)
        hello_address = c1.device_unsaved_address
        r = self.save(c1, sections={"display": {"theme": "dark"}, "simulation": {"enabled": True}},
                      device="x", address="1.2.3.4")
        self.assertTrue(r["ok"], r)
        [row] = self.store.list_devices()
        self.assertEqual((row["id"], row["simulation"], row["last_address"]), (r["device"], False, hello_address))
        self.assertEqual(c1.device_id, r["device"])
        self.assertEqual(self.store.view_for(r["device"])["settings"]["display"],
                         self.store.view_for(None)["settings"]["display"])


if __name__ == "__main__":
    unittest.main()
