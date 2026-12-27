# R845 · Ablaufproben zum Rückzug beim Start ab Zeile

Kopf `394e0b2c2b034634d6dfc4497d6c9612d18829bd`, isolierter Export. Keine Maschine oder VM. Beobachtet sind Aufrufe an die Fake-Bindung. Die Verspätung der HAL-Nachrichten und die STAT-Werte sind vorgegeben. Das belegt die Entscheidung des Gateways für diese Abläufe, keine gemessene Häufigkeit.

## Wiederholung

Den Python-Block im Export unter `lcnc-gateway/q845.py` ablegen und im Testumfeld aus diesem Verzeichnis `python3 -m pytest -qs -o addopts= q845.py` ausführen. Der unveränderte Kopf liefert 6 rot und 3 grün. Die Kontrollkopie unten liefert 9 grün.

`_Spin` liefert den Fake-Controller und eine geladene Programmidentität. Die Tests benutzen die produktive Startklasse und `HalBridge._reader_dispatch`. Sie ersetzen das Warten auf Interpreter-Idle durch einen erfolgreichen Abschluss. `observe` plant die Nachrichten um die unveränderte Höhenprüfung herum. `z_read` markiert in der Probe den simulierten Messzeitpunkt auf der monotonen Uhr. Nur die Kontrollkopie wertet ihn aus. Der Test für das Warten verwendet einen echten temporären Dateitext hinter dem logischen Pfad der Fixture. Er prüft den Weg über `handle_command` mit bestätigter Rückfrage, unveränderter Programm-ID, `program_source` und `run_start_check`. Der Werkzeugsetzer hat in dieser Fixture keine Synchronisation zu leisten.

| Fall | Beobachtung an `394e0b2c` | Kontrollkopie |
| --- | --- | --- |
| `above` | STAT −1 und stabiler Offset −2 ergeben +1, kein Absenken, Spindel und AUTO | gleich |
| `clear` | Unverändert −1 nach dem Rückzug, nur G53, `safe_z_failed` | gleich |
| `delayed` | Zwei bereits vor dem Poll erfasste Werte −2, aktuelle Position −1 ohne Versatz. Ergebnis +1, Spindel und AUTO ohne G53 | Rückzug, dann `safe_z_failed` bei −1 |
| `short` | Zunächst −12 mit −2, dann −1 bei Offset 0. Nach G53 kommt noch ein alter Wert −2 an. Ergebnis +1, Spindel und AUTO | nur G53, `safe_z_failed` |
| `nan` und `inf` | Bei NaN erst G53, bei +∞ kein G53. Beide Male Spindel und AUTO | beide ohne Ausgabe abgelehnt |
| `EDIT z` | Textwechsel beim Warten auf die Höhe, Z schon oben. Die nächste Programmprüfung meldet `program_changed` | gleich |
| `EDIT zlow` | Textwechsel beim Warten bei Z = −3. G53 wird ausgegeben, erst die Zielkontrolle scheitert | `program_changed` ohne Ausgabe |
| `EDIT on` | Textwechsel beim letzten Warten auf EIN. Vor Spindel und beim Startdatensatz jeweils `the program text is not the published one`, dennoch Spindel und AUTO | `program_changed` ohne Ausgabe |

```python
import asyncio
import time
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import test_rfl_spindle_gateway as sp
import hal_bridge

CONTROLLER_RESTS = True
g = sp.gateway
basis, guard = g._basis_admit, g._start_guard
check_start, fingerprint = g._bulk.run_start_check, g.program_source

class R845(sp._Spin):
    def setUp(self):
        super().setUp()
        self.st.axis_mask, self.st.linear_units = 7, 1.
        self.st.position = (0., 0., -1.) + (0.,)*6
        self.h = hal_bridge.HalBridge(set_phase=lambda *_: None,
                                     on_reader_connect=lambda: None, hello=dict)
        self.h._reader_writer = object()
        self.enterContext(patch.multiple(g, **sp.START_ADMISSION, _basis_admit=basis, _start_guard=guard,
            _kins_is_switchable=lambda: False, _kins_are_read=lambda: True,
            _reader_current_now=self.h.reader_current,
            _rfl_wait_interp_idle=lambda t: asyncio.sleep(0, (True, "")),
            _RFL_Z_REST_S=.3))
        self.program = None

    def sample(self, n, value, age=0):
        return dict(type="snapshot", seq=n, ts=int(time.time()*1000)-age,
                    z_read=time.monotonic()-age/1000,  # only used in the control
                    kins_type=0, z_eoffset=value, eoffset_applied=value != 0,
                    z_eoffset_enable=True, comp_map_on=1, comp_loaded=True)

    def prepare(self, way):
        async def body():
            loop = asyncio.get_running_loop()
            # Make the delivery order deterministic around the real height check.
            height = g._rfl_z_commanded
            count = 0
            async def observe():
                nonlocal count
                count += 1
                base = 10 * count
                if self.case == "delayed" or (self.case == "short" and count == 2):
                    # Both readings predate the change. Only the second arrives
                    # after poll. The fresh sample shows the offset is now 0.
                    self.h._reader_dispatch(self.sample(base, -2., 200))
                    loop.call_soon(self.h._reader_dispatch, self.sample(base+1, -2., 167))
                    loop.call_later(.033, lambda: self.h._reader_dispatch(self.sample(base+2, 0.)))
                    loop.call_later(.066, lambda: self.h._reader_dispatch(self.sample(base+3, 0.)))
                else:
                    z = -2. if self.case in ("above", "short") else 0.
                    self.h._reader_dispatch(self.sample(base, z))
                    loop.call_soon(lambda: self.h._reader_dispatch(self.sample(base+1, z)))
                out = await height()
                print("HEIGHT", self.case, count, self.st.position[2], out, flush=True)
                return out
            self.h._reader_dispatch(self.sample(1, 0., 300))
            with patch.object(g, "_rfl_z_commanded", observe):
                await g._rfl_sequence(2, 0, True, "forward", 1000, program=self.program)
        return body

    def check(self, case, expected):
        self.case = case
        r = self.go("sequence")
        print("RESULT", case, self.sent, r, flush=True)
        if case == "delayed" and not self.sent:
            return       # refusal if the current height cannot be proven
        self.assertEqual(self.sent, expected)

    def test_above(self):
        self.check("above", [1,"auto"])     # -1 minus -2 = +1, no lowering

    def test_short_control(self):
        self.check("clear", ["G53 G0 Z0"]) # remains at -1: no AUTO

    def test_old_offset_at_entry(self):
        self.check("delayed", ["G53 G0 Z0"])

    def test_old_offset_after_short_retract(self):
        self.st.position = (0.,0.,-12.) + (0.,)*6
        mdi = self.cmd.mdi
        def partial(line):
            mdi(line)
            self.st.position = (0.,0.,-1.) + (0.,)*6
            time.sleep(.22) # allow the two old samples to follow the entry readings
        self.cmd.mdi = partial
        self.check("short", ["G53 G0 Z0"])

    def test_infinite_position(self):
        self.st.position = (0., 0., float("inf")) + (0.,)*6
        self.check("inf", [])

    def test_unreadable_position(self):
        self.st.position = (0., 0., float("nan")) + (0.,)*6
        self.check("nan", [])

    def edited(self, when):
        # Change the file during one of the new waits. The same /x.ngc
        # remains loaded, so the program ID does not change.
        self.st.position = (0.,)*9 if when != "zlow" else (0.,0.,-3.) + (0.,)*6
        self.h._reader_dispatch(self.sample(1, 0.))
        msg = self.start("rfl", spindle_dir="forward", spindle_speed=1000, safe_z=True)
        tmp = Path(self.enterContext(TemporaryDirectory()))/"x.ngc"
        tmp.write_text("(first)\nM2\n")
        g._bulk.published_source = msg["source"] = fingerprint(tmp)
        order = []
        changed = False
        def source(path):
            value = fingerprint(tmp)
            order.append("old" if value == msg["source"] else "new")
            return value
        def edit():
            nonlocal changed
            if not changed:
                tmp.write_text("(second)\nM2\n")
                order.append("edit")
                changed = True
        def verdict(*a,**kw):
            result = check_start(*a,**kw)
            if changed:
                order.append(result[1])
            return result
        async def go():
            loop = asyncio.get_running_loop()
            height = g._rfl_z_commanded
            async def observe():
                if when in ("z","zlow"):
                    loop.call_soon(edit)
                loop.call_later(.01, lambda: self.h._reader_dispatch(self.sample(2, 0.)))
                z = await height()
                if when == "on":
                    self.h._reader_dispatch(dict(self.sample(3,0.),z_eoffset_enable=False))
                    loop.call_later(.02, edit)
                    loop.call_later(.035, lambda: self.h._reader_dispatch(self.sample(4,0.)))
                return z
            with patch.object(g, "_rfl_z_commanded", observe):
                r = await g.handle_command({**msg, "consent":{"ask_id":ask["ask_id"],
                                           "kind":"unchecked"}}, True, self.key)
                if g._rfl_task is not None:
                    await g._rfl_task
                await self.polls(.15)
                return r
        with patch.object(g, "program_source",source), patch.object(g._bulk,"run_start_check",verdict):
            ask = self.send(msg)["ask"]
            r = sp.start._run(sp.with_poller(self.ctl, go()))
        print("EDIT", when, order, self.sent, r, g._rfl_status, flush=True)
        self.assertTrue(changed)
        self.assertEqual(self.sent, [])
        self.assertEqual(g._rfl_status["phase"], "program_changed")

    def test_edit_in_height_wait(self):
        self.edited("z")

    def test_edit_in_height_wait_below_zero(self):
        self.edited("zlow")

    def test_edit_in_on_wait(self):
        self.edited("on")
```

## Diagnostische Gegenkontrolle

Nur in einer zweiten temporären Kopie von `gateway.py`. Die zusätzliche Messzeit in diesem Versuch trennt Messung und Empfang. Der Versuch enthält keine Implementierung des Reader-Protokolls und deckt weder alle Zwischenwerte noch einen Readerwechsel ab. Er grenzt die Ursachen ein.

```diff
@@ -13173,4 +13173,5 @@
         link().stat.poll()
+        polled = time.monotonic()
         pos = safe_get("position", None)
-        if not pos:
+        if not pos or not math.isfinite(pos[2]):
             return None, "Z position not read — start again"
@@ -13179,3 +13180,4 @@
         after, then = now
-        if after is not None and then > at:
+        cur = _reader_current_now()
+        if after is not None and then > at and cur and cur[0].get("z_read", 0) > polled:
             if abs(after - before) <= 1e-3:
@@ -13467,2 +13469,9 @@
             await asyncio.sleep(0.05)
+        return await check_text()
+
+    async def check_text():
+        why = await _rfl_program_changed(program)
+        if why:
+            _rfl_phase("program_changed", False, why)
+            return False
         return True
@@ -13539,2 +13548,4 @@
             else:
+                if not await check_text():
+                    return
                 ok, why = await _rfl_mdi_step("G53 G0 Z0", timeout_s=120.0, admit=step_admit)
```

## Bestätigte Nachprüfungen

Die [R844-Probe](maschinentag.r844.codex-probes.md) bestand 19/19. In `Run.setUp` nach Anlegen von `ReaderStandIn` nun `self.reader.ticks = True` und in `Run.pin` zusätzlich `eoffset_applied=False` für den nicht angewandten Rest. Sonst unveränderte Erwartungen. Im Fall `spindle` folgte auf EIN das eigene AUS, ohne AUTO. Die Aufnahme endete nach der jeweils letzten bestätigten Zeile.

Die Auswahl am unveränderten Kopf bestand mit 625 Tests und 571 Untertests.

```sh
python3 -m pytest -q -o addopts= test_rfl_guard.py test_rfl_spindle_gateway.py test_start_coord.py test_button_gates.py test_wcs_records_gateway.py test_write_right.py test_command_policy.py test_comp_ask.py test_surface_gateway.py
```
