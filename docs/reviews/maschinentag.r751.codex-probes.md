# R751 · Stopps und Jog-Grenzen · 21. Dezember 2026

Geprüft wurde `b2e05580..4a979c2753232fdecc1dc39ac5b129b325abf997`.
Verglichen wurde auch der lokale Stand von `origin/main` an
`5699b9dd33bcc460c919101876ff5b77c895c527`. Alle Läufe in temporären
Git-Auszügen mit der Fake-Bindung. Der beobachtete Endpunkt ist ein
Methodenaufruf im Gateway. Daraus folgt keine Aussage über die tatsächliche
Bewegung oder den installierten Stand. Kein Maschinenzugriff, keine LAN-Sim,
kein Rundengate. Die isolierten pytest-Prozesse liefen außerhalb der Sandbox,
da darin bereits ein einzelnes `asyncio.to_thread(lambda: 1)` hängen blieb.

## Kontrollläufe

Im Verzeichnis `lcnc-gateway` mit dem Python der Gateway-Umgebung.
Der Auszug braucht auch den Launcher `lcnc-suite` und die Testdaten aus
`scripts`. Fehlende Dateien im ersten Auszug führten zu Fehlern im
Trace-Test bzw. beim Lesen von `run_check_wire.json`. Gewertet wurden
die Wiederholungen mit diesen Dateien.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_admission_fields.py test_cal_gateway.py test_command_dispatch.py \
  test_feature_switches.py test_jog_admission.py test_link_ownership.py \
  test_start_coord.py test_tool_guard_gateway.py test_toolsetter_sync.py \
  test_tool_load_gateway.py test_write_right.py test_stop_order.py \
  test_trace_rotation.py test_sl_gateway.py test_jog_lease_gateway.py \
  test_payload_contract.py test_button_gates_e.py
```

**1.116 Tests und 1.674 Untertests grün.** Der unveränderte
[R750-Block](maschinentag.r750.codex-probes.md#ausführbare-gegenprobe)
bestand separat **18/18**. Für Start, Step und Jog jeweils ein Öffnen vor
dem Bild, keines danach. Die gesperrte Trace-Datei verzögert die Ausgabe
bis hinter den Aufruf. Alle sechs kalten Fälle erreichen `abort()` bzw.
`state(1)` oder `state(3)`.

**15/15 Mutanten e erkannt.** Die Ersetzungen aus
`~/claude-work/admission/e_mutants.py` einzeln in einer weiteren Kopie
angewandt und jeweils zurückgenommen. In Dateireihenfolge, ab 1 gezählt.

| Mutanten | Nachweis |
|---|---|
| 1–3 | `TheWritersOwnStatus.test_the_ini_is_asked_once_per_write_question_and_link` |
| 4 | `TestHandlerExecution.test_the_log_waits_for_nobody_between_the_decision_and_the_call` |
| 5 | Der NML-Sperrtest allein und der isolierte Test der vier Fakten bleiben grün. Mit der Acht-Dateien-Gruppe aus e scheitert `TestCompensation.test_on_whatever_poll_sees_the_change` im Teardown an `trace.lock` über `_gate_on → comp_admit → _admitted_hal_call`. |
| 6–8 | `test_held_records_are_written_at_the_blocks_end_each_with_its_own_time` |
| 9–13 | `TestEveryStopHasItsThread.test_none_of_them_asks_a_file` |
| 14–15 | `test_a_change_that_starts_an_axis_keeps_the_inis_speed`, `test_the_facts_named_are_the_facts_read` |

## MT-I212 · Gelenkstopp über eine neue Verbindung

`Joint` veröffentlicht einen neuen Link, lässt die Buchung am alten und
verwendet die echte Funktion `_axis_joint_map`. Der Öffner verändert
den Controller ausschließlich beim Lesen dieser Zuordnung. Bei jeder
Probe an `4a979c27` lautete die Reihenfolge **Poll → INI öffnen → Zuordnung**.
Die Abfrage von `homing` verwendet danach den Stand des einen Polls.

| Zustand bei Gelenk 1 | Beobachtung |
|---|---|
| FREE stabil, XYZ bestätigt | `jog(JOG_STOP, 1, 1)`, Erfolg |
| Homing bereits vor dem Poll | kein Aufruf, Erfolg |
| Homing beginnt beim Öffnen der Zuordnung | `jog(JOG_STOP, 1, 1)`, Erfolg |
| FREE wechselt beim Öffnen zu TELEOP | `jog(JOG_STOP, 1, 1)`, Erfolg |
| Zuordnung unlesbar | kein Aufruf, Fehler, Buchung bleibt |

Die beiden Wechsel liefern auch an `b2e05580` einen Stopp, wenn der
Wechsel genau beim Öffnen für die Zuordnung erfolgt. Ein Wechsel schon
beim ersten beliebigen Öffnen wäre dort früher und verdeckte den Fehler.
Die vorhandene Probe in `test_button_gates_e.py:187–225` ersetzt die
Zuordnung direkt. Die automatische Rücknahme über einen alten Link
ist ein anderer Pfad.

## MT-I213 · Aufrufreihenfolge bei kaltem jog_change

`Change` legt mit einem echten Aufruf des Fake-Gateways eine Lease auf X
an. Ein anfänglicher `OSError` lässt die Grenzen leer. Die Probe zählt
die INI-Öffnungen des Wechsels und jeweils die bis dahin gesendeten Stopps.

| Wechsel | Öffnungen vor dem ersten Stopp | Aufrufe ab dem Wechsel |
|---|---:|---|
| `axes=[]` | 0 | Stopp X |
| `axes` fehlt oder ist `[false]` | je 2 | Stopp X, kein Start |
| Lease abgelaufen | 2 | Stopp X, abgelehnt |
| Y mit 50, INI wieder lesbar | 2 | Stopp X, Start Y mit 7 |
| Y mit 50, INI wirft `linuxcnc.error` | 2 | Stopp X, Start Y mit 50 |

Alle gezählten Öffnungen vor dem Stopp liefen auf `MainThread`.
Die Probe benötigt keine künstlich gewählte Schlafdauer. Der Test an
`test_stop_order.py:1156` verlangt gerade für die fehlende Liste noch
den vollen Grenzwertabruf. Den Erwartungswert beim Umbau mitändern.
Die alten Vergleichsläufe von `Change` an `b2e05580` melden zusätzlich
Wartezeiten beim Aufbau der Geste aus MT-I209. Die Tabelle gilt für
`4a979c27`.

## MT-I214 · Kalter Einzelstart und Umfang des vorgezogenen Fixes

`Limits` verlangt 50 mit `jog_cont`. Die lesbare Vergleichs-INI deklariert
`[TRAJ] MAX_LINEAR_VELOCITY=7`. Bei einem Öffnungsfehler ist der Grenzwert
dem Gateway unbekannt. Gezeigt ist der Wert am Aufruf, kein ermitteltes
Maschinenlimit im Fehlerfall.

| Stand | lesbar | OSError | linuxcnc.error |
|---|---:|---:|---|
| `b2e05580` | 7 | 50 | Ausnahme, kein Aufruf |
| `4a979c27` | 7 | 50 | 50, Antwort ok |
| `5699b9dd` | 7 | 50 | Ausnahme, kein Aufruf |
| `5699b9dd` mit erweitertem Fang | 7 | 50 | 50, Antwort ok |
| `5699b9dd` mit enger Auswahl der Befehle | 7 | 50 | Ausnahme, kein Aufruf |

Für `5699b9dd` in `Limits` den dortigen direkten Status `lf.current().stat`
verwenden. Für die sechs Stoppkontrollen aus R750 nur die Klasse `Cold`
samt Erzeugung der Fälle, den benötigten Imports und dem Modul-Setup
übernehmen. Im `patch.multiple` zusätzlich `_coord_cfg=None` setzen.
Unverändert **3/6**. Bei `linuxcnc.error` für alle drei Befehle
`cmd.calls == []`. Zwei unabhängige Versuche in Kopien von `5699b9dd`
ergeben jeweils **6/6**.

1. In `_declared_var_numbers` die Fangliste um `linuxcnc.error` ergänzen.
   Das ändert auch den Einzelstart, siehe Tabelle.
2. Die Fangliste unverändert lassen. In `gateway.py:13506` ausschließlich
   das Grenzargument von `widen_stop` durch
   `MachineLimits() if cmd in ("abort", "estop") else get_machine_limits()`
   ersetzen, in `:13520` das von `validate_payload` durch
   `MachineLimits() if cmd == "machine_off" else get_machine_limits()`.
   Die Prüfungen der Nutzdaten bleiben aktiv. Dieser Versuch grenzt den
   Umfang ein. Er beseitigt weder die ältere Jog-Ausnahme noch alle
   späteren Dateiwege im alten Stand.

## Ausführbare Gegenproben

Die nächsten beiden Blöcke als `test_codex751.py` und
`test_codex751_limits.py` in getrennten pytest-Aufrufen im Auszug ausführen.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q test_codex751.py -k test_r751_ -s --tb=short
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q test_codex751_limits.py -k test_r751_ -s --tb=short
```

An `4a979c27` im ersten Lauf **7 rot, 4 grün**, im zweiten **2 rot, 1 grün**.
Der Test bei Lesefehler verlangt, dass der ungeprüfte Start unterbleibt.
Ein expliziter Ablehnungsgrund sollte im Produkttest zusätzlich feststehen.

### test_codex751.py

```python
from unittest.mock import patch
import sys
import threading
import gateway as g
import link_fixture as lf
import linuxcnc as l
import test_button_gates_e as gates
import test_jog_lease_gateway as lease
from test_command_dispatch import _run, _payload

class File:
    def find(self, section, key):
        return {("DISPLAY", "WEBUI_JOINT_AXES"): "XYZ",
                ("TRAJ", "MAX_LINEAR_VELOCITY"): "7"}.get((section, key))

    def findall(self, *args):
        return []


class Joint(gates._Stops):
    def trial(self, point):
        self.controller(motion_mode=l.TRAJ_MODE_FREE)
        st = lf.raw_status(lf.current().stat)
        st.ini_filename = "/x/machine.ini"
        st.axis_mask = 7
        g._shared_status = _payload()
        g._cmd_lock = None
        old = g.link()
        new = lf.publish(st, self.cmd, old.err)
        self.assertIsNot(new, old)
        self.assertIsNone(g._axis_joint_cache)
        g._active_jogs[1] = (1, 1, None, next(g._jog_gen), old)
        events = []
        poll = st.poll
        def polled():
            events.append(("poll", st.joint[1]["homing"]))
            return poll()
        def ini(path):
            events.append(("open", len(self.stops())))
            frame = sys._getframe(1)
            while frame and frame.f_code.co_name != "_axis_joint_map":
                frame = frame.f_back
            if frame is None:
                return File()
            events.append(("mapping", st.motion_mode))
            if point == "during":
                st.joint[1]["homing"] = 1
            if point == "mode":
                st.motion_mode = l.TRAJ_MODE_TELEOP
            if point == "unread":
                raise l.error("inifile.open failed")
            return File()
        if point == "before":
            st.joint[1]["homing"] = 1
        with patch.object(l, "ini", ini), \
                patch.object(st, "poll", polled):
            r = _run(g.handle_command({"cmd":"jog_stop", "axis":1}, True, self.writer.conn_key))
        print(point, events, st.joint[1]["homing"], self.stops(), r)
        self.assertEqual(bool(self.stops()), point == "control")
        if point in ("mode", "unread"):
            self.assertFalse(r["ok"])
            self.assertIn(1, g._active_jogs)
    def test_r751_during(self): self.trial("during")
    def test_r751_before(self): self.trial("before")
    def test_r751_mode(self): self.trial("mode")
    def test_r751_unread(self): self.trial("unread")
    def test_r751_ctrl(self): self.trial("control")


class Change(lease._Lease):
    def trial(self, case):
        self.enterContext(patch.multiple(g, _ini_config=None, _machine_limits=None))
        st = lf.raw_status(lf.current().stat)
        st.ini_filename = "/x/machine.ini"
        def unavailable(path):
            raise OSError("inifile.open failed")
        with patch.object(l, "ini", unavailable):
            self.assertTrue(self.jog(1)["ok"])
            self.assertIsNone(g._machine_limits)
        recorded = []
        def ini(path):
            recorded.append((threading.current_thread().name, len(self.stops())))
            if case == "still_bad":
                raise l.error("inifile.open failed")
            return File()
        msg = {"cmd":"jog_change","lease":1,"stop":[0],"axes":[{"axis":1,"vel":50.0}]}
        if case == "missing":
            del msg["axes"]
        elif case == "empty":
            msg["axes"] = []
        elif case == "bad":
            msg["axes"] = [False]
        elif case == "expired":
            self.run_out(1)
        with patch.object(l, "ini", ini):
            r = self.send_as(self.receive(msg))
        print(case, recorded, self.writes(), r)
        self.assertTrue(self.stops())
        if case == "still_bad":
            self.assertEqual(len(self.starts()), 1)
        self.assertFalse([a for a in recorded if a[1] == 0])
    def test_r751_mixed(self): self.trial("mixed")
    def test_r751_missing(self): self.trial("missing")
    def test_r751_bad(self): self.trial("bad")
    def test_r751_expired(self): self.trial("expired")
    def test_r751_empty(self): self.trial("empty")
    def test_r751_still_bad(self): self.trial("still_bad")

```

### test_codex751_limits.py

```python
from unittest.mock import patch
import gateway as g
import link_fixture as lf
import linuxcnc as l
import test_jog_lease_gateway as lease


class Limits(lease._Lease):
    def trial(self, error):
        st = lf.raw_status(lf.current().stat)
        st.ini_filename = "/x/machine.ini"
        class File:
            def find(self, section, key):
                return "7" if (section, key) == ("TRAJ", "MAX_LINEAR_VELOCITY") else None
            def findall(self, *args):
                return []
        with patch.multiple(g, _ini_config=None, _machine_limits=None), \
                patch.object(l, "ini", side_effect=error("inifile.open failed") if error else lambda path: File()):
            try:
                r = self.jog(1, vel=50.0)
            finally:
                print(error, self.writes())
            print(r)
            self.assertFalse([w for w in self.starts() if w[3] > 7])
    def test_r751_ok(self): self.trial(None)
    def test_r751_unavailable(self): self.trial(l.error)
    def test_r751_os(self): self.trial(OSError)
```
