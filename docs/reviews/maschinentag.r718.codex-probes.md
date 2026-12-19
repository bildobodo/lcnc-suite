# R718 · Ankunftszeit und Lesezeit des HAL-Pins

19. Dezember 2026 · Codebasis `e354518f` · Modell von C.2(a) aus
`plan-3b2-v7.md`, Zeile 72

## Was die Probe prüft

Der Code übernimmt die Funktionen für Pin-Konfiguration, Schnappschuss
und Frische aus den Quelldateien des Worktrees. So läuft die Probe ohne
Start des Gateways oder des HAL-Lesers. Sie nutzt die echte
`HalBridge._reader_dispatch` und `reader_current`. HAL-Werte, Uhr und
Verbindung sind Attrappen. Die JSON-Zeile wird im Prozess zurückgehalten.
Der Ausdruck `v7a` bildet die vorgeschlagene Regel für eine bestehende
Buchung bei gleichem Link und Auftrag nach. Es gibt noch keinen Bau
dieser Regel. Zeitpunkt des beobachteten Abschaltechos ist 10,000 s.

1. Der Reader liest AUS bei 9,980 s. Vor dem Empfang wechselt der
   simulierte Pin auf EIN. Das Gateway verarbeitet die alte Zeile erst
   bei 10,010 s. Sie gilt dort als frisch und erfüllt (a). Die nächste
   Zeile zeigt EIN. Ein Wechsel der Reader-Generation macht den alten
   Schnappschuss wie erwartet ungültig.
2. Unabhängige Kontrolle mit einer neuen Basis nach dem Echo. Der
   Leser liefert frische AUS-Werte. Die Servouhr bleibt stehen oder
   läuft um einen bzw. zwei Takte weiter. `progress` ist das Ergebnis
   der bestehenden Zeitprüfung `soft_limit.witnessed_after` für ein
   Paar bei 1 ms Servoperiode. Sie prüft den Taktfortschritt, keine
   Spindelbedingung. Die simulierten Takte sind gezielt gewählt.

`read` ist der monotone Beginn der Lesung im Reader. Die künstliche
Uhr steht während jedes `_build_snapshot` still. Im echten Reader
wird der Extra-Pin **nach** der Klammer für die Gelenke gelesen
(`hal_reader.py:265–285`). Eine Änderung der Probe zu einer eigenen
Spindelklammer wäre beim Bau zu testen.

## Wiederholung

Im Verzeichnis `lcnc-gateway/` des geprüften Kopfs mit
`python3 -B -` ausführen. Kein Socket, keine Maschinenverbindung.

```python
from __future__ import annotations
import ast
import contextlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import hal_bridge as bridge
import soft_limit as sl

def load_functions(path, names, ns):
    tree = ast.parse(Path(path).read_text(), path)
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in tree.body} == set(names)
    exec(compile(tree, path, 'exec'), ns)

t = SimpleNamespace(now=9.9)
clock = SimpleNamespace(monotonic=lambda: t.now, time=lambda: 1000 + t.now)
pins = {"spindle.0.on": False, "webui-servo-clock.out": 1.0,
        "joint.0.pos-cmd": 0.0, "joint.0.vel-cmd": 0.0, "joint.0.in-position": True}
reader = dict(time=clock, hal=SimpleNamespace(get_value=pins.__getitem__),
              _trace=SimpleNamespace(emit=lambda *a,**kw: None),
              _snap_seq=0, _servo_joints=1, WITNESS_CLOCK="webui-servo-clock.out",
              _extra_pins={}, SNAPSHOT_PINS=[], _pin_fail_logged=set(),
              _note_pin_ok=lambda p: None, _note_pin_fail=lambda *a: None)
load_functions("hal_reader.py", {"_build_snapshot","_handle_request"}, reader)
with contextlib.redirect_stdout(io.StringIO()):
    assert reader["_handle_request"]({"req":"set_extra_pins","id":1,
        "pins":{"spindle_on":"spindle.0.on"}})["ok"]
b = bridge.HalBridge(set_phase=lambda s:None, on_reader_connect=lambda:None, hello=dict)
b._reader_writer = object()
gw = dict(_hal_bridge=b, time=clock)
load_functions("gateway.py", {"_reader_current_now","_reader_fresh_snapshot"}, gw)

echo = 10.0
def sample(at, servo, on):
    t.now = at
    pins.update({"spindle.0.on":on, "webui-servo-clock.out":servo})
    return json.dumps(reader["_build_snapshot"]())

def deliver(wire, at):
    t.now = at
    b._reader_dispatch(json.loads(wire))
    data, arrival = b.reader_current()
    assert gw["_reader_fresh_snapshot"]() is data
    assert not b.reader_is_stale()
    sr = data["servo_read"]
    ok = arrival > echo and data.get("spindle_on") == 0.0
    print("read",sr["r0"],"arrival",arrival,"on",data["spindle_on"],"v7a",ok)
    return sl.ServoRead(sr["r0"],sr["clock_a"],sr["clock_b"],sr["r1"],*sr["joints"][0])

with patch.object(bridge, "time", clock):
    old = sample(9.98,1.0,False)
    pins["spindle.0.on"] = True
    delayed = deliver(old,10.01)
    assert pins["spindle.0.on"] is True and delayed.r0 < echo
    newer = deliver(sample(10.02,1.04,True),10.03)
    assert sl.witnessed_after(echo,[delayed,newer],0.001) is None
    b._reader_gen += 1
    assert gw["_reader_fresh_snapshot"]() is None
    print("generation changed: no current snapshot")

    base = deliver(sample(10.04,1.06,False),10.05)
    for idx,servo in enumerate((1.06,1.061,1.062)):
        proof = deliver(sample(10.08+idx*0.125,servo,False),10.09+idx*0.125)
        print("servo",servo,"progress",sl.witnessed_after(echo,[base,proof],0.001) is not None)
```

```text
read 9.98 arrival 10.01 on 0.0 v7a True
read 10.02 arrival 10.03 on 1.0 v7a False
generation changed: no current snapshot
read 10.04 arrival 10.05 on 0.0 v7a True
read 10.08 arrival 10.09 on 0.0 v7a True
servo 1.06 progress False
read 10.205 arrival 10.215 on 0.0 v7a True
servo 1.061 progress False
read 10.33 arrival 10.34 on 0.0 v7a True
servo 1.062 progress True
```

## Nachprüfung von A

`git diff --check 5ea93cde..e354518f` ist sauber. Nach Entfernen
des Modul-Docstrings sind die Python-Syntaxbäume von `http_paths.py`
identisch. Vom Wurzelverzeichnis des Produktstands mit dem Python
aus `/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/` ausgeführt.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short scripts/test_select/test_{http_paths,replay,selector,firefox}.py
```

277 bestanden direkt. Für `test_selector.py::test_a_listening_port_is_seen`
verweigerte die Sandbox `socket.socket()`. Derselbe Test bestand im
einzelnen Lauf mit zugelassenem lokalem Socket.
