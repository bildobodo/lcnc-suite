# R846 · Rückzug beim Start ab Zeile

Kopf `8b2d52a68cce93dbb181f31f513934e223431d34`. Im exportierten Stand mit Fake-Bindung, ohne Maschine oder VM. Die Z-Änderungen stehen für eine weitere Bewegung während des Wartens. Sie werden in STAT und im Reader vorgegeben. Der Test leitet sie nicht aus dem Schalten der Kompensation ab. Er beobachtet die Befehle, die trotz der geänderten Position die Bindung erreichen.

## Beobachtungen

| Probe | Kopf | Isolierte Kontrolle |
| --- | --- | --- |
| `down` | Z erst −1, beim Schreiben +1. Ausgabe `G53 G0 Z0` | keine Ausgabe |
| `xy` | Z erst +1, beim Schreiben −3. Ausgabe `G90 G0 X15.0000 Y25.0000`, erst die XY-Zielkontrolle scheitert | keine Ausgabe |
| `auto` | Z erst +1, beim Schreiben −3. Spindel EIN und AUTO, Phase `running` | keine Ausgabe |
| `late` | Messung nach Ablauf der Frist, Ergebnis nach 2,04 s akzeptiert, Spindel EIN und AUTO | `safe_z_failed` |
| `late_old` | Messung +1 nach der Anfrage, 2,04 s bis zur Zustellung, STAT inzwischen −3. Spindel EIN und AUTO | `safe_z_failed` |
| `immediate` und `wait` | Z stabil +1 ohne und mit Wartezeit. Beide Starts gehen durch | gleich |
| `up` | Z stabil −1. Rückzug beauftragt, wegen ausbleibender Bewegung kein AUTO | gleich |

In den drei Wechselproben schickt die Fixture 250 ms nach der Höhenlesung einen neuen Stand. Das Ende des Wartens auf EIN und die neue Z-Position stehen im selben Abbild. Die spätere Ausgabe protokolliert nochmals den dort vorliegenden Wert. Beide Fristproben halten nur den Test-Event-Loop an, mit der originalen Frist von 2 s. Die Zeit wird im ersten Fall vor dem Lesen und im zweiten Fall nach dem Lesen verbraucht. Das ist ein simulierter Aussetzer.

## Wiederholung

Den Python-Block aus [R845](maschinentag.r845.codex-probes.md) im temporären Export unter `lcnc-gateway/old845.py` ablegen und wie folgt an den neuen Reader anpassen. Der Rechenausdruck erzeugt ausschließlich die vorgegebenen Pinwerte der Fixture.

```diff
--- old845.py
+++ old845.py
@@ -25,3 +25,3 @@
             _rfl_wait_interp_idle=lambda t: asyncio.sleep(0, (True, "")),
-            _RFL_Z_REST_S=.3))
+            _RFL_Z_READ_S=.3))
         self.program = None
@@ -29,4 +29,6 @@
     def sample(self, n, value, age=0):
+        at = time.monotonic() - age / 1000
+        height = self.st.position[2] - value
         return dict(type="snapshot", seq=n, ts=int(time.time()*1000)-age,
-                    z_read=time.monotonic()-age/1000,  # only used in the control
+                    z_place=dict(r0=at, z=height, r1=at),
                     kins_type=0, z_eoffset=value, eoffset_applied=value != 0,
```

Den folgenden Block daneben als `q846.py` ablegen. Aufruf aus `lcnc-gateway` mit `python3 -m pytest -qs -o addopts= q846.py`. Am Kopf 5 rot, 3 grün. Die neun alten Fälle laufen separat mit `old845.py`.

```python
import asyncio
import time
from unittest.mock import patch
import old845 as b

g, sp = b.g, b.sp
CONTROLLER_RESTS = True

class AtWrite(sp._Spin):
    def setUp(self):
        super().setUp()
        self.st.axis_mask, self.st.linear_units = 7, 1.
        self.st.g5x_offset = self.st.g92_offset = (0.,)*9
        self.h = b.hal_bridge.HalBridge(set_phase=lambda *_: None,
                                     on_reader_connect=lambda: None, hello=dict)
        self.h._reader_writer = object()
        self.enterContext(patch.multiple(g, **sp.START_ADMISSION, _basis_admit=b.basis,
            _start_guard=b.guard, _declared_linear_unit=lambda: "mm",
            _kins_is_switchable=lambda: False, _kins_are_read=lambda: True,
            _reader_current_now=self.h.reader_current,
            _rfl_wait_interp_idle=lambda t: asyncio.sleep(0, (True, ""))))

    def trial(self, case):
        start_z = -1. if case in ("down", "up") else 1.
        last_z = {"down":1., "xy":-3., "auto":-3.}.get(case, start_z)
        history = []
        latest = []
        def dispatch(z, coming=False):
            self.st.position = (0., 0., z)+(0.,)*6
            msg = b.R845.sample(self, len(history)+1, 0.)
            msg.update(z_eoffset_enable=not coming, comp_map_on=1)
            if case == "late_old" and len(history) == 1:
                time.sleep(g._RFL_Z_READ_S + .04)
                self.st.position = (0., 0., -3.)+(0.,)*6
                history.append(("age",round(time.monotonic()-msg["z_place"]["r0"],3)))
            self.h._reader_dispatch(msg)
            history.append(("Z",z,coming))
        dispatch(start_z)
        msg = self.start("rfl", spindle_dir="forward", spindle_speed=1000, safe_z=True)
        if case == "xy":
            msg.update(entry_x=15.,entry_y=25.)
        ask = self.send(msg)["ask"]
        height = g._rfl_z_commanded
        async def observe():
            if latest:
                asyncio.get_running_loop().call_soon(dispatch,last_z)
                return await height()
            loop = asyncio.get_running_loop()
            def first():
                if case == "late":
                    time.sleep(g._RFL_Z_READ_S + .04)
                dispatch(start_z, case not in ("late","late_old","immediate"))
            loop.call_soon(first)
            started = time.monotonic()
            out = await height()
            history.append(("read",out,round(time.monotonic()-started,3)))
            latest.append(out)
            if case not in ("late","late_old","immediate"):
                loop.call_later(.25, dispatch, last_z)
            return out
        async def go():
            with patch.object(g, "_rfl_z_commanded", observe):
                result = await g.handle_command({**msg, "consent":{"ask_id":ask["ask_id"],
                                           "kind":"unchecked"}}, True, self.key)
                if g._rfl_task is not None:
                    await g._rfl_task
                await self.polls(.1)
                return result
        mdi, spindle = self.cmd.mdi, self.cmd.spindle
        def observe_write(fn,*a):
            history.append(("write",a,self.h.reader_current()[0]["z_place"]["z"]))
            return fn(*a)
        self.cmd.mdi = lambda *a: observe_write(mdi,*a)
        self.cmd.spindle = lambda *a: observe_write(spindle,*a)
        r = sp.start._run(sp.with_poller(self.ctl, go()))
        print("CASE",case,history,self.sent,r,g._rfl_status,flush=True)
        self.assertTrue(r["ok"])
        self.assertTrue(latest)
        if case == "up":
            self.assertEqual(self.sent, ["G53 G0 Z0"])
        elif case == "down":
            self.assertNotIn("G53 G0 Z0", self.sent)
        elif case in ("immediate","wait"):
            self.assertEqual(self.sent, [1,"auto"])
        else:
            self.assertEqual(self.sent, [])
            if case.startswith("late"):
                self.assertEqual(g._rfl_status["phase"], "safe_z_failed")

for case in ("late","late_old","down","xy","auto","immediate","wait","up"):
    setattr(AtWrite,"test_"+case,lambda self,case=case: self.trial(case))
```

## Gegenkontrolle

Folgende Änderungen nur in einer zweiten temporären Kopie zur Unterscheidung der beiden Ursachen. Dort 8/8 grün. Diese Kontrolle ist auf die XYZ-Proben zugeschnitten. Sie ist kein fertiger Produktpatch, insbesondere für Maschinen ohne Z, unterschiedliche Höhengrenzen und verloren gegangene Messungen.

```diff
@@ -13166,2 +13166,4 @@
         place = None if cur is None else cur[0].get("z_place")
+        if time.monotonic() - asked >= _RFL_Z_READ_S:
+            return None, _RFL_Z_UNREAD
         if place is not None and place["r0"] > asked:
@@ -13461,3 +13463,15 @@
     # clear, the spindle's own off.
-    step_admit = _start_admit("run", True)
+    base_admit = _start_admit("run", True)
+    need = None
+    def step_admit():
+        err = base_admit()
+        if err or not need:
+            return err
+        last = (_reader_fresh_snapshot() or {}).get("z_place")
+        if last is None or not math.isfinite(last["z"]):
+            return _RFL_Z_UNREAD
+        z = last["z"]
+        if (need == "below" and z >= 0) or (need == "above" and z < -0.5):
+            return "Z changed"
+        return None
     # Whether the machine got to line N's X/Y is judged in its unit: asked for
@@ -13528,2 +13542,3 @@
                     return
+                need = "below"
                 ok, why = await _rfl_mdi_step("G53 G0 Z0", timeout_s=120.0, admit=step_admit)
@@ -13540,2 +13555,3 @@
                     return
+            need = "above"
         if place is not None:
```

## Weitere Prüfungen

Die 19 [R844-Proben](maschinentag.r844.codex-probes.md) mit fortlaufendem Reader wie in R845 und die neun angepassten R845-Proben liefen gemeinsam grün. Die folgende Auswahl bestand mit 238 Tests und 312 Untertests.

```sh
python3 -m pytest -q -o addopts= test_rfl_guard.py test_rfl_spindle_gateway.py test_start_coord.py test_watchdog_compensation.py test_wcs_records_gateway.py
```
