# R696 · Jog-Zulassung und Scharfschaltung am Schreibort

16. Dezember 2026 · `fix/admission-jog` · `ce04df38`

## Stufe 2

Temporäre Kopie aus `git archive ce04df38 lcnc-gateway scripts examples/sim_config`,
Fake-Bindung und Gateway-venv. Der Block aus [R695](maschinentag.r695.codex-probes.md)
steht unverändert in `lcnc-gateway/test_r695.py`. Aus `lcnc-gateway` lief

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short --show-capture=no \
  test_r695.py test_jog_admission.py test_jog_lease_gateway.py test_sl_gateway.py \
  test_admission_fields.py test_link_ownership.py test_coord_gateway.py \
  test_tool_guard_gateway.py test_tool_load_gateway.py
```

**540 bestanden, 446 Untertests bestanden.** Darin sind die neun Proben
aus R695 enthalten. Bei TCP und bei unbekannter Kinematik verweigern
A, B und der eingeschobene Poll den Start. Nach Erholung vor Ablauf
geht genau ein Stopp hinaus. Bei weiterem Lesefehler bleibt die
Buchung für den Bedienerstopp stehen. Im Mischfall meldet der Ablauf
nur noch Achse 1. Die späte Geste wiederholt den Versuch für Achse 0
nicht und macht keinen für Achse 1.

Ein Vorlauf in der Sandbox erreichte das Zeitlimit. In der ersten
Teilkopie fehlten die von `_shipped_cmds` geladenen Beispiel-Remaps
für zwei Kinematiktests. Das Ergebnis oben stammt vom gemeinsamen
Lauf mit den Beispielen des Prüfkopfs. Kein Gate, keine LAN-Sim und
kein nativer Lauf durch Codex.

## Stufe 3a

Der folgende Block steht separat in `lcnc-gateway/test_r696.py`.
Die Tests fordern das für 3a empfohlene Verhalten. Sie zählen nicht
zu den 540 Tests oben.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no \
  test_r696.py::TestPaths test_r696.py::TestContext test_r696.py::TestReceipt
```

**Fünf rot, drei grün.** Es gibt noch keine Implementierung von 3a.

| Probe | Eingriff und Beobachtung |
|---|---|
| `TestReceipt.test_queue` | Echter Reader, FIFO, Heartbeat-Frist und Worker am TestClient. Nur der vorlaufende Befehl wartet künstlich. Vor der Pause war die Verbindung scharf, beim Entwaffnen standen dieselben zwei Befehle in der Queue, `ending=None`. Nach Freigabe kam `armed=True` vom alten `arm`, dann `ok=True` und genau ein `feedrate(0.8)`. Es kam kein neuer Arm-Auftrag. |
| `TestPaths.test_reset` | Entwaffnen an der Sperre. Selbst mit simulierter letzter NML-Ablehnung `NOT_ARMED` war `trip_reset=True` bereits an den HAL-Recorder gegangen. |
| `TestPaths.test_off` | Nach demselben Wechsel kamen `compensation_enable=False` und `ok=True`. |
| `TestPaths.test_shutdown` | Der Recorder für die Prozessanforderung erhielt `web UI shutdown`, Antwort `ok=True`. Kein Signal gesendet. |
| `TestContext.test_empty` | Nur hier ist das im Plan vorgeschlagene leere `Context()` eingesetzt. Nach Linktausch während des simulierten Löschens war `_skip_flag_unknown=False`. |
| Kontrollen | Scharf erreichen alle drei Befehle ihre Recorder. Die beiden geerbten Skip-Flag-Tests mit dem heutigen Kontext bestehen mit und ohne Linktausch. |

`TestPaths` ändert das Arm-Bit direkt nach Übergabe an den Handler bei
gehaltener Sperre. Es prüft die Reichweite der beiden im Plan genannten
Schreibstellen. `TestReceipt` lässt die Statusschleife selbst entwaffnen.
Die neue Prüfung am Ende von NML ist nur in `TestPaths` nachgebildet.
Die HAL-, NML- und Shutdown-Aufrufe dieses Versuchs sind reine Recorder.

```python
import asyncio
import contextvars
import threading
import time
from unittest.mock import patch

from test_jog_lease_gateway import _Ws, TestClient, _Lease, _payload, _run, gateway as g
from test_link_ownership import TheSkipFlagClearOnAReplacedLink as _Flag


class TestPaths(_Lease):
    def trial(self, msg, revoke=True):
        calls, replies = [], []
        g._shared_status = _payload(inpos=True, current_vel=0.0)
        real = g.handle_command

        async def go():
            entered = asyncio.Event()
            async def dispatch(*args):
                entered.set()
                return await real(*args)

            async def nml(*a, **kw):
                if not self.writer.armed:
                    raise g._WriteRefused("NOT_ARMED")
                calls.append(("NML", self.writer.armed))

            async def outcome(*a):
                return {"ok": True}

            def hal(payload):
                calls.append((dict(payload), self.writer.armed))
                return True

            def reply(c, payload):
                replies.append(payload)
                return True

            with patch.object(g, "_client_reply", reply), patch.object(g, "handle_command", dispatch), \
                    patch.object(g, "_cmd_blocking", nml), patch.object(g, "_hal_send", hal), \
                    patch.object(g, "_hal_write", hal), patch.object(g, "_estop_hold", True), \
                    patch.object(g, "_request_process_shutdown", lambda reason: hal({"shutdown": reason})), \
                    patch.object(g, "_estop_reset_outcome", outcome):
                async with g._get_cmd_lock():
                    t = asyncio.create_task(g._execute_client_command(921, self.writer, None, msg))
                    await asyncio.wait_for(entered.wait(), 1)
                    if revoke:
                        self.writer.armed = False
                await t

        _run(go())
        print(msg, revoke, calls, replies)
        return calls

    def test_reset(self):
        self.assertEqual(self.trial({"cmd": "estop_reset"}), [])

    def test_off(self):
        self.assertEqual(self.trial({"cmd": "set_compensation", "enable": False}), [])

    def test_shutdown(self):
        self.assertEqual(self.trial({"cmd": "shutdown"}), [])

    def test_control(self):
        self.assertEqual(self.trial({"cmd": "shutdown"}, False),
                         [({"shutdown": "web UI shutdown"}, True)])
        self.assertEqual(self.trial({"cmd": "estop_reset"}, False),
                         [({"trip_reset": True}, True), ("NML", True), ({"connected": True}, True)])
        self.assertEqual(self.trial({"cmd": "set_compensation", "enable": False}, False),
                         [({"compensation_enable": False}, True)])


class TestContext(_Flag):
    def test_empty(self):
        original = asyncio.create_task

        def empty(coro, **kw):
            return original(coro, context=contextvars.Context(), **kw)

        with patch.object(asyncio, "create_task", empty):
            self.run_clear(replace=True)
        self.assertTrue(g._skip_flag_unknown)


class TestReceipt(_Ws):
    def test_queue(self):
        waiting, release = threading.Event(), threading.Event()
        real = self.real_handle
        async def dispatch(msg, armed, conn_key=None):
            if msg["cmd"] == "zz_slow":
                waiting.set()
                for _ in range(800):
                    if release.is_set():
                        break
                    await asyncio.sleep(.01)
                return {"ok": True}
            return await real(msg, armed, conn_key)

        with patch.object(g, "handle_command", dispatch), TestClient(g.app) as http, \
                http.websocket_connect("/ws") as ws:
            self.arm(ws)
            c, = g._clients.values()
            self.assertTrue(c.armed)
            ws.send_json({"cmd": "zz_slow"})
            self.assertTrue(waiting.wait(2))
            try:
                ws.send_json({"cmd": "arm", "armed": True, "req_id": "again"})
                ws.send_json({"cmd": "set_feed_override", "scale": .8, "req_id": "old"})
                self.pump(ws, 1, until=lambda f: c.cmd_queue.qsize() == 2)
                self.assertEqual((c.armed, c.cmd_queue.qsize()), (True, 2))
                deadline = time.monotonic() + 5
                while c.armed and time.monotonic() < deadline:
                    self.fresh_reader()
                    time.sleep(.02)
                print("stall", c.armed, c.cmd_queue.qsize(), c.ending)
                self.assertEqual((c.armed, c.cmd_queue.qsize(), c.ending), (False, 2, None))
            finally:
                release.set()
            self.pump(ws, 3, until=lambda f: f.get("req_id") == "old")
            self.assertIsNotNone(self.reply("old"))
            print("queue", self.reply("again"), self.reply("old"), self.cmd.calls)
            self.assertNotIn("feedrate", self.cmd.names())
```
