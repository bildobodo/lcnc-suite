# R699 · Gegenproben zu Stufe 3a v4

16. Dezember 2026 · Plan `8a1cf136` mit v2 und v3 · Code `ce04df38`

Die Proben nutzen die Fake-Bindung, Befehlsrekorder und den lokalen
TestClient. Es gibt noch keinen Bau von Stufe 3a. Die Ergebnisse
trennen das Verhalten am Ausgangsstand von den modellierten Änderungen.

## Ergebnisse

**Vier rote Fälle und sieben grüne Kontrollen** in 3,01 s.
Der rote Fall zum Wegfahren belegt die bereits in v4 geplante
Korrektur. Die anderen drei betreffen noch offene Punkte.

| Fall | Beobachtung | Kontrolle |
|---|---|---|
| `TestArmWait` | Beim Abort ist die FIFO leer, `arm` im Worker und die Verbindung noch unscharf. Danach antwortet der alte Auftrag mit `ok=True, armed=True`. | Darf der Abort den Wartenden unterbrechen, lautet die Antwort `Preempted by abort`. Die Verbindung bleibt unscharf. Die Stoppaufgabe endet in beiden Fällen. |
| `TestResume` | Nach Entwaffnen und erneutem Scharfschalten ist der vorige Eintrag noch `granted`. Während des nächsten Disconnect-Stopps meldet das erste `hello` am selben Link `armed=True`. | Ohne vorigen Eintrag und nach dessen Entfernung meldet es jeweils `armed=False`. |
| `TestExpiry` | Ein entwaffneter Client hat auf A noch eine gebuchte Achse. B meldet laufendes AUTO. Die Ablaufnachricht enthält `stop_failed=[]`, die Buchung bleibt. | B im Leerlauf ergibt `stop_failed=[0]` und `JOG_LEASE_STOP_FAILED`. B erhält in beiden Fällen keinen Stopp. |
| `TestFence` | Der Stopp des Wegfahrens wartet auf die Sperre. Nach dem Linkwechsel vor dem nächsten Statuszyklus erhält B `jog(0, 1, 0)`. | Mit `rec.link` am Eingang von `_cmd_blocking` wird `LINK_CHANGED` gemeldet. B erhält nichts und die Buchung bleibt. Auf A allein senden beide Varianten genau einen Stopp. |

## Was nachgebildet ist

- `TestArmWait` zieht das Entwaffnen vor und setzt eine eigene
  Aufgabe unter die Sperre. Die Aufgabe endet, sobald der echte
  Reader den Abort verarbeitet hat. Das geplante `asyncio.wait`
  steht direkt vor dem bisherigen Arm-Handler. Seit dem Empfang von
  `arm:true` gab es keinen weiteren Widerruf, keinen Linkwechsel,
  kein Verbindungsende und keinen Trip. Die Kontrolle entfernt für
  diesen Versuch `arm` aus `_WS_NO_PREEMPT`. Das ist ein Test des
  Wartenden. Einen bereits vollzogenen Wechsel nimmt er nicht zurück.
- `TestResume` hält den zweiten Stopp im bestehenden Disconnect-Pfad an.
  Alle Sitzungsentscheidungen erfolgen durch den heutigen Reader.
  Sämtliche Schritte betreffen denselben Link und liegen innerhalb der
  zehn Sekunden. Eine Kontrolle entfernt den alten Eintrag direkt nach
  dem manuellen Scharfschalten.
- `TestExpiry` setzt die Freigabe auf beendet und ruft den echten
  Ablauf über die bestehende Testhilfe auf. Die Aufgabe des Widerrufs
  hat in dieser Situation keinen Stopp auf B geschrieben. Untersucht
  wird nur die Meldung des verbleibenden Ablaufs.
- `TestFence` ruft die Aufgabe mit einem echten Bewegungsdatensatz
  der Testbindung auf. Der Zeitpunkt der Auslösung ist vorgegeben.
  Die Modellvariante ersetzt nur den Kanal und die Zulassung an
  `_cmd_blocking`. Sie prüft den Schreibthread. Beim Bau muss schon
  der Stopphelfer diesen Link auch für seine Buchungsfunktionen kennen.

## Wiederholung

Temporäre Kopie aus `git archive ce04df38 lcnc-gateway scripts examples/sim_config`.
Den Python-Block als `lcnc-gateway/test_r699.py` ablegen und dort mit
dem Python der Gateway-venv ausführen. Der erste Versuch in der
Sandbox lief ins Zeitlimit. Die angegebenen Ergebnisse stammen aus
dem Lauf außerhalb der Sandbox. Die 27 bestehenden Tests im zweiten
Aufruf bestanden in 11,34 s.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short --show-capture=no test_r699.py -s
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short --show-capture=no \
  test_jog_lease_gateway.py::TestTheWriteLink \
  test_jog_lease_gateway.py::TestTheExpiry \
  test_jog_lease_gateway.py::TestTheFailedBooking \
  test_ws_command_worker.py::TestAbortAcrossClients \
  test_sl_gateway.py::TheStepMoveOff \
  test_settings_reconcile.py::TestReconcileOnTheRoute::test_the_profiles_own_switch_from_a_second_tab_reaches_the_first_with_the_link_gone
```

```python
import asyncio
import threading
from unittest.mock import patch

from test_jog_lease_gateway import (
    _Lease, _Ws, _RecordingCmd, _run, TestClient, current, gateway as g, link_fixture, linuxcnc,
)
from test_sl_gateway import _SL


def replace():
    cmd = _RecordingCmd()
    old = g.link()
    assert link_fixture.publish(current().stat, cmd, old.err) is not old
    return cmd


class TestArmWait(_Ws):
    def check(self, cancellable):
        waiting, seen, settled = (threading.Event() for _ in range(3))
        execute, arrival = g._execute_client_command, g._stop_arrival
        protected = g._WS_NO_PREEMPT - ({"arm"} if cancellable else set())

        async def debt():
            async with g._get_cmd_lock():
                waiting.set()
                while not seen.is_set():
                    await asyncio.sleep(.005)
            settled.set()

        async def wait_first(cid, c, ws, msg):
            if msg.get("req_id") == "re":
                await asyncio.wait({pending})
            return await execute(cid, c, ws, msg)

        def stop(*a, **kw):
            try:
                return arrival(*a, **kw)
            finally:
                seen.set()

        with patch.object(g, "_execute_client_command", wait_first), patch.object(g, "_stop_arrival", stop), \
                patch.object(g, "_WS_NO_PREEMPT", protected), patch.object(g, "_armed_resume_holds", {}), \
                patch.object(g, "_unacked_trip", None), TestClient(g.app) as tc, tc.websocket_connect("/ws") as ws:
            try:
                self.arm(ws)
                c, = g._clients.values()

                async def revoke():
                    c.armed = False
                    g._end_client_leases(c.conn_key, why="disarm")
                    return asyncio.create_task(debt())

                pending = tc.portal.call(revoke)
                self.assertTrue(waiting.wait(2))
                ws.send_json({"cmd": "arm", "armed": True, "req_id": "re"})
                self.pump(ws, 1, until=lambda f: c.cmd_inflight == "arm")
                self.assertEqual((c.cmd_inflight, c.armed, c.cmd_queue.qsize()), ("arm", False, 0))
                ws.send_json({"cmd": "abort", "req_id": "ab"})
                self.pump(ws, 3, until=lambda f: self.reply("ab") and self.reply("re"))
                self.assertTrue(self.reply("ab")["ok"])
                self.assertTrue(settled.is_set())
                print("cancellable", cancellable, "arm", self.reply("re"), "after", c.armed)
                self.assertFalse(c.armed)
                self.assertFalse(self.reply("re")["ok"])
            finally:
                seen.set()

    def test_existing(self):
        self.check(False)

    def test_cancellable(self):
        self.check(True)


class TestResume(_Ws):
    def check(self, prior, clear=False):
        pending, release = threading.Event(), threading.Event()
        with patch.object(g, "_armed_resume_holds", {}), patch.object(g, "_unacked_trip", None), \
                TestClient(g.app) as tc, tc.websocket_connect("/ws") as ws:
            self.arm(ws)
            if prior:
                for value, rid in [(False, "off"), (True, "on")]:
                    ws.send_json({"cmd": "arm", "armed": value, "req_id": rid})
                    self.pump(ws, 2, until=lambda f: f.get("req_id") == rid)
                    self.assertIs(self.reply(rid)["armed"], value)
            if clear:
                tc.portal.call(g._consume_armed_resume_hold, "jog-lease")
            a = g.link()
            state = g._peek_armed_resume_hold("jog-lease")
            real = g._jog_stop_for_client

            async def block():
                pending.set()
                while not release.is_set():
                    await asyncio.sleep(.005)
                await real()

            with patch.object(g, "_jog_stop_for_client", block):
                try:
                    ws.close()
                    self.assertTrue(pending.wait(2))
                    with tc.websocket_connect("/ws") as new:
                        new.send_json({"cmd": "hello", "session": "jog-lease", "resume_armed": True})
                        hello = self.pump(new, 2, until=lambda f: "conn_key" in f)[-1]
                        release.set()
                        self.assertIn("conn_key", hello)
                        self.assertIs(a, g.link())
                        print("prior", prior, "clear", clear, "before close", state, "new armed", hello["armed"])
                        self.assertFalse(hello["armed"])
                finally:
                    release.set()

    def test_new(self):
        self.check(False)

    def test_prior(self):
        self.check(True)


    def test_cleared(self):
        self.check(True, True)


class TestExpiry(_Lease):
    def check(self, auto):
        self.assertTrue(self.jog(1)["ok"])
        self.writer.armed = False
        g._end_client_leases(self.ck, why="disarm")
        b = replace()
        if auto:
            self.controller(task_mode=linuxcnc.MODE_AUTO, interp_state=linuxcnc.INTERP_READING)
        self.expire(1)
        self.assertNotIn("jog", b.names())
        self.assertIn(0, g._active_jogs)
        print("auto", auto, "notice", self.notes[0][1])
        self.assertEqual(self.notes[0][1]["stop_failed"], [0])

    def test_idle(self):
        self.check(False)

    def test_auto(self):
        self.check(True)


class TestFence(_SL):
    def check(self, change, pinned=False):
        self.at(-.5, 0., -1.)
        self.warm()
        self.assertTrue(self.send_as(dict(cmd="jog_incr", axis=0, vel=5., distance=1.))["ok"])
        rec = g._move_off
        self.assertIs(rec.link, g.link())

        async def run():
            async with g._get_cmd_lock():
                job = asyncio.create_task(g._sl_fence_stop(rec))
                await asyncio.sleep(0)
                self.assertFalse(job.done())
                if change:
                    self.b = replace()
            await job

        blocking = g._cmd_blocking
        refused = []

        async def model(conn, command, *a, **kw):
            if pinned:
                conn = rec.link
                kw["admit"] = lambda: (None if g._jog_row_link(g._active_jogs.get(0)) is rec.link
                                       else g.JOG_STOP_LINK_CHANGED)
            try:
                return await blocking(conn, command, *a, **kw)
            except g._WriteRefused as e:
                refused.append(str(e))
                raise

        with patch.object(g, "_cmd_blocking", model):
            _run(run())
        self.assertFalse(rec.link_changed)
        print("changed", change, "pin", pinned, "A", self.stops(), "B", self.b.calls if change else [])
        if change and pinned:
            self.assertEqual(refused, [g.LINK_CHANGED])
            self.assertIn(0, g._active_jogs)
        if change:
            self.assertNotIn("jog", self.b.names())
        else:
            self.assertEqual(len(self.stops()), 1)

    def test_same(self):
        self.check(False)

    def test_replaced(self):
        self.check(True)

    def test_pin_same(self):
        self.check(False, True)

    def test_pin_replaced(self):
        self.check(True, True)
```
