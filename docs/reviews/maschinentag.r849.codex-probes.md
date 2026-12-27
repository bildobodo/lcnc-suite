# R849 · Start ab Zeile über den direkten Handler und die Sequenz

Stand `13d2a83e973f74051b0b10d4e40a1ce44f236814`. Eigener Export mit der Fake-Bindung des Projekts. Die Tests stellen die geänderten Statuswerte ein und prüfen die an die Bindung gesendeten Befehle. Sie belegen weder den Auslöser einer solchen Änderung an einer Maschine noch eine reale Bewegung. Eine zweite Exportkopie dient der Ursachenprüfung.

## Unterschied zwischen den beiden Startwegen

`ViaHandler` verwendet den Handler mit der im Dialog angebotenen Bestätigung `unchecked`, der originalen Startfreigabe, dem Schreibthread und der Spindelrücknahme. Die Testumgebung ersetzt u. a. Datei, Vorschau und Werkzeugsetzer-Synchronisation. Die Werkzeugnummer ist anfangs 5, der Werkzeugversatz in Z beträgt +45 mm, G54 ist aktiv und Maschinen-Z schon 0. Es gibt weder Vormessung noch XY-Einstieg. Nur die Variante mit Sequenz sendet `safe_z=true`. Dadurch ändert sich der Weg der Zulassung, ohne dass eine Z-Bewegung erforderlich ist.

Der Test ändert jeweils einen Wert direkt nach dem Vorwärtsbefehl der Spindel. `1` steht für Vorwärts und `0` für AUS. Als Endurteil dient beim Direktstart die Antwort, in der Sequenz der abschließende Phasenstatus.

| Änderung | Direkt am Kopf | Sequenz am Kopf | Beide in der Kontrollkopie |
| --- | --- | --- | --- |
| Keine | `[1, 'auto']` | `[1, 'auto']` | `[1, 'auto']` |
| T5 auf T6 bei gleichem Versatz | `[1, 'auto']` | `[1, 0]` | `[1, 0]` |
| Werkzeug-Z von +45 auf +65 | `[1, 'auto']` | `[1, 0]` | `[1, 0]` |
| G92-Z von 0 auf 10 | `[1, 'auto']` | `[1, 0]` | `[1, 0]` |
| Werkzeugnummer ungelesen | `[1, 'auto']` | `[1, 0]` | `[1, 0]` |

Die vier betroffenen Direktstarts meldeten `{"ok": true, "auto": "written", "toolsetter": null}`. Dieselben zehn Fälle mit der originalen Methode `_bulk.run_start_check` ergaben dieselbe Verteilung. Der Prüfstand behält seine fiktive Programmdatei und die simulierte Veröffentlichung.

## Programmeinheit bei der Einstiegsfahrt

`Units` führt die Sequenz mit Maschineneinheit mm und anfangs `program_units=2` aus. `moved_before` gibt den neuen Status unmittelbar vor der Übergabe der XY-Zeile an den Schreibthread vor. `at_entry` simuliert die Ankunft in der Einheit der Zeile. Bei ungelesener Einheit wird zugunsten des Starts ein passender Millimeterpunkt angenommen. Die Kontrolle verlangt in den beiden Zweifelsfällen einen Abbruch **vor** der XY-Zeile.

| XY-Zeile | Status beim Schreiben | Kopf | Kontrollkopie |
| --- | --- | --- | --- |
| Ohne Einheitenwort | mm | AUTO | AUTO |
| G20 | mm | AUTO | AUTO |
| G21 | Zoll | AUTO | AUTO |
| Ohne Einheitenwort | auf Zoll gewechselt | XY gesendet, erst danach Ablehnung | keine XY-Zeile |
| Ohne Einheitenwort | ungelesen | XY und AUTO | keine XY-Zeile |

Beim Einheitenwechsel empfing die Bindung `['G53 G0 Z0', 'G90 G0 X1.0000 Y2.0000']`. Die vorgegebene Ankunft bei 25,4/50,8 mm lieferte `X at 25.400, expected 1.000`. Die Kontrollkopie sandte nur `G53 G0 Z0`. Die ausdrücklich gesetzten G20 und G21 bleiben möglich.

## Wiederholung

Im Export unter `lcnc-gateway/q849.py` ablegen und dort mit `python3 -m pytest -qs -o addopts= q849.py` ausführen. Am Kopf **6 rot und 9 grün**, in der Kontrollkopie **15 grün**.

```python
import unittest
from unittest.mock import patch
import test_rfl_spindle_gateway as m

CONTROLLER_RESTS = True
g = m.gateway
guard, basis = g._start_guard, g._basis_admit

def v(z):
    return (0., 0., z) + (0.,)*6

class ViaHandler(unittest.TestCase):
    def trial(self, name, seq, change):
        t = m.TestTheMachineAtEachStep()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.enterContext(patch.multiple(g, _start_guard=guard, _basis_admit=basis))
        t.st.position = v(0.)
        msg = t.start("rfl", spindle_dir="forward", spindle_speed=1000)
        if seq:
            msg.update(safe_z=True)
        ask = t.send(msg)["ask"]
        msg.update(consent=dict(ask_id=ask["ask_id"], kind="unchecked"))
        seen = []
        def on_spindle():
            seen.append(True)
            for key, val in change.items():
                setattr(t.st, key, val)
        t.at_spindle = on_spindle
        async def go():
            r = await g.handle_command(msg, True, t.key)
            if g._rfl_task is not None:
                await g._rfl_task
                r = g._rfl_status
            await t.polls(.3)
            return r
        r = m.start._run(m.with_poller(t.ctl, go()))
        print("CASE", name, seq, r, t.sent, flush=True)
        self.assertEqual(seen, [True])
        self.assertEqual((r["ok"], t.sent), (not change, [m.FWD, m.OFF if change else "auto"]))

for seq in (False, True):
    for name, change in (("same", {}), ("other_tool", dict(tool_in_spindle=6)),
                         ("g92", dict(g92_offset=v(10))), ("length", dict(tool_offset=v(65))),
                         ("lost_tool", dict(tool_in_spindle=None))):
        setattr(ViaHandler, f"test_{name}_{seq}", lambda self, n=name, s=seq, c=change: self.trial(n,s,c))

class Units(unittest.TestCase):
    def trial(self, name, prefix, new, mode="same"):
        t = m.TestTheMachineAtEachStep()
        self.addCleanup(t.doCleanups)
        entry = dict(x=1., y=2., wcs=None, units=prefix)
        t.prepare = lambda way: lambda: g._rfl_sequence(2, 0, True, "forward", 1000, entry)
        line = (prefix+" " if prefix else "") + "G90 G0 X1.0000 Y2.0000"
        active = {"G20": 1, "G21": 2}.get(prefix, new)
        scale = 25.4 if active == 1 else 1.
        arrival = dict(program_units=active, position=(scale, 2*scale)+(0.,)*7)
        r = t.moved_before(line, first=dict(program_units=2), stat=dict(program_units=new), at_entry=arrival)
        print("CASE", name, r, t.sent, flush=True)
        if mode == "refuse":
            self.assertEqual((r["ok"], t.sent), (False, ["G53 G0 Z0"]))
        else:
            self.assertEqual((r["ok"], t.sent), (True, ["G53 G0 Z0", line, m.FWD, "auto"]))

    def test_modal_mm(self):
        self.trial("modal_mm", None, 2)

    def test_named_inch(self):
        self.trial("named_inch", "G20", 2)

    def test_named_mm(self):
        self.trial("named_mm", "G21", 1)

    def test_modal_changed(self):
        self.trial("modal_changed", None, 1, "refuse")

    def test_modal_unread(self):
        self.trial("modal_unread", None, None, "refuse")
```

Für die Wiederholung mit der Originalmethode die Klasse `Units` weglassen und die folgenden zwei Zeilen ergänzen. Am Kopf 4 rot und 6 grün, mit Kontrolländerung 10 grün. Diese Wiederholung zählt dieselben zehn Fälle.

```diff
@@ -6,0 +7 @@
+actual_check = g._bulk.run_start_check
@@ -17,0 +19 @@
+        self.enterContext(patch.object(g._bulk, 'run_start_check', actual_check))
```

## Diagnostische Änderung

Nur an `gateway.py` der separaten Kopie. Der Versuch wählt bei unklarer Einheit die Ablehnung vor der XY-Zeile. Er untersucht die beiden Ursachen und ist kein vollständiger Produktpatch für alle Varianten und Fehlermeldungen.

```diff
@@ -13676 +13676,8 @@
-            ok, why = await _rfl_mdi_step(_rfl_entry_mdi(place[0]), timeout_s=120.0, admit=step_admit)
+            def entry_admit():
+                why = step_admit()
+                if not why and not place[0].get("units"):
+                    if _PROGRAM_UNITS.get(safe_get("program_units", None)) != place[1]:
+                        return "Entry unit not confirmed"
+                return why
+
+            ok, why = await _rfl_mdi_step(_rfl_entry_mdi(place[0]), timeout_s=120.0, admit=entry_admit)
@@ -16433,0 +16441,8 @@
+        link().stat.poll()
+        held_frame = _rfl_frame()
+        if held_frame is None:
+            return {"ok": False, "error": _RFL_FRAME_UNREAD}
+
+        def direct_admit():
+            return run_admit() or _rfl_frame_refusal(_rfl_frame(), held_frame)
+
@@ -16435 +16450 @@
-            await _rfl_start_run(start_line, spindle_dir, spindle_speed, _basis_admit(basis, run_admit), sctx,
+            await _rfl_start_run(start_line, spindle_dir, spindle_speed, _basis_admit(basis, direct_admit), sctx,
```

## Regressionsprüfung am unveränderten Kopf

- 74/74 Gegenproben R844 bis R848 bestanden. R844 verwendet einen fortlaufenden Reader (`self.reader.ticks = True`). R845 enthält die in R846 dokumentierte Anpassung an `z_place`.
- `test_rfl_guard.py`, `test_rfl_spindle_gateway.py`, `test_start_coord.py`, `test_watchdog_compensation.py` und `test_wcs_records_gateway.py` bestanden mit 254 Tests und 558 Untertests.
- `git diff --check 882558bf..13d2a83e` sauber.
