# R752 · Zwei getrennte Köpfe · 21. Dezember 2026

| Gegenstand | Basis | Geprüfter Kopf |
|---|---|---|
| MT-I210 | `c9a622ea` | `b65c79e0b3c69b6c10a5349dd283578d1cb8d2d7` |
| 3b-2 B | `4a979c27` | `32fb862c753dcee2ad0c8490f3dee39dac4442eb` |

Temporäre Git-Auszüge, Befehle ausschließlich auf der Fake-Bindung.
Die Messung endet an der aufgerufenen Python-Methode. Es gab weder
Maschinenzugriff noch LAN-Sim, natives Gate oder Playwright. Nur der
separate Parserlauf unten benutzt das installierte LinuxCNC-Modul mit
einer temporären Datei. Die pytest-Läufe liefen außerhalb der Sandbox,
in der schon ein einzelnes `asyncio.to_thread(lambda: 1)` hängen blieb.

## Q752-1 · MT-I210

Die Klasse `Five` verwendet eine feste Liste der fünf Befehle. Sie prüft
die konkreten Methoden, Argumente und Antworten, unabhängig von der
Menge im Produkt. Ohne gespeicherte Grenzen, INI-Konfiguration und
Koordinatenkonfiguration bei `OSError` und `linuxcnc.error` ergab sich
folgendes Bild.

| Fall | `c9a622ea` bei `linuxcnc.error` | `b65c79e0` bei beiden Fehlern |
|---|---|---|
| Abort | Ausnahme, keine Methode | `abort()` |
| E-Stop | Ausnahme, keine Methode | `state(STATE_ESTOP)` |
| Maschine aus, armed | Ausnahme, keine Methode | `state(STATE_OFF)` |
| Pause, laufendes Programm | Ausnahme, keine Methode | `auto(AUTO_PAUSE)` |
| Spindelstopp, idle | Ausnahme, keine Methode | `spindle(SPINDLE_OFF)` |
| Spindelstopp, laufendes Programm, nur `linuxcnc.error` | verweigert | verweigert |

Mit `OSError` gingen die fünf Befehle auch an der Basis hinaus.
Gesamt **5 rot / 6 grün → 11 grün**. Bei den fünf Erfolgsfällen am
kleinen Kopf sah der Öffner jeweils noch fünf Aufrufe im gesamten
Befehlsweg. Die Änderung entfernt die Abhängigkeit der Nutzdatenprüfung.
Sie verspricht keine maximale Stoppzeit. Im gleichen Aufbau an B hatten
die vier Stopps null Öffnungen, Maschine aus drei.

Mit dem Python der Gateway-Umgebung im jeweiligen `lcnc-gateway` liefen
die folgenden Gruppen. Alle pytest-Befehle hier verwenden diesen Aufruf.

```sh
run_review_tests() {
  python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q "$@"
}
run_review_tests test_codex752_fix.py -k test_r752_ -s --tb=short
run_review_tests test_stop_order.py test_start_coord.py::TestRunFromLineSequence \
  test_payload_contract.py test_button_gates_e.py
run_review_tests test_g30.py test_start_coord.py::TestRunFromLineSequence --tb=short
```

Die zweite Gruppe bestand an `b65c79e0` mit 152 Tests und 838 Untertests,
einschließlich der Jog-Negativkontrolle. Die dritte Gruppe ergab auf
**beiden** Ständen 30 grüne Tests, 23 grüne Untertests und dieselben zwei
Fehler in `test_confirmed_before_the_sequence_still_runs_unverified_and_reads_nothing`
und `test_unconfirmed_before_the_sequence_runs_unverified_and_reads_nothing`.
Die Rückgabe beanstandet jeweils den fehlenden Parameter `#3009`.
Die Reihenfolge reproduziert den gemeldeten Befund bereits an der Basis.

## Q752-2 · B und die R751-Proben

```sh
run_review_tests test_admission_fields.py test_cal_gateway.py test_command_dispatch.py \
  test_feature_switches.py test_jog_admission.py test_link_ownership.py \
  test_start_coord.py test_tool_guard_gateway.py test_toolsetter_sync.py \
  test_tool_load_gateway.py test_write_right.py test_stop_order.py \
  test_trace_rotation.py test_sl_gateway.py test_jog_lease_gateway.py \
  test_payload_contract.py test_button_gates_e.py test_command_policy.py
run_review_tests test_codex752_replay.py test_codex751_limits.py test_codex752_fix.py \
  -k 'test_r751_ or test_r752_' -s --tb=short
run_review_tests test_codex752_bounds.py -k test_r752_ -s --tb=short
```

- Erste Gruppe in einem Prozess **1.256 Tests und 1.704 Untertests grün**.
  Der gemeldete Abbruchfall in `test_cal_gateway.py:385` war grün.
  Damit ist die Ursache des früheren Fehlschlags weiterhin offen.
- Zweite Gruppe **25/25**. Für `test_codex751_limits.py` gilt der
  [unveränderte Block aus R751](maschinentag.r751.codex-probes.md#test_codex751_limitspy).
  `Joint` legt die INI zur Linkveröffentlichung vor, ändert den Status
  beim Poll und beobachtet für alle fünf Stopps genau einen Poll und
  keine INI-Öffnung. Nur das stabile Gelenk erhält einen Stopp.
  `Change` beginnt mit lesbarer INI, leert danach die Grenzen und sieht
  bei allen sechs Wechseln nur den Stopp. Die Hilfsklasse stellt die
  Zuordnung nach jedem Test wieder her. Eine erste Fassung meiner Probe
  ließ die Zuordnung für zwei nachfolgende Home-Untertests stehen.
  Mit der Bereinigung sind beide grün.
- Alle **11 Mutanten f** aus `~/claude-work/admission/f_mutants.py`
  einzeln in einer separaten Kopie erkannt. Nr. 1–3 an
  `test_its_joint_is_known_before_the_stop_looks`, Nr. 4, 5 und 8 an
  `test_a_change_stops_before_anything_reads_the_ini`, Nr. 6, 7 und 11 an
  `test_a_start_whose_speed_bound_is_not_read`, Nr. 9 und 10 an
  `test_a_speed_bound_that_was_not_read_refuses_the_start`.

### MT-I215 und MT-I216 · Dritte Gruppe

Die Aufträge lauten `jog_cont` mit +50 und `spindle_forward` mit 500.
Die jeweilige Obergrenze kommt aus `[DISPLAY] MAX_LINEAR_VELOCITY`
bzw. `[SPINDLE_0] MAX_FORWARD_VELOCITY`. Ein Strich bedeutet, dass die
Befehlsmethode keinen Aufruf erhalten hat.

| Eingabe, jeweils für beide Befehle | Jog an B | Spindel an B | Erwartet |
|---|---:|---:|---|
| Grenze 7 | 7 | 7 | 7 / 7 |
| Grenze fehlt, INI lesbar | 50 | 500 | 50 / 500 |
| Grenze −7 | −7 | −7 | – / – |
| Grenze `bad`, `NaN` oder `inf`, je einzeln | 50 | 500 | – / – |
| Fehler vor der Abfrage bei `TRAJ.LINEAR_UNITS` | – | – | – / – |
| Grenze 7, Fehler bei `DISPLAY.DEFAULT_LINEAR_VELOCITY` | – | – | 7 / – |
| Grenze 7, Fehler bei `RS274NGC.SUBROUTINE_PATH` | 7 | 7 | 7 / 7 |
| Keine Grenze, Fehler bei `RS274NGC.SUBROUTINE_PATH` | 50 | – | 50 / 500 |

**12 rot / 8 grün** an `4a979c27`, **10 rot / 10 grün** an
`32fb862c`. Die acht Fälle mit ungültigen Zahlen verhalten sich auf
beiden Ständen gleich. Die Erwartung bei Teilfehlern folgt §4 des
Berichts. An der alten Basis ging bei fehlerhaftem Default trotz
bekannter Jog-Grenze 50 hinaus. B verweigert diesen Start.

**Gegenkontrolle in einer weiteren Kopie von B.** Nur für die drei
Geschwindigkeitsobergrenzen einen eigenen Leser eingesetzt, der
fehlende Einträge als `None` behält und bei Text, nicht endlichen oder
negativen Zahlen den Fehlerpfad von `_read_ini_config` nimmt. Den
Jog-Wert nach der Umrechnung vor Default und Minimum abgelegt, eine
fehlende DISPLAY-Grenze mit `is None` geprüft und nach acht erfolgreichen
Abfragen ohne Spindelgrenze `config["max_spindle_speed"] = None` im
`else` der Schleife gesetzt. Damit **20/20 grün**. Diese Gegenkontrolle
belegt die beiden Ursachen. Ein getrennter Fehlerzustand je Feld vermeidet
zusätzlich, dass ein ungültiger Jog-Wert die Auswertung der Spindel abbricht.

```sh
run_review_tests test_stop_order.py::TestEveryStopHasItsThread test_payload_contract.py \
  test_codex752_replay.py test_codex751_limits.py test_button_gates_e.py \
  test_codex752_bounds.py --tb=short
```

Gleiche Reihenfolge am Kopf und in der Gegenkontrolle.
**10 rot / 128 grün → 138 grün**, jeweils 824 grüne Untertests.
Keine Änderung an den Produktzweigen.

## Ausführbare Tests

Die folgenden Blöcke unter dem angegebenen Dateinamen im temporären
Auszug ablegen. Der letzte Block läuft separat mit `/usr/bin/python3 -B`.
Der installierte INI-Leser gab für die Zahlen und den ungültigen Text
die jeweiligen Zeichenketten zurück, für fehlende Schlüssel `None`.
Auf das einzelne Byte `fc` im später gelesenen Unterprogrammpfad folgte
bei allen fünf Varianten ein `UnicodeDecodeError`.

### test_codex752_fix.py

```python
import asyncio
from unittest.mock import patch
import test_stop_order as t
g, l = t.gateway, t.linuxcnc

class Five(t._Right):
    def check_one(self, cmd, error, effect, pause=False):
        raw = t.link_fixture.raw_status(t.current().stat)
        more = dict(task_mode=l.MODE_AUTO, interp_state=l.INTERP_WAITING) if pause else {}
        t.controller_reads(t.current().stat, **more)
        g._shared_status = t._payload(inpos=True, current_vel=0.0, **more)
        g._cmd_lock = None
        self.cmd.calls.clear()
        with patch.object(raw, "ini_filename", "/x/machine.ini", create=True), \
                patch.multiple(g, _machine_limits=None, _ini_config=None, _coord_cfg=None), \
                patch.object(l, "ini", side_effect=error("inifile.open failed")) as read:
            try:
                result = asyncio.run(g.handle_command({"cmd":cmd}, cmd == "machine_off", self.ck))
            finally:
                print(cmd, error.__name__, self.cmd.calls, read.call_count)
        self.assertEqual(self.cmd.calls, [] if effect is None else [(*effect, {})])
        self.assertEqual(result["ok"], effect is not None)

for name, call in dict(abort=("abort", ()), estop=("state", (l.STATE_ESTOP,)),
                       machine_off=("state", (l.STATE_OFF,)), cycle_pause=("auto", (l.AUTO_PAUSE,)),
                       spindle_stop=("spindle", (l.SPINDLE_OFF,))).items():
    for exc in (OSError, l.error):
        setattr(Five, "test_r752_" + name + exc.__name__,
                lambda self,n=name,e=exc,c=call: self.check_one(n,e,c,n=="cycle_pause"))
setattr(Five, "test_r752_busy_spindle", lambda self: self.check_one("spindle_stop",l.error,None,True))
```

### test_codex752_replay.py

```python
from unittest.mock import patch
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
        self.enterContext(patch.multiple(g, _axis_joint_cache=None, _joint_jog_cache=None))
        self.controller(motion_mode=l.TRAJ_MODE_FREE)
        st = lf.raw_status(lf.current().stat)
        st.ini_filename = "/x/machine.ini"
        st.axis_mask = 7
        g._shared_status = _payload()
        g._cmd_lock = None
        old = g.link()
        def initial(path):
            if point == "unread":
                raise l.error("inifile.open failed")
            return File()
        st.joints = 3
        with patch.object(l, "ini", initial):
            new = lf.publish(st, self.cmd, old.err)
        self.assertIsNot(new, old)
        self.assertEqual(g._axis_joint_cache is None, point == "unread")
        g._active_jogs[1] = (1, 1, None, next(g._jog_gen), old)
        events = []
        poll = st.poll
        def polled():
            if point == "during":
                st.joint[1]["homing"] = 1
            if point == "mode":
                st.motion_mode = l.TRAJ_MODE_TELEOP
            events.append(("poll", st.joint[1]["homing"]))
            return poll()
        def ini(path):
            events.append(("open", len(self.stops())))
            return initial(path)
        if point == "before":
            st.joint[1]["homing"] = 1
        with patch.object(l, "ini", ini), \
                patch.object(st, "poll", polled):
            r = _run(g.handle_command({"cmd":"jog_stop", "axis":1}, True, self.writer.conn_key))
        print(point, events, st.joint[1]["homing"], self.stops(), r)
        self.assertEqual([e[0] for e in events], ["poll"])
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
        self.enterContext(patch.multiple(g, _ini_config=None, _machine_limits=None, _axis_joint_cache=None, _joint_jog_cache=None))
        st = lf.raw_status(lf.current().stat)
        st.ini_filename = "/x/machine.ini"
        with patch.object(l, "ini", lambda path: File()):
            self.assertTrue(self.jog(1)["ok"])
            self.assertIsNotNone(g._machine_limits)
            g._machine_limits = g._ini_config = None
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
        self.assertEqual(len(self.starts()), 1)
        self.assertFalse(recorded)
        if case in ("mixed", "still_bad", "expired"):
            self.assertEqual(r, {"ok":False, "error":g.SPEED_LIMIT_UNREAD})
            self.assertIsNone(self.owner(0))
        self.assertFalse([a for a in recorded if a[1] == 0])
    def test_r751_mixed(self): self.trial("mixed")
    def test_r751_missing(self): self.trial("missing")
    def test_r751_bad(self): self.trial("bad")
    def test_r751_expired(self): self.trial("expired")
    def test_r751_empty(self): self.trial("empty")
    def test_r751_still_bad(self): self.trial("still_bad")

```

### test_codex752_bounds.py

```python
import asyncio
from unittest.mock import patch
import test_stop_order as t

g, l = t.gateway, t.linuxcnc

class Bounds(t._Right):
    def probe(self, kind, val, expected, fail=None):
        is_jog = kind == "jog"
        raw = t.link_fixture.raw_status(t.current().stat)
        msg = ({"cmd":"jog_cont", "axis":0, "vel":50.0} if is_jog
               else {"cmd":"spindle_forward", "speed":500})
        where = (("DISPLAY","MAX_LINEAR_VELOCITY") if is_jog
                 else ("SPINDLE_0","MAX_FORWARD_VELOCITY"))
        class Ini:
            def __init__(self, path):
                pass
            def find(self, section, key):
                if fail == (section,key):
                    raise UnicodeDecodeError("utf-8", b"\xfc", 0, 1, "invalid start byte")
                return val if (section,key) == where else None
            def findall(self, *args):
                return []
        with patch.object(raw, "ini_filename", "/x/machine.ini", create=True), \
                patch.multiple(g, _machine_limits=None, _ini_config=None), patch.object(l,"ini",Ini):
            self.cmd.calls.clear()
            g._cmd_lock = None
            reply = asyncio.run(g.handle_command(msg, True, self.ck))
            sent = [a[3 if is_jog else 1] for n,a,k in self.cmd.calls if n == kind]
            print(kind, repr(val), fail, sent, reply, getattr(g._machine_limits, "unread", "-"))
            self.assertEqual(sent, expected)
            self.assertEqual(reply["ok"], bool(expected))

for kind in ("jog","spindle"):
    speed = 50 if kind == "jog" else 500
    cases = {
        "positive": ("7", [7.0], None),
        "absent": (None, [speed], None),
        "negative": ("-7", [], None),
        "malformed": ("bad", [], None),
        "infinite": ("inf", [], None),
        "nonfinite": ("NaN", [], None),
        "field_error": ("7", [], ("TRAJ","LINEAR_UNITS")),
        "after_jog": ("7", [7.0] if kind == "jog" else [], ("DISPLAY","DEFAULT_LINEAR_VELOCITY")),
        "later_error": ("7", [7.0], ("RS274NGC","SUBROUTINE_PATH")),
        "none_later_error": (None, [speed], ("RS274NGC","SUBROUTINE_PATH")),
    }
    for key,args in cases.items():
        setattr(Bounds, f"test_r752_{kind}_{key}",
                lambda self,k=kind,a=args:self.probe(k,*a))
```

### parser.py

```python
from pathlib import Path
import linuxcnc, tempfile

with tempfile.TemporaryDirectory() as d:
    p = Path(d) / 'test.ini'
    for value in (b'-7', b'bad', b'NaN', b'7', None):
        a = b'' if value is None else b'MAX_LINEAR_VELOCITY = '+value+b'\n'
        b = b'' if value is None else b'MAX_FORWARD_VELOCITY = '+value+b'\n'
        p.write_bytes(b'[DISPLAY]\n'+a+b'[SPINDLE_0]\n'+b+b'[RS274NGC]\nSUBROUTINE_PATH = /tmp/\xfc\n')
        ini = linuxcnc.ini(str(p))
        print(value, repr(ini.find("DISPLAY", "MAX_LINEAR_VELOCITY")),
              [ini.find(f"SPINDLE_{i}", "MAX_FORWARD_VELOCITY") for i in range(8)])
        try:
            print(ini.find("RS274NGC", "SUBROUTINE_PATH"))
        except Exception as exc:
            print(type(exc).__name__)
```
