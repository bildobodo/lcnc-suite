# R847 · Werkzeugversatz und XY-Einstieg beim Start ab Zeile

Stand `ce410e03003cd74171cf9f6a4f9a0be1ecb0f48e`. Separater Export mit Fake-Controller. Die Tests verändern die nächste STAT-Lesung an derselben Stelle wie `TestTheMachineAtEachStep.moved_before`. Sie prüfen die Sequenz ab der Vormessung mit den echten Freigaben und protokollieren die Befehle an der Bindung. Sie führen weder echte Werkzeugwechsel noch echte Bewegungen aus. Die Änderung der STAT-Felder wird vorgegeben. Die Proben machen keine Aussage darüber, auf welchem Weg oder wie häufig sie an der Maschine eintritt.

## Ergebnis

| Gegenprobe | Fälle | Kopf | Isolierte Kontrolle |
| --- | ---: | --- | --- |
| T5 mit Z +45 nach M600, dann −45 vor Flag, G53, XY, Spindelphase oder AUTO | 5 | alle bis AUTO | Abbruch vor dem jeweiligen Schritt |
| Umgekehrt −45 zu +45 vor AUTO | 1 | AUTO | Abbruch |
| Synthetischer Grenzfall Z = 5e−7, später 0 oder ungelesen | 2 | beide AUTO | Abbruch |
| Z unverändert +45 oder −45, Z auf 44,9 geändert, XY um 1 verschoben | 4 | zwei erlaubte Starts, zwei Ablehnungen | ebenso |
| Nach dem Einstieg `rotation_xy` auf 90° bzw. Werkzeug-X auf 5, je vor Spindelphase und AUTO | 4 | alle AUTO | Abbruch |
| G5x- bzw. G92-Vektor nicht lesbar, je vor Spindelphase und AUTO | 4 | alle AUTO | Abbruch |
| Explizites G54 bei X15 Y25 beibehalten | 1 | AUTO | AUTO |
| Explizites G54, vor AUTO G55 mit X-Offset 10 und Maschinen-X 25 | 1 | AUTO | Spindel AUS, `#3116=0`, kein AUTO |

Insgesamt **17 rot, 5 grün**, in der diagnostischen Kopie **22 grün**. Die Fälle vor der Spindelphase benutzen die Marke `FWD` der vorhandenen Fixture. Auch der Wechsel nach MANUAL kann diese numerische Marke treffen. Die Fälle unmittelbar vor `auto` sind davon unabhängig.

## Wiederholung

Im exportierten `lcnc-gateway/` als `q847.py` ablegen und mit `python3 -m pytest -qs -o addopts= q847.py` ausführen.

```python
import unittest
import test_rfl_spindle_gateway as m
CONTROLLER_RESTS = True

def tool(z, x=0.):
    return (x, 0., z) + (0.,)*6

class Check(unittest.TestCase):
    def trial(self, name, write, initial, changed, expect):
        t = m.TestTheMachineAtEachStep()
        setup = t.setUp
        def start():
            setup()
            t.st.rotation_xy = 0.
            t.st.tool_offset = tool(initial)
        t.setUp = start
        self.addCleanup(t.doCleanups)
        r = t.moved_before(write, stat=changed)
        print("CASE",name,"before",write,r,t.sent,flush=True)
        if expect:
            self.assertTrue(r["ok"])
            self.assertEqual(t.sent,t.SEQUENCE)
            return
        self.assertFalse(r["ok"])
        index = t.SEQUENCE.index(write)
        back = ([m.OFF] if index == 5 else []) + (["#3116=0"] if index > 1 else [])
        self.assertEqual(t.sent[:index], t.SEQUENCE[:index])
        self.assertCountEqual(t.sent[index:], back)

def case(name, write, changed, initial=45., expect=False):
    setattr(Check,"test_"+name, lambda self: self.trial(name,write,initial,changed,expect))

for i, line in enumerate(m.TestTheMachineAtEachStep.SEQUENCE[1:]):
    case("flip"+str(i), line, dict(tool_offset=tool(-45.)))
case("negative_kept", "auto", dict(tool_offset=tool(-45.)), initial=-45., expect=True)
case("negative_flipped", "auto", dict(tool_offset=tool(45.)), initial=-45.)
case("positive_kept", "auto", dict(tool_offset=tool(45.)), expect=True)
case("other_length", "auto", dict(tool_offset=tool(44.9)))
case("lost_length", "auto", dict(tool_offset=None), initial=5e-7)
case("cancelled_length", "auto", dict(tool_offset=tool(0.)), initial=5e-7)
for i, line in enumerate([m.FWD, "auto"]):
    case("turn"+str(i),line,dict(rotation_xy=90.))
    case("tool_x"+str(i),line,dict(tool_offset=tool(45.,5.)))
    case("no_wcs"+str(i),line,dict(g5x_offset=None))
    case("no_g92"+str(i),line,dict(g92_offset=None))
case("jog","auto",dict(position=(15.,26.)+(0.,)*7))

class ExplicitFixture(unittest.TestCase):
    def check(self, switch):
        t = m.TestTheMachineAtEachStep()
        self.addCleanup(t.doCleanups)
        setup = t.setUp
        def start():
            setup()
            t.st.g5x_index, t.st.rotation_xy = 1, 0.
            mdi = t.cmd.mdi
            def reach(line):
                mdi(line)
                if line.startswith("G54 G90"):
                    t.st.position = (15.,25.)+(0.,)*7
            t.cmd.mdi = reach
        t.setUp = start
        entry = dict(x=15., y=25., wcs="G54", units=None)
        t.prepare = lambda way: lambda: m.gateway._rfl_sequence(2,5,True,"forward",1000,entry)
        changed = dict(g5x_index=2, g5x_offset=(10.,)+(0.,)*8,
                       position=(25.,25.)+(0.,)*7) if switch else {}
        r = t.moved_before("auto", stat=changed)
        print("CASE G54",switch,r,t.sent,flush=True)
        self.assertIn("G54 G90 G0 X15.0000 Y25.0000", t.sent)
        self.assertEqual(r["ok"], not switch)
        if switch:
            self.assertNotIn("auto",t.sent)
            self.assertCountEqual(t.sent[-2:], [m.OFF,"#3116=0"])
        else:
            self.assertIn("auto", t.sent)

    def test_confirmed_g54(self):
        self.check(False)

    def test_g55_looks_the_same(self):
        self.check(True)
```

## Kontrolle der Ursachen

Diese Änderungen wurden nur in einer zweiten temporären Kopie von `gateway.py` geprüft. Sie dienen der Eingrenzung. Für eine Übernahme wären insbesondere die Zulassung von Koordinatenrahmen, die Fälle mit nur einem Achswort und das Verhalten bei nicht verfügbaren Feldern mit der übrigen Suite abzugleichen.

```diff
@@ -13204,7 +13204,14 @@
     On the poll its caller made."""
-    g5x = safe_get("g5x_offset", None) or (0.0,) * 9
-    g92 = safe_get("g92_offset", None) or (0.0,) * 9
+    g5x = safe_get("g5x_offset", None)
+    g92 = safe_get("g92_offset", None)
     pos = safe_get("position", None)
-    if not pos:
+    tool = safe_get("tool_offset", None)
+    rot = safe_get("rotation_xy", None)
+    if entry.get("wcs") and safe_get("g5x_index",None) != _G5X_MAP[entry["wcs"]]:
+        return False, "another fixture"
+    if not (pos and g5x and g92 and tool) or rot is None:
         return False, "no position from STAT"
+    x, y = (float(pos[i]) - float(g5x[i]) - float(tool[i]) for i in (0, 1))
+    a = math.radians(rot)
+    work = (x*math.cos(a) + y*math.sin(a), y*math.cos(a) - x*math.sin(a))
     scale = 1.0
@@ -13219,5 +13226,6 @@
             continue
-        expected = finite_float(val) * scale + float(g5x[i]) + float(g92[i])
-        if not abs(float(pos[i]) - expected) <= tol:        # a NaN is no place either
-            return False, f"{key.upper()} at {float(pos[i]):.3f}, expected {expected:.3f}"
+        expected = finite_float(val) * scale
+        actual = work[i] - float(g92[i])
+        if not abs(actual - expected) <= tol:
+            return False, f"{key.upper()} at {actual:.3f}, expected {expected:.3f}"
     return True, ""
@@ -13229,4 +13237,5 @@
     tofs = safe_get("tool_offset", None)
-    applied = abs(float(tofs[2])) if tofs else 0.0
-    fits = applied > 1e-9 if length is None else abs(applied - length) <= 1e-6
+    applied = float(tofs[2]) if tofs else 0.0
+    fits = (math.isfinite(applied) and abs(applied) > 1e-9
+            and (length is None or abs(applied - length) <= 1e-6))
     return safe_get("tool_in_spindle", None) == tool and fits, applied
```

## Weitere Nachprüfung am unveränderten Kopf

Die 19 Fälle aus [R844](maschinentag.r844.codex-probes.md) mit fortlaufendem Reader wie in [R845](maschinentag.r845.codex-probes.md), deren neun Fälle mit `z_place` wie in [R846](maschinentag.r846.codex-probes.md) und die acht dortigen Frist- und Höhenfälle liefen zusammen 36/36 grün. Die folgende Auswahl bestand mit 243 Tests und 366 Untertests.

```sh
python3 -m pytest -q -o addopts= test_rfl_guard.py test_rfl_spindle_gateway.py test_start_coord.py test_watchdog_compensation.py test_wcs_records_gateway.py
```
