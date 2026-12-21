# R750 · Schreibfenster und INI-Fehler · 21. Dezember 2026

Geprüft wurde `344258dc..b2e05580bdaedf5ba6f9ddbd7e8bbe7a36e4df3d`
in temporären Git-Auszügen. A war nur der Plan
`~/claude-work/admission/plan-3b2-v13.md` (SHA-256
`cc0740570e8ad1a14d81036843ea714dffa66f9d4421bb1d0b94334bd815d13f`).
Alle Befehle liefen gegen die Fake-Bindung. „Gesendet“ bedeutet hier,
dass der Gateway die Methode aufgerufen hat. Welche Wirkung Task zuließe,
ist damit offen. Keine Maschinenverbindung, LAN-Sim oder Gate-Übernahme.

## Grundlauf und Gegenproben

Mit dem Python der Gateway-Umgebung in `lcnc-gateway`. Wegen eines
Hängers bereits bei `asyncio.to_thread(lambda: 1)` liefen die isolierten
pytest-Prozesse außerhalb der Sandbox.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_admission_fields.py test_cal_gateway.py test_command_dispatch.py \
  test_feature_switches.py test_jog_admission.py test_link_ownership.py \
  test_start_coord.py test_tool_guard_gateway.py test_toolsetter_sync.py \
  test_tool_load_gateway.py test_write_right.py
```

- Im ersten Auszug fehlte `subroutines/probe_basic`, ein Kalibrierungsfall
  scheiterte. Nach Ergänzen von `subroutines` aus demselben Commit
  **835 Tests und 763 Untertests grün** in 47,87 s. In diesem Lauf zeichnete
  ein zusätzliches lokales Plugin über `sys.setprofile` vom `hold` bis
  `release` C-Aufrufe bei `imaged` auf. Unter anderem 428 Aufrufe von
  `os.write` mit `_coord_book_begin` im Stapel. Das zählt Schreibaufrufe,
  keine Wartezeiten. Die Sperrprobe unten prüft die Wartezeit getrennt.
- In einer zweiten Kopie die 25 Ersetzungslisten aus
  `~/claude-work/admission/d_mutants.py` per AST gelesen. Je Mutant vom
  Original ausgehend jedes Ersetzungspaar genau einmal angewandt, neuer
  pytest-Prozess mit `-x` und den betroffenen Dateien aus obiger Liste.
  **25/25 rot** mit Exit 1 und FAILED, SUBFAILED oder ERROR einschließlich
  der Prüfung am Testende. Danach `gateway.py` bytegleich zum Original.
- Die [Gegenproben aus R749](maschinentag.r749.codex-probes.md) zu
  Speichersperre, Einheiten und erster fehlgeschlagener KINS-Lesung
  samt Kontrollen liefen wie erwartet. Der separate RFL-Versuch zeigt
  weiterhin `spindle` bei ERROR, dann `mode(AUTO)` und `auto`. Dieser
  Fall gehört zu A v13 Punkt 1.
- Q750-3 zusätzlich mit `TheWritersOwnStatus.write` geprüft. In der
  Funktion zuerst `st.poll()` bei `self.stat.fails = True` ausgeführt,
  `linuxcnc.error` geprüft, dann `_coord_config(gateway.link())`.
  Ein Pollversuch, ein Öffnen, Ergebnis `(False, frozenset({"M6"}), 1.0)`.
  Bei stets stehendem Modell zeigte der Aufrufstapel des echten
  Importwegs den Poll aus `gateway.py:4879`, Save/Add aus
  `10195,10212`, Delete/Renumber davor zusätzlich `13709` bzw. `13761`.
  In allen fünf Kontrollen folgte genau ein Reload.

## MT-I210 · Kalte Grenzen und der Fehlertyp des Parsers

Nur der INI-Parser wurde zusätzlich lokal mit der installierten Bindung
`linuxcnc-uspace 1:2.9.4-2+deb13u1` geprüft. Der folgende Aufruf liest
einen garantiert fehlenden Pfad. Er legt keine Status- oder Befehlskanäle an.

```python
import linuxcnc
import tempfile

with tempfile.TemporaryDirectory() as d:
    try:
        linuxcnc.ini(d + "/no-such-ini.ini")
    except Exception as exc:
        print(linuxcnc.version, repr(exc), type(exc).__mro__, isinstance(exc, OSError))
```

Ergebnis `2.9.4`, `inifile.open(…) failed`, `linuxcnc.error` →
`RuntimeError` → `Exception`, `isinstance(exc, OSError) == False`.
Zur Einordnung siehe [Python-Schnittstelle 2.9, INI-Lesung](https://linuxcnc.org/docs/2.9/html/config/python-interface.html)
und [Bindung 2.9.4, Ini_init](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L104-L116)
sowie [Fehlerklasse](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L2416).
Beide Stellen auch im lokalen Quellauszug unter
`~/claude-work/bg/upstream-2.9.4/src/emc/usr_intf/axis/extensions/` geprüft.

| Cold, beide Caches leer | OSError | linuxcnc.error | Nur Fangliste in Kopie ergänzt |
|---|---|---|---|
| abort | `abort()` | kein Aufruf | `abort()` |
| estop | `state(1)` | kein Aufruf | `state(1)` |
| machine_off | `state(3)` | kein Aufruf | `state(3)` |

An beiden Köpfen jeweils 3 rot, 3 grün. Am alten Kopf nur die Klasse
`Cold` mit den Modul-Hooks übernehmen. Am neuen Kopf in einer separaten
Kopie ausschließlich in `_declared_var_numbers` die Fangliste um
`linuxcnc.error` erweitert, dann 6/6 grün. Das ist eine Eingrenzung.
Die Wartezeit auf eine Datei am Stopppfad bleibt damit möglich.

## MT-I209 Rest und MT-I211 · Ergebnisse

Für die INI-Fälle sind die Payload-Grenzen schon im Speicher. Das trennt
die Entscheidung im Schreibfaden vom früheren Abbruch in `Cold`.
`before` setzt die Quelle beim ersten Öffnen vor dem Bild auf READING,
`after` beim ersten Öffnen danach. Die Kontrolle bleibt IDLE.

| Fall | Kontrolle | before | after | Öffnen nach dem Bild bei after |
|---|---|---|---|---|
| Cycle Start | auto | abgelehnt | auto, ok | 5 |
| Step | auto | abgelehnt | auto, ok | 5 |
| Jog | jog | abgelehnt | jog(1, 0, 0, 5.0), ok | 2 |

Die erste Meldung für Start/Step kommt von `_parse_kins_decl` über
`_kins_is_switchable → _decl_facts → _controller_read`. Beim Jog ist
es `_axis_joint_map` über `_sl_mapping → _sl_pairs → _sl_states`.
Die Zählung ist ein Befund an diesem Kopf, das Testziel ist null
Dateizugriffe nach dem endgültigen Bild. Der Test erhält das bisherige
Verhalten bei IDLE. Falls ein unbekannter Zustand künftig ausdrücklich
sperrt, ist diese Positivannahme entsprechend anzupassen.

Bei `Trace` ist nur die temporäre Logdatei für `coord.booked` gesperrt.
Ein zweiter Deskriptor hält die echte Dateisperre. Der Handler arbeitet
mit seinem normalen Zeitbudget. Die Uhr reicht jeden Schlaf mit seiner
ursprünglichen Dauer durch. Beim ersten Schlaf im Fall `after` wechselt
die Quelle auf READING. Nach 19 Schlafaufrufen und 20,28 ms seit dem
Filtereintritt erreicht `G10 L2 P1 X1` die Fake-Bindung, `ok: true`,
`AGED_WAITS == []`. Ohne Wechsel ebenfalls 19 Schlafaufrufe, 20,44 ms.
Bei READING vor dem Auftrag weder Wartezeit noch Aufruf. Zeiten sind
Einzelwerte. Entscheidend ist die Reihenfolge.

## Ausführbare Gegenprobe

Den folgenden Block in einem frischen Auszug unter
`lcnc-gateway/test_codex750.py` ablegen. Aufruf im selben Verzeichnis
mit `python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q test_codex750.py -k test_r750_ -s --tb=short`.
An `b2e05580` **13 rot, 5 grün**. Auch eine Kontrolle mit korrektem
Befehl wird rot, wenn die unerlaubte Wartezeit auftritt.

```python
import fcntl
import logging
import tempfile
import time
import types
from contextlib import contextmanager
from unittest.mock import patch

import gateway as g
import lcnc_trace as trace
import link_fixture as lf
import linuxcnc as l
import test_command_dispatch as cd
import test_jog_admission as jog
import test_start_coord as start

setUpModule = cd.setUpModule
tearDownModule = cd.tearDownModule


@contextmanager
def unreadable(st, point):
    counts = [0, 0]

    def ini(path):
        mine = getattr(g._writing, "mine", None)
        if mine is not None:
            after = mine[1].imaged
            counts[int(after)] += 1
            if point == ("after" if after else "before") and counts[int(after)] == 1:
                st.interp_state = l.INTERP_READING
        raise l.error("inifile.open failed")

    names = ("_kins_decl_cache", "_coord_without_homing_cache",
             "_spindle_before_homing_cache", "_joint_jog_cache",
             "_axis_joint_cache", "_servo_period_cache", "_coord_cfg")
    with patch.multiple(g, _machine_limits=g.MachineLimits(), **dict.fromkeys(names)), patch.object(l, "ini", ini):
        yield
    # Die lokale Assertion unten übernimmt die Prüfung der gemeldeten Stellen.
    waits = lf.AGED_WAITS[:]
    lf.AGED_WAITS.clear()
    print(point, counts, waits[:1])
    assert counts[0] > 0
    assert not counts[1] and not waits


class Auto(start.TestTheStoresWaitComesBeforeTheImage):
    def trial(self, action, point):
        self.confirm()
        self.order.clear()
        self.ctl.calls.clear()
        st = self.conn.stat
        st.task_mode, st.interp_state = l.MODE_AUTO, l.INTERP_IDLE
        st.joint = tuple({"homing": 0} for _ in range(9))
        st.ini_filename = "/tmp/unreadable.ini"
        with patch.multiple(g, **self.gates), unreadable(st, point):
            result = self.send(self.start(action))
            print(action, point, st.interp_state, self.writes(), result.get("ok"))
            self.assertEqual(bool(self.writes()), point != "before")


class Move(jog._SL):
    def trial(self, point):
        st = lf.current().stat
        with unreadable(st, point):
            result = self.jog(1)
            print("jog", point, st.interp_state, self.jog_writes(), result)
            self.assertEqual(bool(self.jog_writes()), point != "before")


class Trace(cd.TestHandlerExecution):
    def trial(self, point):
        cmd = self._rcs()
        st = lf.current().stat
        started, writes, sleeps = [], [], []
        if point == "before":
            st.interp_state = l.INTERP_READING

        def mdi(line):
            dt = round(1000 * (time.monotonic() - started[0]), 2) if started else None
            writes.append((line, st.interp_state, dt))
        cmd.mdi = mdi

        def select(record):
            if (record._trace_tag == "coord.booked" and not writes
                    and getattr(g._writing, "mine", None) is not None):
                started.append(time.monotonic())
                return True
            return False

        def nap(seconds):
            sleeps.append(seconds)
            if point == "after":
                st.interp_state = l.INTERP_READING
            time.sleep(seconds)

        with tempfile.TemporaryDirectory() as d, open(d + "/lock", "w") as lock:
            h = trace.CoordinatedFileHandler(d + "/trace", d + "/lock",
                                             max_bytes=100000, backups=1, report_prefix="gateway")
            h.addFilter(select)
            logger = logging.Logger("r750", logging.INFO)
            logger.addHandler(h)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            clock = types.SimpleNamespace(**{**vars(time), "sleep": nap})
            try:
                with patch.object(trace, "_logger", logger), patch.object(trace, "time", clock):
                    r = self._send({"cmd": "mdi", "text": "G10 L2 P1 X1"})
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
                h.close()
        print("trace", point, len(sleeps), writes, lf.AGED_WAITS, r)
        self.assertEqual(bool(writes), point != "before")
        self.assertFalse(sleeps, "trace waited before mdi")


for p in ("control", "before", "after"):
    for a in ("start", "step"):
        setattr(Auto, f"test_r750_{a}_{p}", lambda self, a=a, p=p: self.trial(a, p))
    for cls in (Move, Trace):
        setattr(cls, f"test_r750_{p}", lambda self, p=p: self.trial(p))
del cls


class Cold(cd.TestHandlerExecution):
    def trial(self, name, exc):
        cmd = self._rcs()
        lf.current().stat.ini_filename = "/x/machine.ini"
        with patch.multiple(g, _machine_limits=None, _ini_config=None), \
                patch.object(l, "ini", side_effect=exc("inifile.open failed")):
            try:
                reply = self._send({"cmd": name})
            finally:
                print("cold", name, exc.__name__, cmd.calls)
        self.assertTrue(reply["ok"])
        self.assertIn("abort" if name == "abort" else "state", [n for n, a, k in cmd.calls])


for name in ("abort", "estop", "machine_off"):
    for exc in (OSError, l.error):
        setattr(Cold, f"test_r750_{name}_{exc.__name__}",
                lambda self, n=name, e=exc: self.trial(n, e))
```
