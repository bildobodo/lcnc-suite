# R835 · Codex · Dateizugriffe und Statusbild · 27. Dezember 2026

Geprüft im temporären Git-Archiv von `ac6712b226fab6e4e4b35e04206b55136a0d1d82` mit der Fake-Bindung und der Python-Umgebung des Gateways. Keine Maschine, keine VM und kein eigenes Merge-Gate. Alle Befehle ab `lcnc-gateway/`.

## Vorhandene Tests

```sh
python3 -m pytest -q -o addopts= test_no_stop_waits.py test_command_lock.py test_status_one_link.py test_stop_order.py test_link_ownership.py test_command_dispatch.py test_cal_gateway.py test_program_identity.py test_calc_lifetime_wiring.py test_status_runtime.py test_feature_switches.py test_status_cycle.py
```

`641 passed, 781 subtests passed in 93.96s`. Der separate Vergleich `git diff --check 1dc2c959 ac6712b2` meldet ein Leerzeichen am Zeilenende in `lcnc-gateway/test_no_stop_waits.py:238`.

## Zusätzliche Gegenproben

Den Python-Block als `test_r835.py` ins temporäre Gateway legen und separat mit `python3 -m pytest -q -s -o addopts= test_r835.py` ausführen. Ergebnis an diesem Kopf war `7 failed, 1 passed in 1.31s`. Die Tests prüfen die gewünschte Eigenschaft. Die eine bestandene Probe ist die Kontrolle mit derselben Datei unter `_beside`.

| Fall | Beobachtung |
| --- | --- |
| MDI mit bereits belegtem Werkzeugsetzerwert | `os.open` auf `MainThread`, Sperre belegt, Tür zu. Der Abort erreichte die Fake-Bindung erst nach Freigabe. Beide Antworten waren erfolgreich, `mode` und `mdi` gingen hinaus. |
| Kontrolle mit `_beside` | `os.open` auf `asyncio_0`, Sperre belegt, Tür offen. Der Abort erreichte die Bindung während der Wartezeit. |
| Tabelle fehlt, Pfad kalt | `get_tool_table` öffnet die INI in `get_tool_tbl_path`, `tool_table_preview` zusätzlich in `_tool_table_scope`. |
| Tabelle vorhanden, Pfad schon aufgelöst | Beide Befehle gelingen und beide öffnen beim jeweils ersten Zugriff die INI in `_tool_table_scope`. |
| G30 ohne aufgelösten Parameterpfad | `read_g30` öffnet die INI in `resolve_var_file_path`. |
| Wechsel während `g5x_index` | Vorher G54 X=1. Ein Drop bei `poll`. Drei folgende Veröffentlichungen jeweils `(2, 2.0, 2.0, 2.0)` für Index, aktives X, G54 X, G55 X. Erwartet bei Erhalt der letzten bestätigten Zeile war `(2, 2.0, 1.0, 2.0)`. |

Die 400 ms begrenzen die künstliche Wartezeit beim Öffnen von `sim.var`. Der Test stellt die Abort-Aufgabe der zweiten Seite mit `call_soon_threadsafe` in die Ereignisschleife. Gemessen wird, ob die Fake-Bindung den Abort vor Freigabe erreicht. Der Test erhebt keine reale Maschinenlatenz. Bei den INI-Proben genügt der Nachweis des synchronen Zugriffs im Hauptthread mit geschlossener Tür. Der WCS-Test benutzt `link_fixture.publish` und damit die echte Veröffentlichung einschließlich `_clear_session_caches`. Ein explizit unbekannter Wert für G54 wäre bei einer bewussten Invalidierung ebenfalls vertretbar. Dann die letzte Erwartung entsprechend anpassen.

```python
import asyncio
import os
import threading
import pytest
from unittest.mock import patch
import test_no_stop_waits as t

g = t.gateway
COLD_FACTS = CONTROLLER_RESTS = True


@pytest.mark.parametrize("control", [False, True])
def test_mdi(tmp_path, control):
    path = tmp_path / "sim.var"
    path.write_text("3009 2\n")
    real, log, finished = os.open, [], threading.Event()
    with t.made(t._Ask) as c:
        other = g.ClientState(ip="b", ws=None, armed=True)
        c.writer.armed_link = other.armed_link = g.link()
        g._cmd_lock = None
        g._shared_status = t.starts._payload(inpos=True, current_vel=0.)
        async def call(client, msg):
            g._write_right.set(g._receipt_right(client, msg["cmd"]))
            return await g.handle_command(msg, True, client.conn_key)
        async def drive():
            loop = asyncio.get_running_loop()
            stop = []
            def read(p, *args, **kw):
                if p == str(path) and not log:
                    lock = g._get_cmd_lock()
                    log.append((threading.current_thread().name, lock.locked(), lock._open))
                    def dispatch():
                        stop.append(asyncio.create_task(call(other, {"cmd":"abort"})))
                    loop.call_soon_threadsafe(dispatch)
                    log.append(("abort before release", finished.wait(0.4)))
                return real(p, *args, **kw)
            def abort():
                c.cmd.serial += 1
                finished.set()
            with patch.object(os, "open", read), patch.object(c.cmd, "abort", abort, create=True):
                if control:
                    async with g._get_cmd_lock():
                        await g._beside(g.read_var_snapshot, str(path), ["3009"])
                    reply = "direct _beside control"
                else:
                    reply = await call(c.writer, {"cmd":"mdi", "text":"#3009=3"})
                await asyncio.sleep(0)
                assert stop, reply
                result = await stop[0]
                print("PROBE mdi", log, reply, result, c.writes())
                assert result["ok"] and ("abort before release", True) in log
                assert "mdi" not in c.writes()
        with patch.dict(g._clients, {812:other}), patch.object(g, "_resolve_var_file_path", lambda: str(path)), \
             patch.object(g, "_ts_basis", {3009:{"value":2., "origin":"read"}}):
            asyncio.run(drive())


@pytest.mark.parametrize("cmd, warm", [
    ("get_tool_table", False), ("tool_table_preview", False),
    ("get_tool_table", True), ("tool_table_preview", True), ("read_g30", False)])
def test_cold(tmp_path, monkeypatch, cmd, warm):
    ini, table = str(tmp_path/"m.ini"), str(tmp_path/"tool.tbl")
    monkeypatch.setenv("LCNC_INI_FILE", ini)
    log = []
    class Ini(t.TestTheInstallationsFacts.Ini):
        FACTS = {("EMCIO","TOOL_TABLE"):table, ("KINS","KINEMATICS"):"trivkins",
                 ("TRAJ","COORDINATES"):"XYZ", ("TRAJ","LINEAR_UNITS"):"mm"}
        def __init__(self, path):
            lock = g._get_cmd_lock()
            if lock.locked() and not lock._open:
                import traceback
                log.append((cmd, warm, threading.current_thread().name, [f.name for f in traceback.extract_stack()[-5:-1]]))
    with t.made(t._Ask) as c:
        t.current().stat.ini_filename = ini
        g._status_runtime.invalidate_var_file_path()
        monkeypatch.setattr(g, "_tool_tbl_path", None)
        monkeypatch.setattr(g, "_tool_scope_cache", None)
        monkeypatch.setattr(t.linuxcnc, "ini", Ini, raising=False)
        if warm:
            (tmp_path/"tool.tbl").write_text("T2 P2 Z20 D2\n")
            assert g.get_tool_tbl_path() == table
        result = c.send({"cmd":cmd})
        print("PROBE", cmd, warm, result.get("ok"), result.get("error"))
        print("PROBE closed", log)
        assert not log


def test_wcs():
    import test_status_one_link as s
    import link_fixture as lf
    c, changed, rows, drops = s.TestOneLinkOnePicture(), [], [], []
    with c.running():
        first = g.link()
        def switch(name):
            if name == "g5x_index" and not changed:
                new = lf.publish(s.connection(1).stat)
                c.over[new] = 1
                changed.append(new)
        emit, pub = g._trace.emit, g._ws_fanout_mod.StatusPublication
        def note(tag, *args, **kw):
            if tag == "poller.cycle_dropped":
                drops.append(kw["at"])
            return emit(tag, *args, **kw)
        def record(**kw):
            if changed and kw["link"] is changed[0]:
                st = kw["status"]
                rows.append((st.g5x_index, st.g5x_offset[0],
                             st.wcs_table[0]["x"], st.wcs_table[1]["x"]))
            return pub(**kw)
        before = g._wcs_cache[0]["x"]
        with patch.object(g._trace, "emit", note), patch.object(g._ws_fanout_mod, "StatusPublication", record):
            object.__setattr__(first, "status", s._Counted(lf.raw_status(first.status), switch))
            assert c.until(lambda: len(rows) >= 3)
        print("PROBE wcs", before, drops, rows[:3])
        assert before == 1 and drops == ["poll"]
        assert rows[:3] == [(2, 2., 1., 2.)] * 3
```
