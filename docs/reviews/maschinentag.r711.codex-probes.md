# R711 · Befunde am Ausgangsstand der beiden Pläne

17. Dezember 2026 · Produkt `2f741f10` · Plantext `1f9f0715`

## Einzelprobe

Eine Testdatei in einer Archivkopie von `lcnc-gateway`. Die vorhandenen
Fixtures installieren die Fake-Bindung. Der HAL-Aufruf wird aufgezeichnet.
Keine Steuerung, kein HAL-Socket und kein Gate. Die acht Fälle beschreiben
den Ausgangsstand. Grün bedeutet hier, dass die Beobachtung gelungen ist.
Die letzten Spalten sind die vorgeschlagenen Prüfungen des späteren Baus.

| Fall | Beobachtung | Was der neue Test unterscheiden soll |
|---|---|---|
| Gewöhnlicher X-Jog | `jog_admit → admit → class_admit` | Alte Empfangsnummer blockiert bereits die erste Schreibung |
| X am Softlimit | Umschaltung über `finding_admit → move_off_admit → class_admit`, Schritt über denselben Pfad mit `jog_admit` davor | Dieselbe Sperre auch hier, kein Wechsel nach MANUAL oder FREE, kein Schritt und kein neuer Wegfahrdatensatz |
| AUTO | `interp_state=None`, `99` und READING ergeben jeweils Erfolg ohne Stopp, IDLE schreibt den Stopp | Fehlend oder ungültig getrennt von einem belegten laufenden AUTO behandeln |
| Doppeltes Ziel | `[0,0]` sendet einmal, entfernt die Buchung und meldet anschließend einen Fehler auf 0 | Jedes Ziel einmal, auch beim Fehler |
| Dieselbe Lease | X mit 5, Handstopp, X mit 6 unter derselben ID erfolgreich | Ein späteres Geschwindigkeitsupdate ist eine neue Nachricht derselben Geste |
| Weitung | 99 bei drei Achsen geweitet, bei unbekannter Achszahl ungeweitet. Leere Liste beides Mal gültig, `null` beides Mal geweitet | Alle neun Plätze begrenzen, „alle“ von „keine“ trennen |
| Referenzieren | Joint-Schritt X, Stillstand vor `home_all`, bei gemeldetem Homing noch `JOG_STOP(1,0)` | Keine alte Stoppberechtigung aus einem nachweislich abgeschlossenen Schritt übernehmen |
| HAL-Nachrichten | Mit gesetztem `_estop_hold` wechseln beide Pfade weiter den Heartbeat. `connected` ist im Normalpfad falsch, in der Wiederverbindungsfrist wahr | Die Flanken und das Freigabesignal getrennt prüfen |

Die Probe beobachtet die echten Handler und die Aufrufe an der Fake-Bindung.
Sie simuliert weder eine Wirkung in Motion noch das Zeitverhalten eines Servo-Threads.
Das Profiling umschließt nur die synchrone Prüffunktion des jeweiligen Schreibauftrags.
Die Reihenfolge der beiden Verbindungen bei geschlossener Tür ist schon in
[R707, test_r707_base.py](maschinentag.r707.codex-probes.md) belegt.

```sh
python3 -I -B -m pytest -q -s --tb=short -o addopts= -p no:cacheprovider test_r711.py -k "TestPaths or TestStops or test_previous_booking or test_heartbeat711"
```

### test_r711.py

```python
import sys
from unittest.mock import patch
import test_sl_gateway as sl
from test_jog_lease_gateway import _Lease, gateway as g, current, linuxcnc as lc
from command_policy import MachineLimits, widen_stop


class TestPaths(sl._SL):
    def trace_jog(self, x):
        self.at(x, 0., -1.)
        self.warm()
        log = []
        orig = g._cmd_blocking

        async def wrapped(conn, op, *args, **kw):
            check = kw["admit"]
            def record():
                names = []
                def watch(frame, event, arg):
                    code = frame.f_code
                    if event == "call" and code.co_filename == g.__file__ and code.co_name.endswith("admit"):
                        names.append(code.co_name)
                old = sys.getprofile()
                sys.setprofile(watch)
                try:
                    return check()
                finally:
                    sys.setprofile(old)
                    log.append((op.name, names))
            return await orig(conn, op, *args, **dict(kw, admit=record))

        with patch.object(g, "_cmd_blocking", wrapped):
            self.assertTrue(self.jog(1)["ok"])
        print("PATH", x, log, self.jog_writes())
        return log

    def test_ordinary(self):
        self.assertIn("admit", self.trace_jog(0.)[-1][1])

    def test_sl(self):
        log = self.trace_jog(-0.5)
        self.assertTrue(all("admit" not in calls and "class_admit" in calls for _, calls in log))


class TestStops(_Lease):
    def test_auto(self):
        self.assertTrue(self.jog(1)["ok"])
        st = current().stat
        st.task_mode = lc.MODE_AUTO
        for interp in (None, 99, lc.INTERP_READING, lc.INTERP_IDLE):
            st.interp_state = interp
            ans = self.send_as({"cmd": "jog_stop", "axis": 0})
            print("AUTO", interp, ans, self.stops(), list(g._active_jogs))

    def test_hand(self):
        self.assertTrue(self.jog(1)["ok"])
        self.assertTrue(self.send_as({"cmd": "jog_stop", "axis": 0})["ok"])
        again = self.jog(1, vel=6.)
        print("SAME LEASE", again, self.writes())
        self.assertTrue(again["ok"])

    def test_duplicate(self):
        self.assertTrue(self.jog(1)["ok"])
        ans = self.send_as({"cmd": "jog_stop_multi", "axes": [0, 0]})
        print("DUP", ans, self.stops(), list(g._active_jogs))

    def test_widening(self):
        for payload in ({"axis": 99}, {"axes": []}, {"axes": [99]}, {"axis": None}):
            cmd = "jog_stop" if "axis" in payload else "jog_stop_multi"
            print("WIDE", payload, [widen_stop(cmd, payload, MachineLimits(n_axes=n))[2] for n in (3, None)])

import asyncio
import test_button_gates_e as gates


class TestHoming711(gates.TestJoggingBeforeHoming):
    def test_previous_booking(self):
        step = self.unhomed({"cmd": "jog_incr", "axis": 0, "vel": 1., "distance": 1.})
        home = self.unhomed({"cmd": "home_all"}, inpos=True, current_vel=0.)
        before = list(g._active_jogs)
        stop = self.unhomed({"cmd": "jog_stop", "axis": 0}, homing=True)
        print("HOME", step, home, before, stop, self.jogs())
        self.assertTrue(step["ok"] and home["ok"] and stop["ok"])
        self.assertEqual(self.jogs()[-1], (lc.JOG_STOP, 1, 0))


def test_heartbeat711():
    msgs = []
    class End(Exception):
        pass
    def record(msg):
        msgs.append((msg["connected"], msg["heartbeat"]))
        if len(msgs) == 2:
            raise End
    for task, clients in ((g._heartbeat_loop, {1: object()}), (g._disconnect_grace, {})):
        msgs.clear()
        with patch.multiple(g, _clients=clients, _hal_last_hb=False, _estop_hold=True, _hal_send=record):
            try:
                asyncio.run(task())
            except End:
                pass
            print("HAL", task.__name__, msgs)
            assert msgs == [(not clients, True), (not clients, False)]
```

### Ausgabe

```text
PATH 0.0 [('jog', ['jog_admit', 'admit', 'class_admit'])] [(1, 0, 0, 5.0)]
.PATH -0.5 [('teleop_enable', ['finding_admit', 'move_off_admit', 'class_admit']), ('jog', ['jog_admit', 'finding_admit', 'move_off_admit', 'class_admit'])] [(2, 1, 0, 2.0, 1.4)]
.AUTO None {'ok': True} [] [0]
AUTO 99 {'ok': True} [] [0]
AUTO 2 {'ok': True} [] [0]
AUTO 1 {'ok': True} [(0, 0, 0)] []
.DUP {'ok': False, 'error': 'Jog stop not sent for axes [0] — press E-Stop if it still moves'} [(0, 0, 0)] []
.SAME LEASE {'ok': True} [(1, 0, 0, 5.0), (0, 0, 0), (1, 0, 0, 6.0)]
.WIDE {'axis': 99} [True, False]
WIDE {'axes': []} [False, False]
WIDE {'axes': [99]} [True, False]
WIDE {'axis': None} [True, True]
.HOME {'ok': True} {'ok': True} [0] {'ok': True} [(2, 1, 0, 1.0, 1.0), (0, 1, 0)]
.HAL _heartbeat_loop [(False, True), (False, False)]
HAL _disconnect_grace [(True, True), (True, False)]
.
8 passed, 10 deselected in 0.54s
```

## Abgleich mit LinuxCNC 2.9.10 und Linux

- [proc_pid_status(5)](https://man7.org/linux/man-pages/man5/proc_pid_status.5.html)
  und [getrusage(2)](https://man7.org/linux/man-pages/man2/getrusage.2.html)
  beschreiben freiwillige Kontextwechsel. Auch ein Warten auf eine Ressource
  kann den Zähler erhöhen.
- In [emctaskmain.cc](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.10/src/emc/task/emctaskmain.cc#L170-L197)
  wartet `emcErrorBufferOKtoWrite` bei Platzmangel wiederholt 10 ms.
  Die [Hauptschleife](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.10/src/emc/task/emctaskmain.cc#L3392-L3597)
  liest den Befehl vor Plan und Ausführung. Task-Update, Echo und Statusausgabe
  kommen später. Sie darf den Timer auslassen. Die Einzelwarnungen sind
  durch `QUIET_TASK` und den Zähler der Warnungen begrenzt.
- [emctask.cc](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.10/src/emc/task/emctask.cc)
  zählt in `emcTaskUpdate` den Task-Heartbeat hoch.
  Die [Python-Bindung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.10/src/emc/usr_intf/axis/extensions/emcmodule.cc)
  exportiert diesen Zähler nicht. `poll` kopiert bei passendem Nachrichtentyp
  und gibt auch sonst nach erfolgreichem Kanalcheck `None` zurück.
  `emcSendCommand` prüft auf eine erreichte oder überschrittene Seriennummer,
  mit 5 s Timeout und 10 ms Pause. Auch für 2.9.10 steht in dieser Schleife
  keine GIL-Freigabe. Das ist ein Quellabgleich, keine Messung des installierten Moduls.
- [taskintf.cc, emcJogStop](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.10/src/emc/task/taskintf.cc#L874-L887)
  setzt beim Joint-Stopp die Gelenknummer.
  [command.c, EMCMOT_JOG_ABORT](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.10/src/emc/motion/command.c#L533-L553)
  kann außerhalb von Teleop ein laufendes Homing dieses Gelenks abbrechen.
- Die Sim-Verdrahtung in `examples/sim_config/hallib/lcnc_webui.hal:33–39,94–114`
  triggert [oneshot](https://linuxcnc.org/docs/2.9/html/man/man9/oneshot.9.html)
  auf beiden Flanken. Sein Ausgang speist den
  [estop_latch](https://linuxcnc.org/docs/2.9/html/man/man9/estop_latch.9.html).
  `connected` liegt separat an der Freigabekette. Ein einzelner Wechsel
  auf FALSE beweist daher auch beim Heartbeat selbst noch keine Verriegelung.
