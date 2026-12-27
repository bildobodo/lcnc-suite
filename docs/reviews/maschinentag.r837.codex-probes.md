# R837 · Codex · Abbruch bei Start ab Zeile und Wechsel der Verbindung · 27. Dezember 2026

Geprüft im temporären Git-Archiv von `abc49c91a8ac8e26182e87c4bac519b197eaf1b3` gegen `8820db4d`, mit der Python-Umgebung des Gateways und Fake-Bindung. Keine VM, kein Maschinenzugriff, kein Merge-Gate. `git diff --check 8820db4d..abc49c91` ist sauber.

## Wiederholung

Ab `lcnc-gateway/` ausführen. Die drei zusätzlichen Dateien entstehen jeweils aus dem Python-Block in [R835](maschinentag.r835.codex-probes.md), [R836](maschinentag.r836.codex-probes.md) und diesem Beleg. Jeder Aufruf läuft in einem eigenen Prozess.

```sh
python3 -m pytest -q -o addopts= test_no_stop_waits.py test_command_lock.py test_status_one_link.py test_stop_order.py test_link_ownership.py test_command_dispatch.py test_cal_gateway.py test_program_identity.py test_calc_lifetime_wiring.py test_status_runtime.py test_feature_switches.py test_status_cycle.py test_bulk_pipeline.py test_button_gates.py test_button_gates_d.py test_button_gates_r208.py test_console_guard.py test_coord_gateway.py test_start_coord.py test_toolsetter_basis.py test_var_file_cache.py test_rest_gateway.py
python3 -m pytest -q -o addopts= test_rfl_guard.py test_rfl_spindle_gateway.py
python3 -m pytest -q -s -o addopts= test_r835.py
python3 -m pytest -q -s -o addopts= test_r836.py
python3 -m pytest -q -s -o addopts= test_r837.py
```

| Lauf | Ergebnis |
| --- | --- |
| Vorhandene Tests, erste Zeile | 1.161 bestanden, 2.148 Untertests bestanden |
| Vorhandene Tests zu Start ab Zeile | 82 bestanden, 117 Untertests bestanden |
| R835 und R836 | 8 und 10 bestanden. Nach dem Wechsel las `asyncio_0` das Verzeichnis und die Einheit. Der Abort kam jeweils vor der Freigabe an. Nach dem verworfenen Bild zeigte G54 bei aktivem G55 die Folge 1 → 22. |
| R837 | `4 failed, 6 passed in 5.11s` |

## Was die zehn Zusatzfälle unterscheiden

Beim Start ab Zeile geht `auto_run` für Zeile 2 mit X=11 und G21 zweimal an `handle_command`. Die zweite Nachricht trägt die Einwilligung der ersten. Die Fake-Steuerung bleibt bei X=10. Das Ende der Bewegung und der Programmstart sind kein Teil des Nachweises. Die INI ist außer im lesbaren Vergleichsfall nicht lesbar. An genau einer Öffnung reiht die Probe den Abort der zweiten Seite in einem eigenen Kontext ein. Das Ereignis `done` kommt aus dem Aufruf von `cmd.abort`. Die 400 ms begrenzen nur die künstliche Wartezeit der Datei.

| Fall | Befehlssperre belegt / für Stopps offen | Ergebnis |
| --- | --- | --- |
| `beside` bei der Bestätigung in `_command_facts` | ja / ja | Abort bei wartender Datei, die Bestätigung endet mit `A stop came first — press again`, keine Moduswahl, kein MDI. |
| `prework` im Hintergrundauftrag | ja / nein | `command_0` wartet über `_write_prework → _decl_facts → _kins_is_switchable → _parse_kins_decl → _ini_open`. Erst nach Freigabe kommt der Abort durch. Im Protokoll steht `mode`. |
| `entry` bei der Positionsprüfung | nein / nein | `MainThread` wartet über `_rfl_sequence → _rfl_entry_reached → get_machine_units → _linear_units_word → _ini_open`. Erst nach Freigabe kommt der Abort durch. Zuvor gingen `mode` und `mdi` hinaus. |
| `warm` mit lesbarer INI | – | Die Sequenz erreicht MDI ohne die Fehlerbedingung. Der abschließend gesendete Abort gelingt. |

Bei der Vorschau laufen der echte Zulassungsaufruf und die Bildung des Kontexts. Ein zweiter Thread veröffentlicht den neuen Link über `link_fixture.publish`. Die Probe dekodiert die Eingabe des Workers und ersetzt dessen Ausführung. Der alte Status hat G54, der neue G55. Beide nennen denselben INI-Pfad. Die neue Verbindung würde `inch` liefern.

| Fall | Einheit gelesen bei | Zulassungs-Poll | Worker erhält |
| --- | --- | --- | --- |
| `failure` ohne Wechsel, INI-Fehler | alt, einmal im Thread | alt | G54, mm als Ersatz |
| `read` und `valid_read`, Wechsel bei der Einheitenlesung | alt und neu, beide im Thread | neu | G55, in |
| `admission`, Wechsel im Poll nach Lesefehler | nur alt | alt | **G55, mm** |
| `valid`, Wechsel im Poll nach erfolgreicher Lesung von mm | nur alt | alt | **G55, mm** |

Zur Eingrenzung habe ich in einem zweiten Archiv direkt nach `self.live_seeds(stat)` im ungebundenen Zweig einen Vergleich mit `conn` eingefügt und bei Wechsel den Auftrag als `discarded` beendet. Alle fünf Einheitenfälle bestanden. Bei beiden späten Wechseln bekam der Worker keinen Auftrag. Die Probe prüft keine spätere Neuplanung.

Der zehnte Fall wechselt nach der fertigen Dateilesung und vor `_put_wcs_rows` die Generation. G54 X und Änderungszeit blieben zunächst bei `(1, 1001)`, die nächste Lesung brachte `(22, 1003)`. Weder 77 noch 1002 wurden übernommen.

## test_r837.py

```python
import asyncio
import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import msgspec
import pytest
import test_no_stop_waits as t
import link_fixture as lf
import test_status_runtime as sr

g, lc = t.gateway, t.linuxcnc
COLD_FACTS = CONTROLLER_RESTS = True


@pytest.mark.parametrize("when", ["failure", "read", "admission", "valid", "valid_read"])
def test_units(tmp_path, monkeypatch, when):
    path = str(tmp_path / "machine.ini")
    seen, jobs, polled, changed = [], [], [], []
    with t.made(t._Ask) as c, ThreadPoolExecutor(1) as pool:
        old, new = t.current().stat, lc.stat()
        for idx, st in enumerate([old, new], 1):
            st.ini_filename, st.g5x_index = path, idx
            st.inpos, st.current_vel, st.interp_state = True, 0., lc.INTERP_IDLE

        def change():
            if not changed:
                changed.append(pool.submit(lf.publish, new, c.cmd).result(2))

        class Ini(t.TestTheInstallationsFacts.Ini):
            def __init__(self, path):
                self.first = g.current_link() is first

            def find(self, section, key):
                if key != "LINEAR_UNITS":
                    return super().find(section, key)
                seen.append((self.first, threading.current_thread().name))
                if self.first and when in ("read", "valid_read"):
                    change()
                if self.first and when.startswith("valid"):
                    return "mm"
                if self.first:
                    raise OSError("temporarily unreadable")
                return "inch"

        def poll():
            polled.append("old")
            if when in ("admission", "valid"):
                change()

        def worker(data, *args):
            ctx = msgspec.msgpack.decode(data)
            jobs.append((ctx["g5x_index"], ctx["units"]))
            return 1, b"", b""

        first = lf.publish(old, c.cmd)
        monkeypatch.setattr(lc, "ini", Ini, raising=False)
        monkeypatch.setattr(old, "poll", poll)
        monkeypatch.setattr(new, "poll", lambda: polled.append("new"))
        monkeypatch.setattr(g, "_ts_basis", {3009:{"value":2., "origin":"read"}})
        with patch.object(g._bulk, "_run_gcode_worker_blocking", worker):
            asyncio.run(g._bulk.refresh_gcode_preview(c.prog))
        print("R837", when, seen, polled, jobs)
        assert all(name != "MainThread" for _, name in seen)
        if when == "failure":
            assert len(seen) == 1 and jobs == [(1, "mm")]
        else:
            assert changed and changed[0] is g.current_link()
            assert not jobs or (jobs == [(2, "in")] and "new" in polled)


def test_swap_at_put(tmp_path):
    case = sr.TestPollStatus()
    case.var = str(tmp_path / "p.var")
    st = case._stat()
    st.ini_filename = "/m.ini"
    rt = sr._runtime(stat=st)
    rt.resolve_var_file_path = lambda: case.var
    case._var(1.)
    rt._wcs_from_file()
    first = case.at
    case._var(77.)
    look = rt._look

    def switch(*args):
        result = look(*args)
        rt.invalidate_var_file_path()
        case._var(22.)
        return result

    with patch.object(rt, "_look", switch):
        rt._wcs_from_file()
    get = lambda: (rt.wcs_cache[0]["x"], rt._wcs_var_file_mtime)
    before = get()
    rt._wcs_from_file()
    print("R837 swap", before, get())
    assert (before, get()) == ((1., first), (22., case.at))

@pytest.mark.parametrize("stop_at", ["entry", "prework", "warm", "beside"])
def test_rfl(tmp_path, monkeypatch, stop_at):
    import traceback
    with t.made(t._Ask) as c:
        st = t.current().stat
        st.task_state = lc.STATE_ON
        ini = st.ini_filename = str(tmp_path / "machine.ini")
        st.position, st.g5x_offset, st.g92_offset = (10., 0., 0.), (0.,)*9, (0.,)*9
        with g._link_lock:
            g._clear_session_caches()
        g._cmd_lock = None
        g._shared_status = t.starts._payload(inpos=True, current_vel=0.)
        other = g.ClientState(ip="b", ws=None, armed=True)
        c.writer.armed_link = other.armed_link = g.link()
        seen, pending, early, done = [], [], [], threading.Event()
        loop = None
        confirming = False

        def abort():
            c.cmd.serial += 1
            done.set()

        async def stop():
            g._write_right.set(g._receipt_right(other, "abort"))
            return await g.handle_command({"cmd":"abort"}, True, other.conn_key)

        def schedule():
            pending.append(asyncio.create_task(stop()))

        def file(path):
            if path == ini and stop_at != "warm":
                names = [frame.name for frame in traceback.extract_stack()]
                who = threading.current_thread().name
                seen.append((who, names[-7:-1]))
                if not early and ((stop_at == "entry" and "_rfl_entry_reached" in names)
                                  or (stop_at == "beside" and confirming and "_command_facts" in names)
                                  or (stop_at == "prework" and who.startswith("command_") and "_write_prework" in names)):
                    early.append(None)
                    lock = g._get_cmd_lock()
                    print("R837 lock", stop_at, lock.locked(), lock._open)
                    loop.call_soon_threadsafe(schedule, context=contextvars.Context())
                    early[0] = done.wait(0.4)
                    print("R837 blocked", stop_at, who, names[-7:-1], early)
                raise OSError("INI not readable")
            return t.TestTheInstallationsFacts.Ini(path)

        monkeypatch.setattr(g, "_ini_file", file)
        monkeypatch.setattr(g, "_linear_units_cache", None)
        monkeypatch.setattr(g, "_ts_basis", {3009:{"value":2., "origin":"read"}})
        msg = {"cmd":"auto_run", "line":2, "entry_x":11., "entry_units":"G21", "attempt":1,
               "check":{"calc":"none"}, **t.program(c)}

        async def run():
            nonlocal loop, confirming
            loop = asyncio.get_running_loop()
            g._write_right.set(g._receipt_right(c.writer, "auto_run"))
            one = await g.handle_command(msg, True, c.key)
            g._write_right.set(g._receipt_right(c.writer, "auto_run"))
            confirming = True
            two = await g.handle_command({**msg, "consent":{"ask_id":one["ask"]["ask_id"], "kind":"unchecked"}}, True, c.key)
            if stop_at == "beside":
                assert early == [True] and not c.writes(), two
            else:
                assert two.get("rfl") == "accepted", two
            task = g._rfl_task
            if task:
                await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
            await asyncio.sleep(0)
            if not early:
                schedule()
            reply = await asyncio.wait_for(pending[0], 2)
            print("R837 stop", stop_at, two.get("rfl", two.get("error")), early, reply, c.writes(), done.is_set())
            assert reply["ok"] and done.is_set()
        with patch.dict(g._clients, {812:other}), patch.object(c.cmd, "abort", abort, create=True):
            asyncio.run(run())
        if stop_at == "warm":
            assert "mdi" in c.writes() and not early
        assert early in ([], [True]) and all(name != "MainThread" for name, _ in seen)
```
