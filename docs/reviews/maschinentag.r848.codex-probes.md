# R848 · Start ab Zeile mit und ohne ausdrückliche Wahl des Werkstücksystems

Stand `b4bbabf0e10f0208eb4d4632bb0d0cc7af65dbcb`, eigener Export. Die 16 Fälle rufen die Hintergrundsequenz mit der vorhandenen Fake-Bindung aus `test_rfl_spindle_gateway.py` auf. Die Fälle geben STAT-Änderungen vor und prüfen die ausgehenden Befehle und den Phasenstatus. Sie messen weder die Häufigkeit solcher Änderungen noch den Weg, auf dem sie an einer Maschine zustande kommen.

## Messpunkte und Ergebnisse

Ausgangslage ist G54 mit T5, Werkzeug-Z +45 mm, G5x und G92 null, sofern der Fall nichts anderes setzt. Die Fake-Bindung meldet nach der Einstiegszeile Maschinen-X/Y 15/25 und Maschinen-Z 0. `at_entry` verändert den Status nach Ausgabe der XY-Zeile, vor der ersten Ankunftsprüfung. `late` verändert ihn erst in `moved_before("auto")` unmittelbar vor dem Schreiben von AUTO. Die Marke `G53 G0 Z0` in den übrigen Fällen dient nur der Synchronisation des Testhelfers. Der veränderte Status kommt dort erst mit `at_entry`.

| Fall | Fälle | Kopf | Kontrollkopie |
| --- | ---: | --- | --- |
| G54 schon aktiv und nochmals genannt, bei Ankunft G5x-Z bzw. G92-Z von 0 auf 10, mit Vormessung | 2 | beide AUTO | beide Abbruch und Flag zurückgenommen |
| G54 genannt, Werkzeug-Z 45 auf 70, ohne Vormessung | 1 | AUTO | Abbruch vor der Spindel |
| Wechsel auf G55, zusätzlich G92-Z 0 auf 10 bzw. Werkzeug-Z 45 auf 70 | 2 | beide AUTO | beide Abbruch vor der Spindel |
| T5 auf T6 bei +45, bei Ankunft bzw. vor AUTO, ohne Vormessung | 2 | beide AUTO | Abbruch bei Ankunft bzw. eigenes AUS vor AUTO |
| T5 auf T6 bei Nullvektor, ohne genannte Nummer des Werkstücksystems, vor AUTO | 1 | AUTO | eigenes AUS, kein AUTO |
| G54 modal, nur G5x-Z oder Werkzeug-Z bei Ankunft geändert | 2 | beide Abbruch | ebenso |
| Werkzeug-Z spät geändert ohne Vormessung bzw. T6 statt des vorgemessenen T5 vor AUTO | 2 | beide eigenes AUS, kein AUTO | ebenso |
| G54 unverändert mit T5 bzw. T0, gewollter Wechsel auf G55 mit bzw. ohne Vormessung | 4 | viermal AUTO | ebenso |

G55 der Kontrollfälle hat G5x 40/10/10 und 90° XY-Drehung. Der angefahrene Maschinenpunkt 15/25 ergibt so wieder das geforderte Werkstück-X/Y 15/25. Die Fälle mit Vormessung prüfen bei Ablehnung zusätzlich `#3116=0`.

Zwei beobachtete Befehlsfolgen, mit `1` für Vorwärts und `0` für AUS, zeigen die unterschiedliche Stelle der Ablehnung.

```text
g54_named
Kopf       ['T5 M600', '#3116=5', 'G53 G0 Z0', 'G54 G90 G0 X15.0000 Y25.0000', 1, 'auto']
Kontrolle  ['T5 M600', '#3116=5', 'G53 G0 Z0', 'G54 G90 G0 X15.0000 Y25.0000', '#3116=0']
tool_at_auto
Kopf       ['G53 G0 Z0', 'G54 G90 G0 X15.0000 Y25.0000', 1, 'auto']
Kontrolle  ['G53 G0 Z0', 'G54 G90 G0 X15.0000 Y25.0000', 1, 0]
```

Am Kopf waren **8 von 16 rot**, in der isolierten Kontrolle **16 von 16 grün**. Die 58 früheren Gegenproben R844 bis R847 waren in beiden Kopien grün. Am unveränderten Kopf bestanden außerdem `test_rfl_guard.py`, `test_rfl_spindle_gateway.py`, `test_start_coord.py`, `test_watchdog_compensation.py` und `test_wcs_records_gateway.py` zusammen mit 250 Tests und 418 Untertests.

## Wiederholung

In einem Export unter `lcnc-gateway/q848.py` ablegen und in diesem Verzeichnis mit `python3 -m pytest -qs -o addopts= q848.py` ausführen.

```python
import unittest
import test_rfl_spindle_gateway as m
CONTROLLER_RESTS = True

def v(z):
    return (0., 0., z) + (0.,)*6

class Check(unittest.TestCase):
    def trial(self, name, wcs="G54", pre=0, first=None, arrival=None, late=None, ok=False):
        t = m.TestTheMachineAtEachStep()
        self.addCleanup(t.doCleanups)
        entry = dict(x=15., y=25., wcs=wcs, units=None)
        t.prepare = lambda way: lambda: m.gateway._rfl_sequence(2, pre, True, "forward", 1000, entry)
        write = "auto" if late else "G53 G0 Z0"
        r = t.moved_before(write, first=first, at_entry=arrival, stat=late)
        print("CASE", name, r, t.sent, flush=True)
        line = ((wcs + " ") if wcs else "") + t.SEQUENCE[3]
        sent = [*t.SEQUENCE[0 if pre else 2:3], line]
        if ok:
            sent += [m.FWD, "auto"]
        else:
            if late:
                sent += [m.FWD, m.OFF]
            if pre:
                sent += ["#3116=0"]
        self.assertEqual((r["ok"], t.sent), (ok, sent))

def case(name, **kw):
    setattr(Check, "test_" + name, lambda self: self.trial(name, **kw))

tool6 = dict(tool_in_spindle=6)
length = dict(tool_offset=v(70))
base = dict(g5x_offset=v(10))
shift = dict(g92_offset=v(10))
switch = dict(g5x_index=2, g5x_offset=(40., 10., 10.) + (0.,)*6, rotation_xy=90.)
case("same", ok=True)
case("empty", first=dict(tool_in_spindle=0, tool_offset=v(0)), ok=True)
case("switch", wcs="G55", arrival=switch, ok=True)
case("switch5", pre=5, wcs="G55", arrival=switch, ok=True)
case("tool_at_auto", late=tool6)
case("tool_modal_zero", wcs=None, first=dict(tool_offset=v(0)), late=tool6)
case("tool_at_arrival", arrival=tool6)
case("tool_measured", pre=5, late=tool6)
case("length_named", arrival=length)
case("length_modal", wcs=None, arrival=length)
case("length_late", late=length)
case("length_switch", wcs="G55", arrival={**switch, **length})
case("g54_named", pre=5, arrival=base)
case("g54_modal", pre=5, wcs=None, arrival=base)
case("g92_named", pre=5, arrival=shift)
case("g92_switch", pre=5, wcs="G55", arrival={**switch, **shift})
```

## Diagnostische Änderung

Nur in einer zweiten temporären Kopie auf `gateway.py` angewandt. Sie trennt die vom Einstieg beabsichtigte WCS-Wahl von den übrigen Änderungen. Sie verwendet für beide Ablehnungen dieselbe Meldung. Für die Produktfassung ist eine eigene Werkzeugmeldung und die bestehende Prüfung `tool_proof.spindle_read` sinnvoll.

```diff
@@ -13206,0 +13207 @@
+    number: int
@@ -13242 +13243,4 @@
-    return _RflFrame(int(fixture), g5x, g92, tool, float(turn))
+    number = safe_get("tool_in_spindle", None)
+    if number is None:
+        return None
+    return _RflFrame(int(number), int(fixture), g5x, g92, tool, float(turn))
@@ -13254 +13258,9 @@
-    if (used is not None and not frame.same(used)) or (entry.get("wcs") and frame.fixture != _G5X_MAP[entry["wcs"]]):
+    if used is not None:
+        if frame.number != used.number:
+            return False, _RFL_FRAME_CHANGED
+        if entry.get("wcs") and used.fixture != frame.fixture:
+            if not _same_vector(frame.tool, used.tool) or not _same_vector(frame.g92, used.g92):
+                return False, _RFL_FRAME_CHANGED
+        elif not frame.same(used):
+            return False, _RFL_FRAME_CHANGED
+    if entry.get("wcs") and frame.fixture != _G5X_MAP[entry["wcs"]]:
@@ -13662 +13674 @@
-            ok, why = _rfl_entry_reached(*place, used=None if place[0].get("wcs") else at_line[0])
+            ok, why = _rfl_entry_reached(*place, used=at_line[0])
```
