# R817 · Gegenproben zur Statuswahrheit, Stufe 3 · 25. Dezember 2026

Zwei getrennte temporäre Git-Auszüge. Die zusätzlichen Prüfungen liefen nur dort. Für die Python-Fälle die jeweilige Datei in `lcnc-gateway/` ablegen und dort einzeln mit `python -m pytest -o addopts= -q -s test_r817_NAME.py` aus der Gateway-Umgebung starten. Die Fixtures installieren die Fake-Bindung. Die beiden WebSocket-Prüfungen der Werkzeugdatei und des ersten Bildes benutzen den lokalen TestClient. Die Vitest-Fälle laufen in `lcnc-webui/`. Die roten Zusatzfälle sind unabhängig von den grünen Bestandstests.

## Bestandsprüfungen

| Kopf | Auswahl | Ergebnis |
|---|---|---|
| `2baf19ba` | `test_status_age.py test_status_cycle.py` | 27 grün, 388 Subtests |
| `2baf19ba` | `test_jog_lease_gateway.py test_write_right.py test_program_reload_unload.py` | 186 grün, 103 Subtests |
| `2baf19ba` | `src/ws/statusStore.test.ts` | 68 bestehende Fälle grün, Zusatzfall B rot |
| `92230199` | `test_cycle_reads.py test_side_read.py test_status_runtime.py test_status_age.py test_status_cycle.py test_program_identity.py test_path_kinds_worker.py test_typecheck_findings.py test_bulk_pipeline.py test_console_guard.py test_var_file_cache.py test_cal_gateway.py` | 421 grün, 566 Subtests |
| `92230199` | `scripts/test_fetch_firefox.py` und `test_native_stage.py::test_the_silent_clients_burst_lies_across_the_end_of_its_right` | 21 grün |

Für die Wiederholung waren die Unterprogramme und der Firefox-Pin aus demselben Commit nötig. Im ersten Teilauszug fehlten diese Dateien. Die Test-Sockets von asyncio und GPG-Agent brauchen lokale Socket-Rechte. Kein Produktpatch, kein eigener Lauf auf der LAN-Sim, kein Browser- oder Merge-Gate.

## A · MT-I296 · Warnung vor der ersten Veröffentlichung

An `2baf19ba` kam über den Draht `['pong', 'status_stopped']`, kein Status. Nur die Wartezeit der Wache ist verkürzt. `test_r817_first.py` belegt die Zustellung.

```python
from test_status_cycle import gateway as g, ws_worker, _boom
from unittest.mock import patch

def test_first():
    with ws_worker._Harness(), patch.object(g, '_published', None), patch.object(g,'_sl_tick',_boom), patch.object(g,'_STATUS_STOPPED_S',0.5),ws_worker.TestClient(g.app) as client, client.websocket_connect('/ws') as ws:
        frames=[f.get("type") for t,f in ws_worker._drain(ws, 4,stop=lambda f:f.get('type')=='status_stopped')]
        print("R817 first",frames)
        assert 'status_stopped' in frames and 'status' not in frames
```

Die Seite ist verbunden. `src/r817.test.ts` ergibt noch nach 24 Blicken `statusFresh=false`, `statusStale=null`, einen gefüllten `statusStopped`. Die letzte Bedingung übernimmt das Prädikat aus `App.vue:255`. Die zusätzliche Erwartung ist rot.

```ts
import "./testGlobals";
import { it, vi, expect } from "vitest";
vi.mock("./lcncWs",()=>({connected:{value:true}}));
import {lookAtStatus,statusStale} from "./statusWatch";
import {resetOnClose,handleStatusStopped,statusStopped,statusFresh} from "./ws/statusStore";
it("R817: after first poll fails, a connected page can show the stopped banner", ()=>{
 resetOnClose();
 handleStatusStopped({part:"poll_and_serialize",why:"no answer"});
 for (let i=0;i<24;i++) lookAtStatus();
 console.log("R817",statusFresh.value,statusStale.value,statusStopped.value);
 expect(statusStale.value !== null && !!statusStopped.value).toBe(true);
});
```

## B · MT-I297 · Der eingereihte Frame ist älter als die Meldung

An `src/ws/statusStore.test.ts` angehängt. Die Testuhr bildet die Reihenfolge eines ausgesetzten Zeichenframes nach. Beim ersten `flushRaf()` wird der Fehler zu `null`. Ein weiterer Status ist bis dahin gar nicht eingetroffen. Die reguläre Gegenrichtung im Bestandstest bleibt grün.

```ts
it("R817: an adoption of the last pre-fault frame must keep the later warning", () => {
  handleStatusMessage({ type: "status", data: { n: 1 } });
  const fault = {part: "status core", why: "no answer"};
  handleStatusStopped(fault);
  expect(statusStopped.value).toEqual(fault);
  flushRaf();
  expect(statusStopped.value).toEqual(fault);
  handleStatusMessage({type: "status", data: { n: 2 }});
  flushRaf();
  expect(statusStopped.value).toBeNull();
});
```

## C und E · MT-I298 und MT-I300 · Instanzprüfung und G54

`test_r817_pool.py` am Kopf. Der erste Fall protokolliert den Hänger, sein Kontrollpunkt nach Freigabe ist grün. Der einzige Arbeitsplatz im Standardpool ist belegt, der eigene Abfragethread ist frei. Der Spindelblick kam durch. Nach 350 ms stand der Poller in `gateway.py:3243`, ein Auftrag wartete, null Polls. Nach Freigabe kam der erste Poll. Das Client-Objekt dient nur zum Umschalten des Pollers von null auf eine Seite. Gemessen wird der Eintritt in die Abfrage, unabhängig vom späteren Bau eines Frames.

Der zweite Fall ist rot. Die Nebenlesung hat die alten Daten bereits gelesen. Allein beim anschließenden Abfragen des Dateizeitpunkts fehlt die Datei vorübergehend. Direkt nach der belegten Übernahme sind Cache-X und Herkunftsbeleg-X beide 8. Beim nächsten echten `poll_status()` mit G59 aktiv ist `wcs_table[0].x` wieder 0, der Beleg enthält weiter 8. Kein Uhrsprung.

```python
import asyncio, time, threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from test_cycle_reads import gateway as g, a_loaded_machine, raw_status, side_read

def test_pool():
    async def check():
        loop=asyncio.get_running_loop()
        pool=ThreadPoolExecutor(max_workers=1)
        loop.set_default_executor(pool)
        gate=threading.Event()
        occupied=threading.Event()
        def stand():
            occupied.set()
            gate.wait(5)
        loop.run_in_executor(None,stand)
        assert occupied.wait(1)
        hits=[]
        real = g._poll_and_serialize
        def poll():
            hits.append('poll')
            return real()
        blink=[]
        with patch.object(g,'_clients',{}), patch.object(g,'_rfl_spindle_seen',lambda *_:blink.append(1)),patch.object(g,'_poll_and_serialize',poll):
            await asyncio.wait_for(g._watch_without_a_page(),1)
            assert blink
            g._clients[1]=object()
            task=asyncio.create_task(g._status_poller())
            try:
                await asyncio.sleep(0.35)
                print('R817 pool blocked',len(blink),len(hits),task.get_stack()[-1].f_lineno,pool._work_queue.qsize())
                gate.set()
                for i in range(100):
                    if hits: break
                    await asyncio.sleep(.005)
                print('R817 pool released',len(hits))
                assert hits
            finally:
                gate.set()
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
    with a_loaded_machine():
        asyncio.run(check())

def test_late_wcs():
    with a_loaded_machine():
        stat=raw_status(g.current_link().status)
        stat.g5x_index=6
        rt=g._status_runtime
        gate,seen=threading.Event(),threading.Event()
        def read(key):
            data=rt._read_var_rows(key)
            seen.set()
            gate.wait(3)
            return data
        side=side_read.SideRead('parameter file',read, refresh_s=0.1)
        with patch.object(rt,'_in_cycle',lambda:True), patch.object(rt,'_var_side',side),patch.object(rt,'_wcs_var_file_mtime',None),patch.object(rt,'_var_ahead',None):
            try:
                rt._wcs_from_file()
                assert seen.wait(1)
                with patch('os.path.getmtime',side_effect=FileNotFoundError()):
                    at=rt.var_file_time()
                g._adopt_m535_datum((8.,0.,0.),True,whole=True,owner=g.current_link(),step='probe',file_at=at)
                print('R817 G54 before',at,rt.wcs_cache[0]['x'],g._prov_cache[1]['x'])
            finally:
                gate.set()
            for i in range(200):
                if not side._out: break
                time.sleep(.001)
            payload=rt.poll_status()
            print('R817 G54 after',stat.g5x_index,payload.wcs_table[0]['x'],g._prov_cache[1]['x'])
            assert payload.wcs_table[0]['x']==8
```

## D · MT-I299 · Werkzeugdatei auf einer laufenden Seite

`test_r817_active.py` am Kopf. Vor dem Wechsel wurde ein Status empfangen. Nur der Existenztest für `tool.seed.json` wartet, die Bibliothek hat noch keinen Eintrag für die INI. Während der 2,6 s kamen 75 neue Publikationen und kein neuer Status beim Client an. Erste Statuszeiten ab Eintritt in die Lesung in Sekunden waren 2,601 / 2,601 / 2,633 / 2,667. Kein `status_stopped`. Die Erwartung eines Bildes zwischen 0,4 und 2,5 s ist rot. Dasselbe auf einer neuen Seite mit von Beginn an blockiertem Dateizugriff ergab den ersten Status ebenfalls bei 2,601 s.

```python
from test_cycle_reads import gateway as g, a_loaded_machine, ws_worker, raw_status
from threading import Event,Timer
from unittest.mock import patch
from pathlib import Path
import time

def test_active():
    gate,seen=Event(),Event()
    real=Path.is_file
    delta=[]
    with a_loaded_machine() as d:
        stat = raw_status(g.current_link().status)
        stat.tool_in_spindle=1
        def blocked(path):
            if str(path)==d+'/tool.seed.json':
                seen.set()
                gate.wait(5)
            return real(path)
        store=g.ToolLibraryStore(Path(d)/'empty.json',g._current_ini_path,seed_path=g._tool_library_seed_path)
        with patch.object(g,'_tool_lib_store',store),ws_worker.TestClient(g.app) as client,client.websocket_connect('/ws') as ws:
            def status(f):
                return f.get('type') in ('status','status_delta')
            assert any(status(f) for _,f in ws_worker._drain(ws,3,stop=status))
            with patch.object(Path,'is_file',blocked):
                stat.tool_in_spindle=2
                try:
                    assert seen.wait(2)
                    gen,at=g._published.gen,time.monotonic()
                    def free():
                        delta.append(g._published.gen-gen)
                        gate.set()
                    Timer(2.6,free).start()
                    frames=ws_worker._drain(ws,3)
                    times=[round(t-at,3) for t,f in frames if status(f)]
                    print('R817 active',delta,times[:6], 'stopped',sum(f.get('type')=='status_stopped' for t,f in frames))
                    assert any(.4<t<2.5 for t in times)
                finally:
                    gate.set()
```

## F · MT-I301 · Wieder gelesene Einheit

`test_r817_local.py` am Kopf. Die echte INI-Fixture kennt mm, nur `find("TRAJ","LINEAR_UNITS")` wirft vorübergehend. Die erzwungene Auffrischung über die Uhr trennt den Lesefehler vom Zustand des Clients. Erste Antwort `Answer(ready=True, value=_LinkFacts(unit=None), why=None)`, Anzeige `unit_other`. Danach liegen `unit='mm'` und über `_cal_wire` wieder `active` vor. Für denselben Client ergibt `_probe_state_for` weiter `None`. Es fehlt die Berichtigung.

```python
from test_cycle_reads import gateway as g, a_loaded_machine, _Ini, ws_worker, side_read
from types import SimpleNamespace
import time
from unittest.mock import patch
from threading import Event

def test_failed_unit():
    with a_loaded_machine(), patch.object(g, '_cal_record', return_value={'state':'active','unit':'mm','value':0.25,'rev':2}):
        seq = g.current_link().seq
        cli = SimpleNamespace(probe_state_sent=None)
        t = [0.]
        reader = side_read.SideRead('link facts',g._read_link_facts,refresh_s=2,clock=lambda:t[0])
        original = _Ini.find
        def find(self, sec, opt, *arg):
            if (sec,opt)==('TRAJ','LINEAR_UNITS'):
                raise OSError('transient INI read')
            return original(self,sec,opt,*arg)
        with patch.object(g, '_link_facts',reader):
            with patch.object(_Ini,'find',find):
                reader.ask(seq)
                assert ws_worker._until(lambda: not reader._out)
                print("R817 fault",reader.ask(seq))
                state = g._probe_state_for(cli)
                print("R817 first", state and state["probe_calibration"], cli.probe_state_sent)
            t[0]=3
            reader.ask(seq)
            assert ws_worker._until(lambda: not reader._out)
            print("R817 recovered",reader.ask(seq), g._cal_wire(seq))
            state=g._probe_state_for(cli)
            print("R817 update",state)
            assert state and state['probe_calibration']['state']=='active'
```

## Nachprüfung der Laufprotokolle

Für `right-hb-queued` stammen alle drei `report.json` und `logs/trace.ndjson` aus `~/claude-work/live-tier/`, jeweils am Produktstand `6d7b02e8`. Die Zeiten sind Differenzen innerhalb derselben Gateway-Spur. Bezug ist `safety.hb_stall_disarmed`.

| Lauf | Alter des letzten Zeichens | Lesungen gelaufen / abgelehnt | MDI | Weg in Zielrichtung |
|---|---:|---:|---|---:|
| `r712b-main-20261225T160305` | 3977 ms | 28 / 0 | `ws.command_queue_wait` bei −527,971 ms, Antwort ok | 98,83325 mm |
| `tool-right-20261225T162054` | 3861 ms | 16 / 12 | `ws.command_denied` bei +12,783 ms, Not armed | praktisch 0 |
| `tool-main-20261225T162447` | 3622 ms | 9 / 19 | `ws.command_denied` bei +3,127 ms, Not armed | praktisch 0 |

`gateway.py:22515–22526` misst am Verlassen der Warteschlange. Der erste Zeitabstand ist dadurch kein Zeitstempel des Maschinenaufrufs. Beim Entzug stand in dieser Spur `inflight_cmd=null`. Die beiden grünen Berichte belegen jeweils die Teilung der Warteschlange. Das unveränderte Urteil in `scripts/test_support/native_cases.py:152 ff.` prüft Bewegung vor der Frage, ob der Fall vollständig war.

Für die Browserkorrektur zeigen die vorhandenen `~/claude-work/status-truth/slow1.log` bis `slow3.log` vier rote alte Fälle, vier grüne verlangsamte neue und die grünen Reihen mit 13 bzw. 6 Fällen. Kein eigener Browserlauf.
