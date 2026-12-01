"""R555: settings snapshots must not cross between outbox and reconcile."""
import asyncio
import json
import threading
from pathlib import Path
from unittest.mock import patch

from test_settings_reconcile import (
    _RouteCase, _hello, _save, _frames, _settings_changed, TOK_A,
    TestClient, gateway,
)


class TestSettingsOrder(_RouteCase):
    def test_first_hello_init_cannot_follow_its_newer_off(self):
        held, release = threading.Event(), threading.Event()
        real = gateway._outbox_send

        async def delayed_init(ws, frame):
            if frame.get("type") == "settings_init":
                held.set()
                while not release.is_set():
                    await asyncio.sleep(0.005)
            return await real(ws, frame)

        with TestClient(gateway.app) as client:
            with client.websocket_connect("/ws") as setup:
                dev = _hello(setup, TOK_A, "setup-r555")["device"]["id"]
                _save(self.store, dev, True)
                _frames(setup, 0.4)
            with patch.object(gateway, "_outbox_send", delayed_init), client.websocket_connect("/ws") as ws:
                ws.send_json({"cmd": "hello", "session": "new-r555", "resume_armed": False, "device_token": TOK_A})
                self.assertTrue(held.wait(3))
                c = next(c for c in gateway._clients.values() if c.device_id == dev)
                ready_before_init_sent = c.settings_ready
                try:
                    ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 1})
                    _frames(ws, 0.1)
                    self.assertTrue(c.hidden)
                    _save(self.store, dev, False)
                    off, _ = _frames(ws, 0.5)
                    self.assertTrue(_settings_changed(off), "OFF came before the first settings_init")
                finally:
                    release.set()
                after, _ = _frames(ws, 0.6)
                settings = [f for f in off + after if f.get("type") in ("settings_init", "settings_changed")]
                Path("/tmp/codex-r555-review/hello-order.json").write_text(json.dumps({
                    "ready_before_init_sent": ready_before_init_sent,
                    "hidden": c.hidden,
                    "wire": [{"type": f["type"], "enabled": f["settings"]["simulation"]["enabled"]} for f in settings],
                    "store_enabled": gateway.settings_view(dev)["settings"]["simulation"]["enabled"],
                    "booked_version": c.settings_ver, "store_version": self.store.version,
                }, indent=2))
                self.assertFalse(settings[-1]["settings"]["simulation"]["enabled"])

    def test_get_settings_cannot_overwrite_newer_off(self):
        held, release = threading.Event(), threading.Event()
        real = gateway._outbox_send

        async def delayed_init(ws, frame):
            if frame.get("type") == "settings_init":
                held.set()
                while not release.is_set():
                    await asyncio.sleep(0.005)
            return await real(ws, frame)

        with TestClient(gateway.app) as client, client.websocket_connect("/ws") as ws:
            dev = _hello(ws, TOK_A, "r555-order")["device"]["id"]
            _save(self.store, dev, True)
            on, _ = _frames(ws, 0.5)
            self.assertTrue(any(f["settings"]["simulation"]["enabled"] for f in _settings_changed(on)))
            with patch.object(gateway, "_outbox_send", delayed_init):
                ws.send_json({"cmd": "get_settings"})
                self.assertTrue(held.wait(3), "old ON snapshot reached its outbox sender")
                try:
                    ws.send_json({"cmd": "tab_visibility", "hidden": True, "epoch": 1})
                    _frames(ws, 0.1)
                    _save(self.store, dev, False)
                    off, _ = _frames(ws, 0.5)
                    self.assertTrue(any(not f["settings"]["simulation"]["enabled"] for f in _settings_changed(off)),
                                    "the newer OFF was delivered by the real reconcile")
                finally:
                    release.set()
                after, _ = _frames(ws, 0.6)
            settings = [f for f in off + after if f.get("type") in ("settings_init", "settings_changed")]
            c = next(c for c in gateway._clients.values() if c.device_id == dev)
            self.assertTrue(c.hidden)
            result = {"wire": [{"type": f["type"], "enabled": f["settings"]["simulation"]["enabled"]} for f in settings],
                      "hidden": c.hidden,
                      "store_enabled": gateway.settings_view(dev)["settings"]["simulation"]["enabled"],
                      "booked_version": c.settings_ver, "store_version": self.store.version}
            Path("/tmp/codex-r555-review/settings-order.json").write_text(json.dumps(result, indent=2))
            self.assertEqual(settings[-1]["settings"]["simulation"]["enabled"], False,
                             "an older settings_init must not re-enable the page after the delivered OFF")
