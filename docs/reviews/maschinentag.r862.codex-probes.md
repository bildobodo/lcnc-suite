# R862 · Gegenproben zur Gateway-Refaktorierung

Basis `0c344ca4`, Kandidat `dfce703d`. Die Änderungen der Gegenproben liegen nur im Speicher oder in einem temporären Verzeichnis. Kein Maschinenzugriff, kein Gate.

## Unveränderter Kandidat

Zwei gezielte Läufe im Export von `dfce703d` mit der Gateway-Virtualenv, Fake-LinuxCNC und `python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short` aus `lcnc-gateway/`. Alle 334 Tests und 207 Untertests bestanden. Der Socket-Test meldete drei Deprecation-Warnungen von websockets und uvicorn.

- 279 Tests, 204 Untertests in 44,78 s. Die Dateien waren `test_gateway_source.py`, `test_gateway_move.py`, `test_halshow_topology.py`, `test_status_cycle.py`, `test_trip_basis.py`, `test_trip_trace.py`, `test_bulk_pipeline.py`, `test_tool_load_gateway.py`, `test_toolsetter_sync.py`, `test_program_reload_unload.py`, `test_preview_poll_chain.py` und `test_preview_wait.py`.
- 55 Tests, 3 Untertests in 2,51 s. Aus `test_link_ownership.py` liefen `TheViewerInitCacheIsTheLinks`, `CachesFilledOnTheirOwnLink`, `TheBootConnectAtImport`, `ConnectLifecycle` und `test_what_the_gateway_keeps_of_a_connection_is_put_back_after_each_test`. Dazu kamen `test_ws_command_worker.py::TestAFrameSaysTheArmAsItIs`, `test_program_identity.py`, `test_write_right.py::TestTheSourceKeepsTheLists` und `test_console_guard.py::NothingUnderTheLinkLockWrites`.

## Nachweis, Sicht und Graph

Die Python-Blöcke lassen sich einzeln aus dem Wurzelverzeichnis des Kandidaten mit der Gateway-Virtualenv und `python -B -` ausführen. Der erste und dritte Block lesen die lokale Git-Historie.

| Fall | Ergebnis |
|---|---|
| HAL von `0c344ca4` nach `36a99326`, mit den Teststellen des Kopfes | `proof == []`. Die einzigen Zugriffe über die Teilgrenze sind `_parse_hal_signals`, `_halshow_topology` und `_invalidate_halshow_topology`. |
| MT-I378 · Unverändertes `move` für `_JOG_LEASE_FRAMES`, mit Teststellen | `proof == []`. Zugriff auf `gw_core` in Zeile 511, Import in 1450. Der Kindprozess endet mit Code 1 und `NameError: name 'gw_core' is not defined`. |
| MT-I379 · Fanout nach der unten gezeigten Vorbereitung, beide Seiten mit derselben Vorbereitung | `proof == []` für die Produkttexte. Der echte Ausdruck in `_loop_tick` liefert vor dem Umzug 2, danach 0. Für diesen Vergleich werden keine Teststellen übergeben. |
| MT-I382 · Ein Neuzuweiser und ein Änderer am selben Wörterbuch | Beide Mengen enthalten `edit` und `replace` und sind dasselbe Objekt. Nur `replace` deklariert `global x`. |

```python
import ast, sys, types, tempfile, unittest, subprocess, os
from pathlib import Path
from unittest.mock import patch
sys.path[:0] = ["scripts", "lcnc-gateway"]
import gateway_move as gm, gateway_source as gs, gateway_deps as gd
files = gs.sources()
G = "gateway.py"
tests = gm.tests_of()
print("HAL", gm.proof(gm.at_commit("0c344ca4"), gm.at_commit("36a99326"), tests))
with patch.object(gs, "LAYERS", (*gs.LAYERS, "gw_core.py")):
    broken = gm.move(files, ["_JOG_LEASE_FRAMES"], "gw_core.py")
    print("Jog", gm.proof(files, broken, tests))
    for i, line in enumerate(broken[G].splitlines(), 1):
        if "_JOG_LEASED_STARTS =" in line or line == "import gw_core":
            print(i, line)
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in broken.items():
            Path(tmp, name).write_text(text)
        env = dict(os.environ, PYTHONPATH=str(gs.HERE), LCNC_LOG_DIR=tmp, LCNC_NO_BINDING="1")
        r = subprocess.run([sys.executable, "-B", "-c",
            "import fake_linuxcnc; fake_linuxcnc.install(); import gateway"],
            cwd=tmp, env=env, text=True, capture_output=True, timeout=15)
        print("Import", r.returncode, r.stderr.splitlines()[-1:] )

    # Zweiten Schreiber der Phase vor dem Versuch an denselben Besitzer legen.
    g = files[G].replace("_shared_timing, _cycle_fault, _cycle_phase", "_shared_timing, _cycle_fault")
    g = g.replace('_cycle_phase = "connection"', '_cycle_started()')
    g += '\ndef _cycle_started():\n    global _cycle_phase\n    _cycle_phase = "connection"\n'
    before = {**files, G:g}
    names = ("_cycle_started _clients _ws_fanout _set_phase _phase_ring _phase_ring_idx "
             "_current_phase _cycle_phase _PHASE_RING_LEN _phase_started_at").split()
    moved = gm.move(before, names, "gw_core.py")
    # Import an der bisherigen Stelle des Fanout-Aufbaus.
    moved[G] = moved[G].replace("import gw_core\n", "").replace(
        "_status_tick_stats =", "import gw_core\n_status_tick_stats =")
    print("Fanout", gm.proof(before, moved, {}))
    clients = {1: None, 2: None}
    for m, scope in [(before, dict(_clients=clients)),
                     (moved, dict(gw_core=types.SimpleNamespace(_clients=clients)))]:
        e = next(k.value for k in ast.walk(ast.parse(m[G])) if isinstance(k, ast.keyword)
                 and k.arg == "clients" and isinstance(k.value, ast.IfExp) and "globals" in ast.unparse(k.value))
        print(ast.unparse(e), eval(compile(ast.Expression(e), "probe", "eval"), scope))

d = gd.Deps({G: "x = {}\ndef replace():\n    global x\n    x = {}\ndef edit(): x.clear()\n"})
print("sets", sorted(d.writers["x"]), sorted(d.changers["x"]), d.writers["x"] is d.changers["x"])
```

## Reichweite der Wächter

Der zweite Block ruft die jeweiligen unveränderten Tests auf. Er reicht ihnen die geänderten Quelltexte über `sources` und den entsprechenden Ausschnitt über `inspect.getsource`. Die geänderten Poller und Befehlspfade werden dabei nicht ausgeführt. Grün bedeutet, dass der betreffende Wächter die Variante durchlässt. Die Ergebnisse sind keine Aussage darüber, ob der gesamte Testsatz einen Mutanten übersehen würde.

| Wächter | Negativkontrolle, erkannt | Unentdeckt |
|---|---|---|
| MT-I380 · Keine Pause vom Latch bis zur Veröffentlichung | `await` in der Zeile von `_t_pub` | `await` im Argument `status` eine Zeile nach Aufrufbeginn |
| MT-I380 · Kein späterer globaler Stand neben `pub` | `_status_gen` zusätzlich lesen | Nach Auslagerung des Zählers auch mit zusätzlichem `gw_clock._status_gen` grün. Der Umzug allein ist grün. Beide Sichten ohne Fehler. |
| MT-I381 · Werkzeugmeldung | `TOOL_LOAD_OTHER = "File loaded"` im neuen Teil | `TOOL_LOAD_OTHER: str = "File loaded"` an derselben Stelle |

```python
import ast, sys, unittest, inspect
from unittest.mock import patch
sys.path[:0] = ["scripts", "lcnc-gateway"]
import gateway_source as gs, gateway_move as gm
import test_trip_basis as t
from test_tool_load_gateway import TestTheVocabulary
src, real = gs.sources(), inspect.getsource
G = "gateway.py"
def guard(case, name, files):
    def text(obj):
        if obj not in (t.gateway.ws_endpoint, t.gateway._status_poller):
            return real(obj)
        mod = ast.parse(files[G])
        fn = next(n for n in mod.body if isinstance(n, ast.AsyncFunctionDef) and n.name == obj.__name__)
        return "\n".join(files[G].splitlines()[fn.lineno-1:fn.end_lineno])
    compile(files[G], G, "exec")
    with patch.object(gs, "sources", lambda:files), patch.object(inspect, "getsource", text):
        res = unittest.TestResult()
        unittest.TestSuite([case(name)]).run(res)
        assert not res.errors and res.testsRun == 1, res.errors
        print("GREEN" if res.wasSuccessful() else "RED", name)

for old, new in [("_t_pub = time.monotonic()", "_t_pub = await asyncio.sleep(0, result=time.monotonic())"),
                 ("gen=_gen, status=st,", "gen=_gen, status=await asyncio.sleep(0, result=st),")]:
    assert src[G].count(old) == 1
    guard(t.ThePollerReadsOnceAndPublishesOnce, "test_no_await_between_the_read_and_the_publication",
          {**src, G:src[G].replace(old,new)})

def client(files, access=None):
    key = "                    pub = _published\n"
    assert files[G].count(key) == 1
    if access:
        files = {**files, G:files[G].replace(key,key+"                    _ = "+access+"\n")}
    assert gs.Joined(files).faults() == []
    guard(t.TheClientLoopReadsThePublicationOnce, "test_status_loop_reads_published_once_and_no_tick_global", files)
client(src, "_status_gen")
with patch.object(gs, "LAYERS", (*gs.LAYERS,"gw_clock.py")):
    g = src[G].replace("_shared_status, _published, _status_gen = status, tick, tick.gen",
                       "_shared_status, _published = status, tick\n    _generation(tick.gen)")
    g = g.replace("global _shared_status, _published, _status_gen, _status_event",
                  "global _shared_status, _published, _status_event")
    g += "\ndef _generation(n):\n    global _status_gen\n    _status_gen=n\n"
    base = {**src,G:g}
    after = gm.move(base, ["_status_gen","_generation"], "gw_clock.py")
    assert gm.proof(base,after,{}) == []
    client(after)
    client(after,"gw_clock._status_gen")
with patch.object(gs, "LAYERS", (*gs.LAYERS,"gw_words.py")):
    moved = gm.move(src, ["TOOL_LOAD_OTHER"], "gw_words.py")
    for annotation in ("", ": str"):
        part = "gw_words.py"
        m = {**moved,part:moved[part].replace('TOOL_LOAD_OTHER = "Another LinuxCNC or table file — check again"',
                                             'TOOL_LOAD_OTHER'+annotation+' = "File loaded"')}
        assert "File loaded" in m[part] and not gs.Joined(m).faults()
        guard(TestTheVocabulary, "test_the_gateways_words", m)
```

## Gegenrechnung zu MT-I382

Für alle drei Stände stimmt die aus den `global`-Anweisungen neu gebildete Menge mit `d.writers` überein. Der Fehler bei Mischformen ändert die vorgelegten Zahlen dieser Stände also nicht.

| Stand | Namen / Zeilen nach global | Namen / Zeilen einschließlich erkannter Änderungen im Wert |
|---|---:|---:|
| `0c344ca4` | 438 / 11220 | 593 / 15120 |
| `2345e598` | 50 / 2475 | 558 / 14836 |
| `dfce703d` | 50 / 2472 | 514 / 13068 |

```python
import sys, ast
from collections import defaultdict
sys.path[:0] = ["scripts", "lcnc-gateway"]
import gateway_deps as gd, gateway_move as gm
for rev in ("0c344ca4", "2345e598", "dfce703d"):
    d = gd.Deps(gm.at_commit(rev))
    pure = defaultdict(set)
    for f in d.functions:
        for n in ast.walk(d.at[f]):
            if isinstance(n, ast.Global):
                for k in n.names:
                    if k in d.at:
                        pure[k].add(f)
    print(rev, d.numbers(), pure == d.writers)
```
