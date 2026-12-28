# R857 · Gegenproben zum Umzug der Gateway-Funktionen

Geprüfter Stand `fb3b0406001d3848b363ceca77c27ef972e82a4b`. Die drei kleinen Proben simulieren den in R857 vorgeschlagenen Umzug. Sie belegen Grenzen der heutigen Prüfwerkzeuge. Es gibt noch kein ausgelagertes `lcnc_link.py`.

## Befund und Abnahmekriterium für R0

| Probe | Beobachtung am Ausgangsstand | Was mit R0 gelten soll |
|---|---|---|
| `link_fixture.py:147–165` | Bei gleichem Aufrufstapel und gesetztem Statusbild zählt ein `open` aus `gateway.py` einmal, aus `lcnc_link.py` keinmal. Die Suche erreicht den Testrahmen, ohne `gateway.py` gesehen zu haben. | Jeder der beiden Produktaufrufe meldet genau eine Warteoperation. Ein direkter Aufruf aus dem Test bleibt ausgenommen. Auch einen Aufruf ohne verbleibenden Gateway-Rahmen prüfen. |
| `test_no_stop_waits.py:470–477` | Der erlaubte Aufrufer `_errand_turn` bleibt bestehen. Eine zweite Funktion mit direktem Sperraufruf lässt die Prüfung scheitern. Mit vorangestelltem `core.` bleibt sie grün. Die beobachtete Anzahl erlaubter Aufrufer ist weiterhin eins. | Beide Zusatzaufrufe und ein importierter Alias müssen auffallen. Nur der erlaubte Aufrufer allein besteht. Zusätzlich den erlaubten Aufrufer durch einen anderen ersetzen, bei gleicher Zahl. |
| `scripts/test_select/rules.py:413–428,518 ff.` | Beide Einzelpfade gelten als zugeordnet und wählen Backend. Nur `gateway.py` meldet hier die beiden Live-Prüfungen als geschuldet. | Den neuen Kernpfad allein abfragen. Für den übernommenen Umfang bleiben `twp-buttons` und `perf-matrix` geschuldet. Ein gemeinsamer Diff mit `gateway.py` verdeckt die Lücke. |

## Reproduktion

Im Wurzelverzeichnis des genannten Stands mit Python 3 ausführen. Die erste Probe verwendet den echten Detektor mit fest vorgegebenem `_image_taken()` und synthetischen Dateinamen. Die zweite führt die originale Prüfmethode mit einem minimalen Quelltext aus. Die dritte ruft die tatsächliche Pfadregel ab. Sie startet keine ausgewählten Tests.

```python
from pathlib import Path
import ast, sys
from scripts.test_select.rules import decide

G = Path("lcnc-gateway")
def function(file, name):
    tree = ast.parse((G / file).read_text())
    return next(n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
def run(node, filename, env):
    exec(compile(ast.Module(body=[node], type_ignores=[]), filename, "exec"), env)

# Real wait detector, constant imaged window, simulated frames.
env = dict(sys=sys, _image_taken=lambda: True, AGED_WAITS=[])
run(function("link_fixture.py","_note_wait"), "link_fixture.py", env)
exec(compile("def hook(): _note_wait('open')", "link_fixture.py", "exec"), env)
exec(compile("def test_it(): write()", "test_demo.py", "exec"), env)
for filename in ("gateway.py","lcnc_link.py"):
    env["AGED_WAITS"].clear()
    exec(compile("def write(): hook()", filename, "exec"), env)
    env["test_it"]()
    print("wait",filename,len(env["AGED_WAITS"]))

# Actual static lock guard with synthetic input trees.
import unittest
from types import SimpleNamespace
env = dict(ast=ast,Path=lambda p: SimpleNamespace(read_text=lambda: src),
           gateway=SimpleNamespace(__file__="example.py"))
f = function("test_no_stop_waits.py","test_every_turn_begins_with_them")
run(f,"test_no_stop_waits.py",env)
for call in ("_get_cmd_lock()", "core._get_cmd_lock()"):
    src = f"""async def _errand_turn():
    async with _get_cmd_lock(): pass
async def extra():
    async with {call}: pass
"""
    try:
        env[f.name](unittest.TestCase())
    except AssertionError:
        print("extra",call,"caught")
    else:
        print("extra",call,"missed")

for path in ("gateway.py","lcnc_link.py"):
    d=decide("lcnc-gateway/"+path)
    print("selection",path,d.backend,d.unmatched,sorted(d.live))
```

Beobachtete Ausgabe

```text
wait gateway.py 1
wait lcnc_link.py 0
extra _get_cmd_lock() caught
extra core._get_cmd_lock() missed
selection gateway.py True False ['perf-matrix', 'twp-buttons']
selection lcnc_link.py True False []
```

## Weitere Stellen für die Besitzerliste

- `lcnc-gateway/test_write_right.py:324–339` sucht Namen über `func.id` und vergleicht Zeilennummern innerhalb einer Datei. Beim Verteilen die Reihenfolge weiter im selben Funktionsblock nachweisen. Eine Zeilennummer aus einem anderen Modul darf die Bedingung nicht erfüllen.
- `lcnc-gateway/test_command_dispatch.py:547–555` setzt und restauriert Werte über dynamische Namen. `lcnc-gateway/conftest.py:76–110,128–153` und `lcnc-gateway/link_fixture.py:186–223` gehören ebenfalls zur Umstellung. Auch der Rückbau eines Ersatzes muss zum selben Besitzer gehen.
- `lcnc-gateway/gateway.py:765–779,853 ff.,8100–8119,8230–8265` verbindet die Vorbereitung des Schreibfensters und den eigentlichen Schreibweg mit Aufrufen in beide Richtungen. Dazu gehören `_decl_facts` (20058), `_servo_period` (9927), `_coord_config` (8635), `_ts_mark_assumed` (13878), `_begin_run_basis` (7259), `_lease_write_refusal` (9877) und `_probe_turn_tick` (7038). Für jeden dieser Übergänge in R2 den künftigen Besitzer und die Aufrufrichtung ausweisen.
- Für den Verbindungswechsel gibt es schon Gegenproben in `lcnc-gateway/test_link_ownership.py:1315,1328,1623,1640,1670`. Sie decken verspätete Ergebnisse ab. Beim Umzug auch prüfen, dass der Ersatz im neuen Modul tatsächlich durchlaufen wurde.
