# R836 · Codex · Stopps und Status nach einem Verbindungswechsel · 27. Dezember 2026

Stand `8820db4d7a7008828a569bbbaa92ac9665161888`, Basis `ac6712b2`. Temporäres Git-Archiv, Fake-Bindung, lokale Python-Umgebung des Gateways. Kein Zugriff auf die Maschine oder die VM. Alle Aufrufe ab `lcnc-gateway/`. Der Vergleich `git diff --check ac6712b2..8820db4d` ist sauber.

## Wiederholung

```sh
python3 -m pytest -q -o addopts= test_no_stop_waits.py test_command_lock.py test_status_one_link.py test_stop_order.py test_link_ownership.py test_command_dispatch.py test_cal_gateway.py test_program_identity.py test_calc_lifetime_wiring.py test_status_runtime.py test_feature_switches.py test_status_cycle.py test_bulk_pipeline.py test_button_gates.py test_button_gates_d.py test_button_gates_r208.py test_console_guard.py test_coord_gateway.py test_start_coord.py test_toolsetter_basis.py test_var_file_cache.py
python3 -m pytest -q -s -o addopts= test_r835.py
python3 -m pytest -q -s -o addopts= test_r836.py
```

Die erste Zeile ergab `1100 passed, 1931 subtests passed in 122.34s`. Die zweite nutzt den unveränderten Python-Block aus [R835](maschinentag.r835.codex-probes.md). Alle acht Fälle bestanden. Bei MDI kam der Abort vor der Freigabe der Parameterdatei an, nur der Moduswechsel war schon gesendet. Die fünf INI-Proben meldeten keinen Zugriff bei geschlossener Tür. Nach dem Wechsel mitten in der Indexlesung zeigten drei Folgebilder G54 X=1 und G55 X=2.

Die dritte Zeile führt den folgenden Python-Block als `test_r836.py` aus. Ergebnis am Kopf war `4 failed, 6 passed in 2.18s`.

| Zusatzprobe | Beobachtung am Kopf |
| --- | --- |
| Weiter und Schritt bei Pause, jeweils mit späterer Pause oder Abort | Alle vier Fälle hielten den älteren Auftrag mit `A stop came first — press again` zurück. Kein AUTO-Aufruf. Der Abort wurde angenommen. Die erneut verlangte Pause antwortete im bereits pausierten Zustand mit `No program running`. |
| Speichern und Upload nach Vorbelegung des Verzeichnisses, ohne Wechsel | Beide blieben ohne neue INI-Lesung. |
| Gleiche Wege nach `link_fixture.publish` | Beide Male `MainThread`. Der Abort kam erst nach Freigabe der INI-Lesung durch. |
| Vorschau mit belegter Werkzeugsetzerbasis und leerem Einheitenspeicher | `refresh_gcode_preview → live_ctx → <lambda> → get_machine_units → _linear_units_word → _ini_open` im `MainThread`. Der Abort kam erst nach Freigabe durch. Der eigentliche Parser ist ein Testdoppel. |
| Verspätete Zeilen der Parameterdatei | Drop bei `publication`. Mit aktivem G55 erschien für G54 nacheinander X=1, 77, 77, 22. Der Wert 77 stammte allein aus der noch ausstehenden Lesung der alten Verbindung. |

Bei den HTTP- und Vorschauproben stellt `call_soon_threadsafe` den Abort der zweiten Seite in die Ereignisschleife. Das Warten am simulierten Dateizugriff ist auf 400 ms begrenzt. Entscheidend ist, ob die Fake-Bindung vor der Freigabe erreicht wird. Der Speicherweg endet absichtlich mit 404, der Upload vor dem Schreiben im Testdoppel. Bei der WCS-Probe bleiben INI- und Parameterdateipfad gleich. Die erste Lesung wartet **nach** dem Lesen der alten Datei. Noch vor der neuen Verbindung wird die Datei atomar ersetzt, ihre Änderungszeit ist verschieden. Die alte Lesung darf erst nach dem ersten veröffentlichten Bild der neuen Verbindung zurückkehren. Die Zahl der Zwischenbilder darf schwanken.

## Ursachenprüfung in einer zweiten temporären Kopie

Für den Kontrolllauf habe ich nur in der Kopie in `gateway.py:20630,20660` jeweils `nc_dir = await _beside(get_nc_files_dir)` eingesetzt, in `bulk_pipeline.py` unmittelbar nach `await self._before_ctx()` die Einheit über `await asyncio.to_thread(self._get_machine_units)` vorab gelesen und bei `invalidate_var_file_path` zusätzlich `self._var_epoch` erhöht. Mit den Testdaten aus demselben Commit bestanden dort alle zehn Fälle in 0,88 s. Die drei Zugriffe liefen auf `asyncio_0`, die Aborts gingen vor der Freigabe durch. G54 zeigte X=1, dann X=22.

Das ist eine Kontrolle für die Ursachen. Eine dauerhafte Lösung muss auch bei fehlgeschlagener INI-Lesung und einem weiteren Wechsel zwischen Lesen und Übernahme greifen. Insbesondere darf die Vorschau bei einem fehlenden Wert die Datei auf der Ereignisschleife kein zweites Mal öffnen.

## Testdatei

```python
import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import test_no_stop_waits as t
import link_fixture as lf

g, lc = t.gateway, t.linuxcnc
COLD_FACTS = CONTROLLER_RESTS = True


@pytest.mark.parametrize("route", ["save", "upload"])
@pytest.mark.parametrize("reconnect", [False, True])
def test_directory(tmp_path, monkeypatch, route, reconnect):
    ini = str(tmp_path / "m.ini")
    monkeypatch.setenv("LCNC_INI_FILE", ini)
    reads, done = [], threading.Event()
    with t.made(t._Ask) as c:
        other = g.ClientState(ip="b", ws=None, armed=True)
        t.current().stat.ini_filename = ini
        def abort():
            c.cmd.serial += 1
            done.set()
        async def stop():
            g._write_right.set(g._receipt_right(other, "abort"))
            return await g.handle_command({"cmd":"abort"}, True, other.conn_key)
        async def run():
            loop, stops = asyncio.get_running_loop(), []
            def schedule():
                stops.append(asyncio.create_task(stop()))
            class Ini(t.TestTheInstallationsFacts.Ini):
                FACTS = {**t.TestTheInstallationsFacts.Ini.FACTS, ("DISPLAY", "PROGRAM_PREFIX"):str(tmp_path)}
                def find(self, section, key):
                    if key == "PROGRAM_PREFIX" and armed[0]:
                        loop.call_soon_threadsafe(schedule)
                        reads.append((threading.current_thread().name, done.wait(0.4)))
                    return super().find(section, key)
            armed = [False]
            monkeypatch.setattr(lc, "ini", Ini, raising=False)
            assert g.get_nc_files_dir() == str(tmp_path)
            if reconnect:
                lf.publish(t.current().stat, c.cmd)
                assert g._nc_files_dir is None
            c.writer.armed_link = other.armed_link = g.link()
            armed[0] = True
            if route == "save":
                with pytest.raises(g.HTTPException) as exc:
                    await g.save_gcode(None, str(tmp_path / "missing.ngc"), c.writer.conn_key)
                assert exc.value.status_code == 404
            else:
                with patch.object(g, "_atomic_stream_upload", return_value=3):
                    result = await g.upload_gcode(SimpleNamespace(filename="new.ngc"), 0, c.writer.conn_key)
                    assert result["ok"]
            await asyncio.sleep(0)
            if not reconnect:
                schedule()
            assert stops and (await stops[0])["ok"]
            print("R836 directory", route, reconnect, reads, done.is_set())
            assert all(early for _, early in reads)
        g._cmd_lock = None
        g._shared_status = t.starts._payload(inpos=True, current_vel=0.)
        with patch.dict(g._clients, {812:other}), patch.object(c.cmd, "abort", abort, create=True):
            asyncio.run(run())


@pytest.mark.parametrize("cmd", ["cycle_resume", "auto_step"])
@pytest.mark.parametrize("later", ["cycle_pause", "abort"])
def test_pause(cmd, later):
    with t.made(t._Ask) as c:
        st = t.current().stat
        st.task_mode, st.interp_state, st.paused = lc.MODE_AUTO, lc.INTERP_PAUSED, True
        other = g.ClientState(ip="b", ws=None, armed=True)
        c.writer.armed_link = other.armed_link = g.link()
        g._shared_status = t.starts._payload(task_mode=st.task_mode, interp_state=st.interp_state,
                                            paused=True, inpos=True, current_vel=0.)
        g._cmd_lock = None
        async def call(client, name):
            g._write_right.set(g._receipt_right(client, name))
            return await g.handle_command({"cmd":name}, True, client.conn_key)
        def abort():
            c.cmd.serial += 1
        async def run():
            entered, release = threading.Event(), threading.Event()
            def values(keys):
                entered.set()
                assert release.wait(3)
                return {k:2. for k in keys}
            with patch.object(g, "_ts_file_values", values), patch.object(g, "_ts_program_writes", return_value=[3009]):
                start = asyncio.create_task(call(c.writer, cmd))
                assert await asyncio.to_thread(entered.wait, 2)
                try:
                    reply = await asyncio.wait_for(call(other, later), 1)
                finally:
                    release.set()
                res = await start
                print("R836 pause", cmd, later, reply, res, c.autos())
                assert not res["ok"] and res["error"] == g.STOP_FIRST_PRESS
                assert all(a[0] == lc.AUTO_PAUSE for a in c.autos())
        with patch.dict(g._clients, {812:other}), patch.object(c.cmd, "abort", abort, create=True), \
             patch.object(g, "_ts_basis", {3009:{"value":1., "origin":"read"}}):
            asyncio.run(run())


def test_preview(tmp_path, monkeypatch):
    with t.made(t._Ask) as c:
        import traceback
        ini = str(tmp_path / "m.ini")
        t.current().stat.ini_filename = ini
        seen, stops, done = [], [], threading.Event()
        other = g.ClientState(ip="b", ws=None, armed=True)
        g._cmd_lock = None
        g._shared_status = t.starts._payload(inpos=True, current_vel=0.)
        def abort():
            c.cmd.serial += 1
            done.set()
        async def stop():
            g._write_right.set(g._receipt_right(other, "abort"))
            return await g.handle_command({"cmd":"abort"}, True, other.conn_key)
        def schedule():
            stops.append(asyncio.create_task(stop()))
        async def run():
            nonlocal loop
            loop = asyncio.get_running_loop()
            await g._bulk.refresh_gcode_preview(c.prog)
            await asyncio.sleep(0)
            assert stops and (await stops[0])["ok"]
        loop = None
        class Ini(t.TestTheInstallationsFacts.Ini):
            def __init__(self, path):
                frames = [f.name for f in traceback.extract_stack()]
                if "_linear_units_word" in frames and not seen:
                    loop.call_soon_threadsafe(schedule)
                    seen.append((threading.current_thread().name, done.wait(0.4), frames[-11:-1]))
        monkeypatch.setattr(lc, "ini", Ini, raising=False)
        monkeypatch.setattr(g, "_ts_basis", {3009:{"value":2., "origin":"read"}})
        lf.publish(t.current().stat, c.cmd)
        assert g._linear_units_cache is None
        c.writer.armed_link = other.armed_link = g.link()
        with patch.dict(g._clients, {812:other}), patch.object(c.cmd, "abort", abort, create=True), \
             patch.object(g._bulk, "_run_gcode_worker_blocking", return_value=(1,b"",b"")) as worker:
            asyncio.run(run())
            print("R836 preview", worker.call_count, seen)
            assert worker.call_count and seen
            assert all(early for _, early, _ in seen)


def test_late_rows(tmp_path, monkeypatch):
    import os
    import test_status_one_link as s
    import status_runtime as rt
    ini, var = str(tmp_path/"same.ini"), tmp_path/"same.var"
    var.write_text("5221 77\n")
    c, first_read, release = s.TestOneLinkOnePicture(), threading.Event(), threading.Event()
    seen, switched, dropped = [], [], []
    original = rt.read_var_file
    def slow(path, wanted):
        result = original(path, wanted)
        if path == str(var) and not first_read.is_set():
            first_read.set()
            assert release.wait(4)
        return result
    class Ini(t.TestTheInstallationsFacts.Ini):
        FACTS = {**t.TestTheInstallationsFacts.Ini.FACTS,
                 ("RS274NGC","PARAMETER_FILE"):str(var)}
    monkeypatch.setattr(lc, "ini", Ini, raising=False)
    monkeypatch.setattr(rt, "read_var_file", slow)
    with c.running():
        first = g.link()
        quiet, emit, pub = g._quiet_step, g._trace.emit, g._ws_fanout_mod.StatusPublication
        def swap(st):
            if first_read.is_set() and not switched:
                new = tmp_path/"new.var"
                new.write_text("5221 22\n")
                os.utime(new, (var.stat().st_mtime+10,)*2)
                os.replace(new, var)
                second = s.connection(1).stat
                second.ini_filename = ini
                new_link = lf.publish(second)
                c.over[new_link] = 1
                switched.append(new_link)
            return quiet(st)
        def note(tag, *args, **kw):
            if tag == "poller.cycle_dropped":
                dropped.append(kw["at"])
            return emit(tag, *args, **kw)
        def record(**kw):
            if switched and kw["link"] is switched[0]:
                st = kw["status"]
                seen.append((st.g5x_index, st.wcs_table[0]["x"]))
            return pub(**kw)
        with patch.object(g, "_quiet_step", swap), patch.object(g._trace, "emit", note), \
             patch.object(g._ws_fanout_mod, "StatusPublication", record):
            try:
                lf.raw_status(first.status).ini_filename = ini
                assert c.until(lambda: bool(seen))
            finally:
                release.set()
            assert c.until(lambda: (2,22.) in seen)
            print("R836 late", dropped, seen)
            assert dropped and (2,77.) not in seen
```
