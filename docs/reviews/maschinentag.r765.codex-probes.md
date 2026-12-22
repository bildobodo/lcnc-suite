# R765 · Prüfbelege zu 3b-2 D und der Spindelmeldung · 22. Dezember 2026

Geprüft im temporären Auszug von `587018e881c3423bc17cf25d1cfe01cd3d2a7ac6`,
Basis `0a6a2517`. `git diff --check` über das Paket ist sauber. Alle
Befehle an den Controller gingen an die Fake-Bindung. Die Browserfälle
liefen gegen den lokalen Mock. Kein Zugriff auf Maschine oder LAN-Sim.

## Projektfälle

In `lcnc-gateway` bestanden 593 Tests und 449 Untertests in 75,13 s.

```sh
PY=/home/cnc/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_wcs_pending.py test_wcs_records_gateway.py test_coord_gateway.py \
  test_rfl_spindle_gateway.py test_admission_fields.py test_write_right.py test_command_dispatch.py
```

In `lcnc-webui` unter der Projektsperre bestanden die 141 Unit-Tests, der
Vite-Build und beide Chromium-Fälle. Der Store-Test in
`src/ws/statusStore.test.ts:235–251` führt auch `resetOnClose()` zwischen
zwei offenen Frames aus und prüft die zweite Meldung nach einer echten
neuen Flanke. Der Browserfall prüft den Ablauf der Statusmeldung, die
einzelne Zeile im Dialog und das Fehlen eines zusätzlichen Hinweises.

```sh
node_modules/.bin/vitest run src/twpPose.test.ts src/viewer/programZero.test.ts src/ws/statusStore.test.ts --maxWorkers=1
node_modules/.bin/vite build
npm run test:e2e -- --project=e2e --workers=1 --reporter=list e2e/feedback-channels.spec.ts -g 'open spindle|banner has two tiers'
```

## Eigene Gegenproben

Den Python-Block am Ende als `lcnc-gateway/test_codex765.py` im Auszug
ablegen. Die Auswahl lässt geerbte Projektfälle aus. Stand am Reviewkopf
**12 rot, 2 grün**. Die roten Fälle sind Erwartungen an die Korrektur.
Die beiden grünen Kontrollen zeigen den regulären Übergang auf 42° und
den alten Stempel im Interpreter bei gesperrter Machine-Fahrt.

```sh
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_codex765.py -k 'test_control or test_cancel_settle or test_no_path or test_cold_partial or test_failed_whole or test_stop or test_error_seed or test_invalid_sidecar or test_a0_same_xyz or test_plane_consumer or test_cold_closed or test_stop_first or test_relink_capture or test_relink_settle'
```

| Befund | Fall (jeweils mit Präfix `test_`) | Beobachtung am Kopf |
|---|---|---|
| MT-I235 | control, cancel_settle | Bei A42 gelöscht, der letzte Nachweis bis zum Neustart des Gateways aufgeschoben. Ohne Abbruch fährt die Fake-Bindung auf 42. Bei Abbruch während des letzten Schreibens sind der offene Eintrag und der Cacheeintrag weg. Der Interpreter hat A42, der nächste Auftrag lautet `O<go_to_zero> CALL [0.0000]`. |
| MT-I235 | relink_settle | Der Verbindungswechsel zwischen Rückkehr des Dateithreads und Übernahme verwirft den ersten Auftrag korrekt. Der nächste Auftrag geht auf 0. |
| MT-I236 | no_path, invalid_sidecar | Beim Start ohne auflösbaren Pfad trotz offener Zeile bzw. mit unlesbarer Zahl im JSON ist die Offenliste ungelesen. In beiden Fällen geht der Aufruf auf 0 hinaus. |
| MT-I236 | cold_closed, cold_partial, error_seed | Bei fehlender Erstlesung des Stempels wird aus A30 die Vorgabe 0. Bei späterem Z-Touch-off wird sogar der A0-Stempel mit XYZ = (0,0,−1) bestätigt, obwohl X und Y zu A30 gehörten. |
| MT-I237 | failed_whole | Z allein in Machine, Z allein durch die Plane, danach verweigert der Interpreter die komplette M535-Zeile. Diese letzte Zeile ändert keine Parameter. Trotzdem bestätigt die nächste Synch den alten A0-Stempel und → Zero geht hinaus. |
| MT-I238 | a0_same_xyz, plane_consumer | Clear bei A0 auf identische Nullen, Stempelzeile abgelehnt. Machine → Zero bleibt gesperrt. Der echte Lesecode des Remaps liefert `recorded` mit A30. Bei einem beispielhaften Drehpunkt (Y,Z) = (100,0) ergibt sich als Ursprung (0,13.39746,−50). |
| MT-I239 | stop_first, stop | Während der ersten Notiz bzw. ihrer Rücknahme nach Cancel war der unabhängige Abort nach 250 ms unerledigt, `stop_waits()` wahr und `abort` fehlte im Befehlsprotokoll. Erst nach Freigabe folgten `CancelledError` und ein erfolgreicher Abort. Kein G10. |
| MT-I240 | relink_capture | Neue Verbindung bei Rückkehr der Nachweis-Synch. Antwort `{'ok': True, 'record': 'G54: record not confirmed'}`. |

Die 250 ms sind ein künstlicher Halt im Test, keine Messung der
Plattengeschwindigkeit. Beim Verbindungswechsel bleibt derselbe
Fake-Controller einschließlich Meldungsquelle erhalten. Die Geometrieprobe
führt ausschließlich die zwei Lesefunktionen aus dem ausgelieferten
`remap.py` und die lokale Mathematik aus `twp_transform.py` aus. Sie zeigt
den verwendeten Ursprung, keine reale Fahrt. Das Prüfstandsdoppel für
M535 setzt auch im Teilfall eine feste XYZ-Gruppe. Entscheidend ist hier,
dass es wie der Remap einen A0-Stempel hinterlässt und der **folgende
fehlgeschlagene** Vollversuch diesen unverändert lässt.

```python
from unittest import mock
import asyncio
import threading
import test_wcs_records_gateway as h
import gateway as g
import wcs_pending as wp

CONTROLLER_RESTS = True

class TestRecords(h._Machine):
    def test_control(self):
        self.table(42.0)
        with mock.patch.object(g, "_wcs_change_proven", mock.AsyncMock()):
            self._send(h.CLEAR)
        self.gateway_starts()
        self.assertReturnsTo(42.0)
        self.assertFalse(g._wcs_records.is_open(1))

    def test_cancel_settle(self):
        self.table(42.0)
        with mock.patch.object(g, "_wcs_change_proven", mock.AsyncMock()):
            self._send(h.CLEAR)
        self.gateway_starts()
        self.assertNotIn(1, g._prov_cache)
        self.assertTrue(g._wcs_records.is_open(1))
        async def go():
            loop, task_started, release = asyncio.get_running_loop(), asyncio.Event(), threading.Event()
            real = wp._write
            def pause(path, rows):
                real(path, rows)
                if not rows:
                    loop.call_soon_threadsafe(task_started.set)
                    release.wait(5)
            with mock.patch.object(wp, "_write", pause):
                g._shared_status = h._payload(g5x_index=1, kins_type=0)
                task = asyncio.create_task(g.handle_command({"cmd": "go_to_zero"}, True))
                try:
                    await asyncio.wait_for(task_started.wait(), 5)
                    task.cancel()
                finally:
                    release.set()
                self.assertIsInstance((await asyncio.gather(task, return_exceptions=True))[0], asyncio.CancelledError)
        h._run(go())
        r, lines = self.zero()
        print("PROBE cancel", self.params[h.P1["a"]], g._wcs_records.is_open(1), g._prov_cache.get(1), r, lines)
        self.assertTrue(lines == ["O<go_to_zero> CALL [42.0000]"] or (not lines and not r["ok"]))

    def test_no_path(self):
        self.refused = lambda line: line.startswith(h.STAMP)
        self._send(h.CLEAR)
        self.gateway_starts()
        self.assertUnknown()
        g._wcs_records.forget()
        g._prov_rows_ensured.clear()
        with mock.patch.object(g, "_resolve_var_file_path", return_value=None):
            r, lines = self.zero()
        print("PROBE unresolved", r, lines)
        self.assertEqual(lines, [])

    def test_cold_partial(self):
        g._wcs_records.forget()
        g._prov_rows_ensured.clear()
        g._prov_cache.clear()
        with mock.patch.object(g, "_resolve_var_file_path", return_value=None):
            h._run(g._ensure_prov_var_rows())
        r = self._send({"cmd": "touchoff", "axes": {"Z": 1.0}})
        print("PROBE cold partial", r.get("record"), g._prov_cache.get(1), self.zero())
        self.assertUnknown()

class TestPlaneRecords(h.TestPlane):
    def test_failed_whole(self):
        self.assertEqual(self._send({"cmd": "touchoff", "axes": {"Z": 1.0}})["record"], "G54: record not confirmed")
        self.assertIn("record", self._touch_off(Z=0.0))
        self.assertUnknown()
        self.refused = lambda line: line.startswith("o<twp")
        res = self._touch_off()
        self.assertFalse(res["ok"])
        self.refused = lambda line: False
        before = g._wcs_records.rows.get(1)
        r, lines = self.zero()
        print("PROBE M535", res, before, r, lines)
        self.assertFalse(r["ok"] or lines)

class TestStop(h._Machine):
    def test_stop(self):
        async def go():
            loop = asyncio.get_running_loop()
            first, second = asyncio.Event(), asyncio.Event()
            let1, let2 = threading.Event(), threading.Event()
            real = wp._write
            def pause(path, rows):
                loop.call_soon_threadsafe((first if rows else second).set)
                (let1 if rows else let2).wait(5)
                real(path, rows)
            with mock.patch.object(wp, "_write", pause):
                g._shared_status = h._payload(g5x_index=1, kins_type=0)
                task = asyncio.create_task(g.handle_command(h.CLEAR, True))
                try:
                    await asyncio.wait_for(first.wait(), 5)
                    task.cancel()
                    let1.set()
                    await asyncio.wait_for(second.wait(), 5)
                    ab = asyncio.create_task(g.handle_command({"cmd": "abort"}, False))
                    await asyncio.wait({ab}, timeout=0.25)
                    blocked = (not ab.done(), g._get_cmd_lock().stop_waits(), "abort" in self._names())
                finally:
                    let1.set()
                    let2.set()
                can, result = await asyncio.gather(task, ab, return_exceptions=True)
                print("PROBE rollback", blocked, repr(can), result, self._names())
                self.assertTrue(result["ok"])
                self.assertIsInstance(can, asyncio.CancelledError)
                self.assertTrue(blocked[2])
        h._run(go())

    def test_error_seed(self):
        g._wcs_records.forget()
        g._prov_cache.clear()
        g._prov_rows_ensured.clear()
        with mock.patch.object(g, "_read_var_file", side_effect=OSError("momentarily unreadable")):
            h._run(g._ensure_prov_var_rows())
        self.assertFalse(g._prov_rows_ok)
        r = self._send({"cmd": "touchoff", "axes": {"Z": 1.0}})
        print("PROBE read error", r.get("record"), g._prov_cache.get(1), self.zero())
        self.assertUnknown()

    def test_invalid_sidecar(self):
        # a valid JSON document with an unreadable stamp
        import json
        with open(wp.file_beside(self.var), "w") as f:
            json.dump({"version": 1, "rows":{"1": {"id":"x","why":"touch", "expect":{"kins":0,"a":10**400,"xyz":[0,0,0]}}}},f)
        self.gateway_starts()
        r, lines = self.zero()
        print("PROBE overflow", g._prov_rows_ok, g._wcs_records.open_flags(), r, lines)
        self.assertFalse(r["ok"] or lines)

    def test_a0_same_xyz(self):
        # the remap queries the interpreter's params
        self.refused = lambda line: line.startswith(h.STAMP)
        r = self._send(h.CLEAR)
        print("PROBE stamp", r.get("record"), {k:self.params[n] for k,n in h.P1.items()}, [self.params[n] for n in (5221,5222,5223)])
        self.assertUnknown()

class TestConsumers(h._Machine):
    def test_plane_consumer(self):
        import ast
        import logging
        import runpy
        from pathlib import Path
        mod = Path("../examples/sim_config/twp/python")
        nd = ast.parse((mod/"remap.py").read_text())
        nd.body = [n for n in nd.body if isinstance(n, ast.FunctionDef)
                   and n.name in ("read_touchoff_pose", "to_storage_frame")]
        env = dict(prov_params=g.wcs_prov_params, PROV_STAMPED=g.PROV_STAMPED,
                   to_table_frame=runpy.run_path(str(mod/"twp_transform.py"))["to_table_frame"],
                   log=logging.getLogger("r765"), _get_rot_axis_yz=lambda: (100.,0.))
        exec(compile(nd, "remap.py", "exec"),env)
        self.refused = lambda line: line.startswith(h.STAMP)
        self.assertIn("record", self._send(h.CLEAR))
        self.assertUnknown()
        offset = [self.params[k] for k in (5221,5222,5223)]
        result = env["to_storage_frame"](self, offset, 1)
        print("PROBE remap", offset, result)
        self.assertNotEqual(result[2], "recorded")

    def test_cold_closed(self):
        g._wcs_records.forget()
        g._prov_cache.clear()
        g._prov_rows_ensured.clear()
        with mock.patch.object(g, "_read_var_file", side_effect=OSError("read")):
            r, lines = self.zero()
        print("PROBE seed", r, lines, g._prov_rows_ok)
        self.assertNotIn("O<go_to_zero> CALL [0.0000]", lines)

    def test_stop_first(self):
        async def go():
            loop, reached, release = asyncio.get_running_loop(), asyncio.Event(), threading.Event()
            real = wp._write
            def pause(path, rows):
                loop.call_soon_threadsafe(reached.set)
                release.wait(5)
                real(path, rows)
            with mock.patch.object(wp, "_write", pause):
                g._shared_status = h._payload(g5x_index=1, kins_type=0)
                task = asyncio.create_task(g.handle_command(h.CLEAR, True))
                try:
                    await asyncio.wait_for(reached.wait(), 5)
                    ab = asyncio.create_task(g.handle_command({"cmd": "abort"}, False))
                    await asyncio.wait({ab}, timeout=0.25)
                    blocked = (not ab.done(), g._get_cmd_lock().stop_waits(), "abort" in self._names())
                finally:
                    task.cancel()
                    release.set()
                can, result = await asyncio.gather(task, ab, return_exceptions=True)
                print("PROBE begin", blocked, repr(can), result, self._names())
                self.assertTrue(result["ok"])
                self.assertIsInstance(can, asyncio.CancelledError)
                self.assertTrue(blocked[2])
        h._run(go())

class TestChange(h.TestPlane):
    def test_relink_capture(self):
        import link_fixture
        real = g._synch_interp_params
        async def synch():
            r = await real()
            if any(x.startswith("o<twp") for x in self._mdi_lines()):
                conn = h.current()
                link_fixture.publish(conn.stat, conn.cmd, link_fixture.source(conn.err))
            return r
        with mock.patch.object(g, "_synch_interp_params", synch):
            r = self._capture()
        print("PROBE link capture", r)
        self.assertFalse(r["ok"])

    def test_relink_settle(self):
        import link_fixture
        self.table(42.0)
        with mock.patch.object(g, "_wcs_change_proven", mock.AsyncMock()):
            self._send(h.CLEAR)
        self.gateway_starts()
        self.assertNotIn(1, g._prov_cache)
        self.assertTrue(g._wcs_records.is_open(1))
        real = g._var_file_thread
        async def thread(fn, *args):
            r = await real(fn,*args)
            if fn == g._wcs_records.settle:
                conn = h.current()
                link_fixture.publish(conn.stat, conn.cmd, link_fixture.source(conn.err))
            return r
        with mock.patch.object(g, "_var_file_thread", thread):
            r = self.zero()
        next_r, lines = self.zero()
        print("PROBE link settle", r, g._wcs_records.is_open(1), g._prov_cache.get(1), next_r, lines)
        self.assertTrue(lines == ["O<go_to_zero> CALL [42.0000]"] or (not lines and not next_r["ok"]))
```
