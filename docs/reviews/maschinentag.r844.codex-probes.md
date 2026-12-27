# R844 · Gegenproben zu den Schreibstellen in 3c

Stand `a8d3684228a64706f58e9f376babe10b36476eed`, isolierter Export. Alle Befehle gehen an die Fake-Bindung. Die Proben beobachten die Aufrufe von MDI, Spindel und AUTO. Sie messen keine reale Bewegung und keinen geschriebenen Nullpunkt.

## Ergebnis

| Fall | Erwartet | Beobachtet |
| --- | --- | --- |
| Direktstart ohne Sperre, mit fremdem EIN vor dem Start, mit EIN erst beim Spindelstart | Start, keine Ausgabe, FWD und OFF | alle drei wie erwartet |
| Sequenz mit `safe_z=true` ohne Sperre | FWD und AUTO | wie erwartet |
| Sequenz mit EIN vor dem Start, mit Rest beim Einreihen oder mit EIN beim Spindelstart | zweimal keine Ausgabe, zuletzt FWD und OFF | dreimal FWD und AUTO, Phase `running` |
| Rest beim Einreihen, Z bei −10 oder XY-Einstieg gewählt | keine Fahrt beauftragt | `G53 G0 Z0` bzw. `G90 G0 X15.0000 Y25.0000`, Fehler erst bei Zielkontrolle |
| `touchoff`, `set_wcs`, `twp_capture` mit Rest vor Aufruf oder erst bei der ersten Lesung im Schreibthread | Ablehnung ohne MDI | alle sechs wie erwartet |
| Rest erst nach G69, G68.3 oder M530 | jeweils Ende nach 1, 2 oder 3 Zeilen | dreimal alle vier Zeilen bis `o<twp_touchoff> call [7] [0] [0] [0]` |
| Aufnahme ohne Rest | vier Zeilen | wie erwartet |

Die Startprobe nutzt `_Spin` mit simulierter Programmprüfung und ohne Arbeit für die Werkzeugsetzer-Synchronisation. Sie stellt `_start_guard`, `_basis_admit`, `_start_admit` und `_program_start_refusal` wieder her. Die Ebenenprobe führt den Leser passend zur Schrittfolge nach und ersetzt die beiden Buchungen nach dem letzten MDI. Der veröffentlichte Stand bleibt unauffällig. Rest bedeutet hier −0,4 mm bei Enable AUS.

## Wiederholung

In einem frischen Export unter `lcnc-gateway/` den Block als `q844.py` speichern. Aufruf im Testumfeld mit `python3 -m pytest -qs -o addopts= q844.py`. Am Kopf waren 8 Fälle rot und 11 grün.

```python
from unittest.mock import patch, AsyncMock
import test_admission_fields as af
from test_button_gates import closing_at_thread_read

CONTROLLER_RESTS = True
g, lc = af.gateway, af.linuxcnc


class Probe(af._Base):
    def setUp(self):
        super().setUp()
        self._mode_follows()
        self._switchable(twp=True)
        st = af.current().stat
        st.axis_mask = 63
        st.joints, st.homed = 6, (1,) * 6 + (0,) * 10
        st.task_mode = lc.MODE_MDI
        st.g5x_offset = st.g92_offset = st.tool_offset = (0.,) * 9
        st.linear_units = 1.
        self.frame(False)

    def frame(self, left, step=0):
        self.reader.snapshot(kins_type=2 if step >= 3 else 0, twp_active=step >= 3,
                             twp_defined=step >= 2, z_eoffset_enable=False,
                             z_eoffset=-0.4 if left else 0., comp_map_on=0)

    def send(self, cmd):
        msg = next(msg for name, msg, snap, close in af.TestClassAtTheFirstWrite.WRITERS if name == cmd)
        return self._send(msg, **af.TestClassAtTheFirstWrite.CAPTURE_SNAPSHOT, task_mode=lc.MODE_MDI,
                          axis_mask=63, eoffset_enabled=False, eoffset_z=0.)

    def first(self, cmd, late):
        self.frame(not late)
        count, guard = closing_at_thread_read(1, lambda: self.frame(True))
        if late:
            self.enterContext(guard)
        r = self.send(cmd)
        print("FIRST", cmd, late, r, self._names())
        self.assertFalse(r["ok"])
        self.assertIn("Z offset", r["error"])
        self.assertEqual(self._mdi_lines(), [])
        if late:
            self.assertEqual(count, [1])

    def after(self, n):
        # Only the bookkeeping after the final MDI is stubbed.
        self.enterContext(patch.object(g, "_settle_datum_after_m535", AsyncMock(return_value=(None,False))))
        self.enterContext(patch.object(g, "_adopt_m535_datum", lambda *a, **kw: True))
        write = self.cmd.mdi
        def mdi(text):
            r = write(text)
            step = len(self._mdi_lines())
            self.frame(n < 4 and step >= n, step)
            return r
        self.cmd.mdi = mdi
        r = self.send("twp_capture")
        print("AFTER", n, r, self._mdi_lines())
        self.assertEqual(len(self._mdi_lines()), min(4, n))
        self.assertIs(r["ok"], n == 4)

for name in ("touchoff","set_wcs","twp_capture"):
    for late in (False, True):
        setattr(Probe, f"test_{name}_{late}", lambda self, name=name, late=late: self.first(name, late))
for n in (1,2,3,4):
    setattr(Probe, f"test_after_{n}", lambda self,n=n: self.after(n))

from unittest.mock import patch
import test_rfl_spindle_gateway as spin
from reader_fixture import ReaderStandIn

CONTROLLER_RESTS = True
g, lc = spin.gateway, spin.linuxcnc
guard, basis = g._start_guard, g._basis_admit
MASK = 0b101111

class Run(spin._Spin):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.multiple(g, **spin.START_ADMISSION, _start_guard=guard,
            _basis_admit=basis, _kins_is_switchable=lambda: False, _kins_are_read=lambda: True))
        self.st.axis_mask, self.st.linear_units = MASK, 1.
        self.st.joints, self.st.homed = 5, (1,) * 5 + (0,) * 11
        self.st.position = (0.,)*9
        self.reader = ReaderStandIn(self,g)
        self.pin(False, 0.)

    def pin(self, enable, z):
        self.reader.snapshot(kins_type=0, z_eoffset_enable=enable, z_eoffset=z, comp_map_on=0)

    def run_one(self, seq, at):
        msg = self.start("rfl", spindle_dir="forward", spindle_speed=1000, safe_z=seq)
        if at == "z":
            self.st.position = (0.,0.,-10.) + (0.,)*6
        if at == "xy":
            msg.update(entry_x=15., entry_y=25.)
            self.enterContext(patch.object(g,"_declared_linear_unit",lambda:"mm"))
        ask = self.send(msg)["ask"]
        g._shared_status = spin._payload(axis_mask=MASK, task_mode=lc.MODE_MANUAL)
        async def go():
            r = await g.handle_command({**msg, "consent":{"ask_id":ask["ask_id"], "kind":"unchecked"}}, True, self.key)
            task = g._rfl_task
            if task is not None:
                await task
            await self.polls(.15)
            return r
        if at == "spindle":
            self.at_spindle = lambda: self.pin(True, -.4)
        if at in ("queued","z","xy"):
            real = g._rfl_start
            def queue(*a, **kw):
                self.pin(False, -.4)
                return real(*a, **kw)
            self.enterContext(patch.object(g, "_rfl_start", queue))
        if at == "before":
            self.pin(True, -.4)
        r = spin.start._run(spin.with_poller(self.ctl, go()))
        print("START", seq, at, r, g._rfl_status, self.sent, flush=True)
        self.assertEqual("auto" in self.sent, at == "clean")
        if at in ("before", "queued","z","xy"):
            self.assertEqual(self.sent, [])
        if at == "spindle":
            self.assertEqual(self.sent, [1, 0])

for seq in (True, False):
    for at in ("clean", "before", "spindle", "queued", "z", "xy"):
        if seq or at in ("clean","before","spindle"):
            setattr(Run, f"test_{seq}_{at}", lambda self,seq=seq,at=at: self.run_one(seq,at))
```

## Kontrolle der Ursache

Nur in einer zweiten temporären Kopie von `gateway.py` die folgenden drei Änderungen vorgenommen. Ergebnis derselben Probe dort 19/19 grün. Auch bei EIN nach dem Spindelstart blieb das eigene OFF erhalten. Die Aufnahme meldete den zuletzt bestätigten Schritt. Die Wahl der Klassen in dieser Probe dient zur Eingrenzung. Für die endgültige Umsetzung sind die Zustände der einzelnen Schritte zu berücksichtigen.

```diff
@@ -13107,0 +13108,2 @@
+    if admit is None:
+        admit = _gate_admit("ready", True)
@@ -13520 +13522 @@
-            admit = _basis_admit(basis, lambda: _program_start_refusal(True))
+            admit = _basis_admit(basis, _start_admit("run", True))
@@ -17416,0 +17419,2 @@
+                if step_admit is None:
+                    step_admit = _gate_admit("probe", armed)
```

## Weitere Prüfungen am unveränderten Kopf

Die [R842-Probe](maschinentag.r842.codex-probes.md) lief mit den Sollwerten für die reparierten Fälle, ohne Kontrollpatch. Die beiden M6-Fälle erwarten Ablehnung, keine Aufrufe und keine Buchung. Ergebnis 56/56 grün. Für die folgende Auswahl bestanden 1094 Backend-Tests und 536 Untertests sowie 88 UI-Tests. Eine Warnung betraf die leere Testdatei im Komponententest.

```sh
# lcnc-gateway
python3 -m pytest -q -o addopts= test_admission_fields.py test_button_gates.py test_button_gates_d.py test_command_policy.py test_comp_ask.py test_compensation.py test_compensation_component.py test_g30.py test_ngc_fixtures.py test_sl_gateway.py test_status_runtime.py test_surface_gateway.py test_surface_map.py test_jog_admission.py test_watchdog_compensation.py test_coord_gateway.py test_macros_gateway.py
# lcnc-webui
node_modules/.bin/vitest run --maxWorkers=1 --no-cache src/jointJog.test.ts src/permissions.test.ts src/surfaceGuide.test.ts src/compAsk.test.ts
```
