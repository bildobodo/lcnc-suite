# R870 · Nachprüfung von MT-I387 und der Importregeln

Kopf `f5dfe6dfbac0c3c975c4d02a33e87dfb049fdece` ab `921d4e30`. Die Python-Blöcke laufen einzeln im Wurzelverzeichnis des Kandidaten mit `python3 -B`. Alle Beispielmodule bleiben im Speicher.

## Vergleich gegen R869

```python
import subprocess,sys,types
sys.path[:0]=["scripts","lcnc-gateway"]
import gateway_move as gm
gs=gm.gd._source()
gs.LAYERS=("gw_core.py",)
old=types.ModuleType("old")
old.__file__=gm.__file__
exec(subprocess.check_output(["git","show","921d4e30:scripts/gateway_move.py"]),vars(old))
def load(fs):
    log = []
    provider = types.ModuleType("provider")
    provider.current = lambda: log.append(1) or types.SimpleNamespace(Item=int)
    provider.Item = int
    provider.config = type('S',(),{'limit':property(lambda self: log.append(1) or int)})()
    sys.modules["provider"] = provider
    core = types.ModuleType("gw_core")
    sys.modules["gw_core"] = core
    exec(fs.get("gw_core.py",""),vars(core))
    m = {}
    exec(fs["gateway.py"],m)
    return len(log)
for name in ("provider.current().Item", "provider.config.limit", "provider.Item"):
    expr = "dict[Link, "+name+"]"
    b = {"gateway.py": 'import provider\nclass Link:\n    pass\ndef ask(x: "'+expr+'"):\n    pass\n'}
    for mover in (old,gm):
        try:
            a = mover.move(b,["Link"],"gw_core.py")
            how = "move"
        except mover.Refused:
            how = "refused, then by hand"
            a = {"gateway.py":"import provider\nimport gw_core\ndef ask(x: "+expr.replace("Link","gw_core.Link")+"):\n    pass\n",
                 "gw_core.py":"class Link:\n    pass\n"}
        print(mover.__name__,name,how,load(b),load(a),mover.proof(b,a,{}))
```

| Referenz | `921d4e30` | `f5dfe6df` |
|---|---|---|
| `provider.current().Item` | verschoben, 0 → 1 Aufrufe, `[]` | verweigert, Handeingriff 0 → 1, `changed: ask` |
| `provider.config.limit` | verschoben, 0 → 1 Aufrufe, `[]` | verweigert, Handeingriff 0 → 1, `changed: ask` |
| `provider.Item` | verschoben, 0 → 0, `[]` | verschoben, 0 → 0, `[]` |

Die neun Negativfälle und fünf positiven Kontrollen aus [R869](maschinentag.r869.codex-probes.md) behalten ihr erwartetes Ergebnis.

## Standardbibliothek und Aliase

```python
import sys
sys.path[:0] = ["scripts","lcnc-gateway"]
import gateway_move as gm
gs = gm.gd._source()
gs.LAYERS = ("gw_core.py",)
head = "import os as system\nfrom os import environ as env, PathLike as Path\nfrom typing import Callable as Call\n"
for t in ("system.environ['X']", "env['X']", "system.PathLike[Link]", "Path[Link]", "Call[..., Link]"):
    expr = "dict[Link, " + t + "]"
    b = {"gateway.py":head+'class Link:\n    pass\ndef ask(x: "'+expr+'"):\n    pass\n'}
    try:
        a = gm.move(b,["Link"],"gw_core.py")
        how = "move"
    except gm.Refused:
        how = "refused, forced"
        a = {"gateway.py":head+"import gw_core\ndef ask(x: "+expr.replace("Link","gw_core.Link")+"):\n    pass\n",
             "gw_core.py":"class Link:\n    pass\n"}
    print(t, how, gm.proof(b,a,{}))
```

Beide Schreibweisen des Zugriffs auf die Umgebung wurden verweigert, der Handeingriff fiel jeweils als `changed: ask` auf. Beide Schreibweisen von `PathLike` und der Alias für `Callable` zogen mit leerem Befund um.

## Geltungsbereich bedingter Importe

```python
import sys
sys.path[:0] = ["scripts","lcnc-gateway"]
import gateway_move as gm
gs = gm.gd._source()
gs.LAYERS = ("gw_core.py",)
head = "import gw_core\nfrom os.path import join as combine\n"
fn = "def ask():\n    return combine('a','b')\n"
for block in ("if True:\n    pass\nelse:\n", "try:\n    pass\nfinally:\n", "for i in range(1):\n", "with open(__file__) as inp:\n", "def helper():\n","class Preferences:\n"):
    for brought in ("from posixpath import basename as combine","from os.path import join as combine"):
        core = block+"    "+brought+"\n"
        b = {"gateway.py":head+fn, "gw_core.py":core}
        try:
            a = gm.move(b,["ask"],"gw_core.py")
            how = "move"
        except gm.Refused as exc:
            how = str(exc)
            a = {"gateway.py":head,"gw_core.py":"from os.path import join as combine\n"+core+fn}
        print(block.splitlines()[0], brought.split()[1], how, gm.proof(b,a,{}))
```

Diese Probe arbeitet nur auf Quelltext. Bei einer anderen Bindung unter `else`, `finally`, `for` oder `with` im Ziel meldet `move` jeweils `gw_core.py has another: combine`. Der erzwungene Wechsel liefert `imported twice: gw_core.py: combine`. Derselbe Import ist in allen vier Fällen erlaubt. Eine lokale Bindung in einer Funktion oder Klasse bleibt bei beiden Importvarianten ohne Befund. Unter den vier echten Dateien enthält nur `gateway.py` einen bedingten Modulimport (`cv2`). Bei keiner Datei melden `_twice` oder `_unknown_types` einen Namen.

## Echte Umzüge und Testauswahl

Die [Vergleichsprobe aus R869](maschinentag.r869.codex-probes.md) ergab erneut 13 Hinweise bei R3 mit den damals vorhandenen Teilen. Mit der heutigen Liste kommt allein `view: gw_facts.py: in LAYERS, but no such file` hinzu. R4a hat acht Hinweise. Die Gegenprobe mit `"-1"` statt `-1` ergibt zusätzlich `changed: _SPINDLE_DIRECTIONS`.

In einem temporären Export des unveränderten Kopfs unter `lcnc-gateway/` mit der Gateway-Virtualenv bestanden 56 Tests und 157 Untertests in 46,61 s.

```sh
timeout 220s python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py
```

`git diff --check 921d4e30..f5dfe6df` war sauber. Seit `9b2e76cf` liegen alle Deltas in `scripts/gateway_move.py` und `lcnc-gateway/test_gateway_move.py`. Keine eigene Backend-Vollsuite und kein Gate-Lauf.
