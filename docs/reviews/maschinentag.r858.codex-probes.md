# R858 · Wecksignal und Refaktorierungsplan

## Poller am Stand `a0c8b9e601e0ceef968ad32a200f8a30547fd003`

Die beiden Proben benutzen den echten WebSocket-Einstieg des Gateways mit der vorhandenen Fake-Bindung. Den Block in einem temporären Export unter `lcnc-gateway/test_r858.py` ablegen und dort mit `python -m pytest -q -s test_r858.py` ausführen. Die Ereignisse bestimmen die Reihenfolge. Die Fristen begrenzen nur die Wartezeit bei einem Fehler.

1. **Verbindung während des Spindelblicks.** Die Probe hält den Aufruf im Executor an. Die Seite kommt, der echte Weckaufruf läuft und der Blick darf zurückkehren. Das Signal sah `[(1, False)]` (ein Client, kein wartendes Future). Danach meldete die Pausenfunktion `[(0.1, 1, 0)]` (Sekunden, Clients, neue Veröffentlichungen). Die letzte Assertion wird rot. Der Status kommt nach der unnötigen Pause an.
2. **Erstes Bild bei langsamer Abfrage.** Diese Probe beschreibt das bestehende Verhalten. Beim Zurückkommen einer Seite hielt ich den ersten neuen Poll bis zum ersten empfangenen Status an. Ausgabe `before, first, next: 2 2 3`. Die neue Seite kann zuerst die letzte Veröffentlichung bekommen. Auch vor der allerersten Seite war der Poller in Ruhe. Die zweite Probe dient der Eingrenzung der Aussage und gehört so nicht als Sollvorgabe in die Suite.

```python
import threading
from unittest.mock import patch
import test_rfl_spindle_gateway as sp

g = sp.gateway
CONTROLLER_RESTS = True

class TestWake(sp.wire._Wire):
    def test_join_during_watch(self):
        entered, resume, arrived = (threading.Event() for _ in range(3))
        pauses, signals = [], []
        end, rest = g._end_idle_rest, g._idle_rest
        before = g._status_gen

        def look(stat):
            entered.set()
            resume.wait(3)

        def wake():
            signals.append((len(g._clients), g._poll_rest is not None))
            end()
            arrived.set()

        async def record(seconds):
            if seconds == g._WATCH_WITHOUT_A_PAGE_S:
                pauses.append((seconds, len(g._clients), g._status_gen - before))
            await rest(seconds)

        with patch.object(g._rfl_spindles, "stopping", lambda: True), \
             patch.object(g, "_rfl_spindle_seen", look), \
             patch.object(g, "_idle_rest", record), \
             patch.object(g, "_end_idle_rest", wake), self.http() as http:
            try:
                self.assertTrue(entered.wait(2))
                with http.websocket_connect("/ws") as ws:
                    self.assertTrue(arrived.wait(2))
                    resume.set()
                    self.pump(ws, 2, until=lambda f: "trip_basis" in f)
                    self.assertGreater(self.shown(), before)
                    self.assertEqual(signals, [(1, False)])
                    self.assertEqual(pauses, [])
            finally:
                resume.set()

    def test_first_frame(self):
        import time
        entered, resume = threading.Event(), threading.Event()
        poll = g._poll_and_serialize

        def slow_poll():
            entered.set()
            resume.wait(4)
            return poll()

        with patch.object(g, "_POLLER_WITHOUT_A_PAGE_S", 60.0), self.http() as http:
            def idle():
                end = time.monotonic() + 3
                while time.monotonic() < end:
                    if not g._clients and g._poll_rest is not None:
                        return True
                    time.sleep(.005)
                return False

            self.assertTrue(idle())
            with self.page(http):
                pass
            self.assertTrue(idle())
            old = g._published.gen
            with patch.object(g, "_poll_and_serialize", slow_poll), http.websocket_connect("/ws") as ws:
                try:
                    self.assertTrue(entered.wait(2))
                    self.frames = []
                    self.pump(ws, 1, until=lambda f: "trip_basis" in f)
                    first = self.shown()
                finally:
                    resume.set()
                self.pump(ws, 2, until=lambda f: f.get("trip_basis", {}).get("gen", 0) > old)
                print("before, first, next:", old, first, self.shown())
                self.assertEqual(first, old)
                self.assertGreater(self.shown(), old)
```

In einer zweiten temporären Kopie habe ich in `gateway.py:3690–3691` ausschließlich die Bedingung vor der Pause ergänzt.

```python
                    await _watch_without_a_page()
                    if not _clients:
                        await _idle_rest(_WATCH_WITHOUT_A_PAGE_S)
```

Dort bestanden `TestWake::test_join_during_watch` und `test_rfl_spindle_gateway.py::TestAPageEndsThePauseWithoutOne`. Zwischen der zweiten Prüfung und dem Anlegen des Future gibt es keine Abgabe an die Ereignisschleife. Der Spindelblick einschließlich `_rfl_spindle_tick()` bleibt vollständig.

## Prüfgrenze der zwei Sekunden

`ActionLedger.quiet_s` zieht den letzten Endzeitpunkt ab. Bei `t = math.nextafter(127.0, 128.0)` ergibt `(t + 2.0) - t` in Python `1.9999999999999858`. Mit den neuen beiden Zeitpunkten ergibt sich `1.998999999999981` bzw. `2.0009999999999906`. Damit bleiben beide Seiten der Grenze unterscheidbar. Wer Gleichheit separat prüfen möchte, kann dafür einen exakt darstellbaren Endzeitpunkt wie `128.0` setzen.

## Plan v2 am Stand `fb3b0406`

Grundlage ist `~/claude-work/refactor/deps.py` (SHA-256 `76951cd8b13144b2f16d1599f5a1d8fc40191eb13e289e74a7a455acc2cea0f0`). Mit der Datei in einem Arbeitsverzeichnis und `gateway.py` von `fb3b0406` in `base/lcnc-gateway/` ergibt `python3 deps.py base` 1 352 Namen, drei Zweierkreise ohne Modulverdrahtung und 438 Namen in 11 215 Funktions- und Klassenzeilen bei Bindung an die Schreiber.

Die folgende Nachzählung als `order.py` mit `PYTHONHASHSEED=0 python3 order.py` und `PYTHONHASHSEED=4 python3 order.py` ausführen. Sie prüft dieselbe explizite Liste in beiden Läufen und rekonstruiert die durch gemeinsame Schreiber zusammengefassten Gruppen.

```python
import runpy, contextlib, io, sys
sys.argv = ['deps.py', 'base']
with contextlib.redirect_stdout(io.StringIO()):
    d = runpy.run_path('deps.py')
need, writers, ring = d['need'], d['writers'], d['ring_after']
plan = set("""_axis_joint_cache _kins_mode_cmd_cache _last_fault_latched _lcnc_pid _link _machine_limits _poll_cycle _published _rfl_current _rfl_task _scan_begins _scan_link _scan_looks _scan_owed _scan_run _scan_there _scan_took _shared_status _skip_flag_unknown _sl_latch _status_poller_task _tool_write_job _tool_write_seq _trip_baseline_seen _ts_readback_tried _unacked_trip""".split())
print("cut",len(plan), "ring",ring(plan)[:2], "omitted",sorted(plan-need),"instead",sorted(need-plan))
print("shared",len(d["multi"]), "single",sorted(plan-d["multi"]))
sets = [{k} for k in d["defs"]]
for v,ws in writers.items():
    if v not in plan:
        hit = [s for s in sets if s & (ws | {v})]
        sets = [s for s in sets if s not in hit] + [set.union(*hit)]
print('largest group',len(max(sets,key=len)),sorted(max(sets,key=len)))
print('ring left',sorted(ring(plan)[2]))
```

| Messung | Ergebnis |
|---|---|
| Planliste in beiden Läufen | 26 Werte, größter Kreis zwischen Gruppen 8 Namen, 137 Zeilen |
| Vorschlag mit Seed 0 | wie Planliste |
| Vorschlag mit Seed 4 | `_rfl_flag_task` und `_scan_run_count` anstelle von `_rfl_current` und `_scan_link` |
| Werte mit mehreren Schreibern | 44 insgesamt, 20 in der Planliste |
| Werte der Liste mit einem Schreiber | `_poll_cycle`, `_published`, `_rfl_current`, `_scan_link`, `_shared_status`, `_status_poller_task` |
| Größte verbleibende Gruppe | 16 Namen um `_clear_session_caches`, darunter `_read_ini_config`, `_parse_kins_decl`, `_joint_jog_facts` und `get_nc_files_dir` |
| Verbleibender Achterkreis | `_bound_instance`, `_bound_instance_alive`, `_ever_connected`, `_instance_ended`, `_link_seq`, `_on_instance_ended`, `_publish_link`, `_try_connect_lcnc` |

`deps.py:86–102` löst die Bindung zwischen Wert und bisherigen Schreibern rechnerisch auf. Eine zusammengefasste Gruppe allein zählt dort nicht als Kreis. Welche neuen Zugriffe die wirklichen Besitzeroperationen benötigen, muss die Nachmessung am gebauten Stand zeigen. In Zeile 111 entscheidet bei gleicher Zeilenzahl die Reihenfolge der Kandidaten. Ein stabiler zweiter Schlüssel wie der Name genügt für diesen Gleichstand.
