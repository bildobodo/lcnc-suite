# R698 · Gegenproben zu Stufe 3a v3

16. Dezember 2026 · Plan `9a7f2897` mit v2 · Code `ce04df38`

Die Proben verwenden die Fake-Bindung und lokale WebSockets im
TestClient. A und B bezeichnen zwei verschiedene `Link`-Objekte
mit derselben Statusquelle und getrennten Befehlsrekordern.
Ein anderer LinuxCNC-Prozess ist für den Unterschied nicht nötig.

## Ergebnisse

**Vier rote Wechsel, vier grüne Kontrollen.** Die Erwartungen
folgen aus der Zeile „Linkwechsel“ in v3 §1. Es gibt noch keinen
Produktcode von Stufe 3a.

| Probe | Gleicher Link A | B vor Ausführung bzw. erstem `hello` |
|---|---|---|
| `TestStop` mit Lease | Ein `JOG_STOP` auf A, Buchung entfernt | Kein Stopp auf A, einer auf B, Buchung entfernt |
| `TestStop` ohne Lease | Ein `JOG_STOP` auf A, Buchung entfernt | Kein Stopp auf A, einer auf B, Buchung entfernt |
| `TestHold` nach frischem Disconnect | Erstes `hello` meldet `armed=True` | Erstes `hello` meldet ebenfalls `armed=True` |
| `TestHold` nach explizitem Entwaffnen und Schließen | Erstes `hello` meldet `armed=True` | Erstes `hello` meldet ebenfalls `armed=True` |

`TestStop` bildet die neue Aufgabenteilung nach. Der Jog, das
Ende der Leases, die Sperre und der Stopphelfer sind echt. Das
Zurücksetzen von `armed` und der Auftrag an den Helfer stehen für
den geplanten Widerruf. Die Probe stellt die Aufgabe hinter die
belegte Sperre. Sie zeigt, was passiert, wenn die Aufgabe den
Helfer wie beschrieben ohne zusätzliche Linkbindung aufruft.
Bei der Lease liegt der Empfang vor dem Lauf der Ereignisschleife,
wie in `_Lease`. Es konkurriert kein Ablauf-Timer.

`TestHold` benutzt die bestehende Registrierung und den echten
Reader. Die Probe wartet auf die Registrierung, wechselt ggf. den
Link und öffnet einen **neuen** WebSocket mit demselben Sitzungsnamen.
Der Testclient verlangt die Wiederaufnahme in beiden Fällen
ausdrücklich. Ein Browser, der die bestätigte Entwaffnung bereits
gespeichert hat, würde sie normalerweise nicht verlangen
(`wsTransport.ts:43–76`). Schon der gewöhnliche frische Disconnect
allein zeigt den Fehler.

## Wiederholung

Eine temporäre Kopie mit `git archive ce04df38 lcnc-gateway scripts examples/sim_config`
erstellen und den Python-Block als `lcnc-gateway/test_r698.py`
ablegen. Im Verzeichnis `lcnc-gateway` mit dem Python der Gateway-venv
ausführen. Der erste Versuch in der Sandbox lief ins Zeitlimit.
Der vollständige Lauf außerhalb der Sandbox dauerte 2,51 s.
Die sechs bestehenden Kontrollen im zweiten Aufruf bestanden
in 10,50 s.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short --show-capture=no test_r698.py -s
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short --show-capture=no \
  test_jog_lease_gateway.py::TestTheWriteLink \
  test_settings_reconcile.py::TestReconcileOnTheRoute::test_the_profiles_own_switch_from_a_second_tab_reaches_the_first_with_the_link_gone \
  test_device_profiles.py::TestDeviceBinding::test_a_connected_device_is_never_deleted_and_an_offline_one_only_armed
```

```python
import asyncio
import threading
from unittest.mock import patch

from test_jog_lease_gateway import (
    _Lease, _Ws, _RecordingCmd, _run, TestClient, JS, current, gateway as g, link_fixture,
)


def replace():
    cmd = _RecordingCmd()
    old = g.link()
    assert link_fixture.publish(current().stat, cmd, old.err) is not old
    return cmd


class TestStop(_Lease):
    def check_stop(self, change, leased):
        msg = dict(cmd="jog_cont", axis=0, vel=5.)
        if leased:
            msg = self.receive(dict(msg, lease=1))
        self.assertTrue(self.send_as(msg)["ok"])
        a = g.link()
        self.assertIs(g._jog_row_link(g._active_jogs[0]), a)

        async def settle():
            async with g._get_cmd_lock():
                await g._jog_stop_for_client()

        async def scenario():
            async with g._get_cmd_lock():
                self.writer.armed = False
                g._end_client_leases(self.ck, why="disarm")
                job = asyncio.create_task(settle())
                await asyncio.sleep(0)
                self.assertFalse(job.done())
                if change:
                    self.b = replace()
            await job

        _run(scenario())
        b = [args for name, args, _ in self.b.calls if name == "jog"] if change else []
        print("change", change, "leased", leased, "A", self.stops(), "B", b,
              "booked", list(g._active_jogs))
        self.assertEqual(b, [])
        self.assertEqual(self.stops(), [] if change else [(JS, 0, 0)])
        self.assertEqual(0 in g._active_jogs, change)

    def test_same(self):
        self.check_stop(False, True)

    def test_swapped(self):
        self.check_stop(True, True)

    def test_script_same(self):
        self.check_stop(False, False)

    def test_script_swapped(self):
        self.check_stop(True, False)


class TestHold(_Ws):
    def check_resume(self, change, explicit):
        registered = threading.Event()
        real = g._register_armed_resume_hold

        def record(*args, **kwargs):
            real(*args, **kwargs)
            registered.set()

        with patch.object(g, "_armed_resume_holds", {}), patch.object(g, "_unacked_trip", None), \
                patch.object(g, "_register_armed_resume_hold", record), TestClient(g.app) as tc:
            with tc.websocket_connect("/ws") as ws:
                self.arm(ws)
                if explicit:
                    ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
                    self.pump(ws, 2, until=lambda f: f.get("req_id") == "off")
                    self.assertFalse(self.reply("off")["armed"])
                a = g.link()
                ws.close()
                self.assertTrue(registered.wait(2))
            self.assertEqual(g._peek_armed_resume_hold("jog-lease"), "granted")
            if change:
                replace()
            with tc.websocket_connect("/ws") as ws:
                ws.send_json({"cmd": "hello", "session": "jog-lease", "resume_armed": True})
                hello = self.pump(ws, 2, until=lambda f: "conn_key" in f)[-1]
                self.assertIn("conn_key", hello)
                self.assertEqual(g.link() is not a, change)
                print("explicit", explicit, "different link", change, "first hello armed", hello["armed"])
                self.assertEqual(hello["armed"], not change)

    def test_same(self):
        self.check_resume(False, False)

    def test_swapped(self):
        self.check_resume(True, False)

    def test_explicit_same(self):
        self.check_resume(False, True)

    def test_explicit_swapped(self):
        self.check_resume(True, True)
```
