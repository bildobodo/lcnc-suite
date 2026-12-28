# R868 · Gegenproben zu MT-I386 und MT-I387

Geprüft an `5538cff379c0363203d00ca6202ad1d126cdba8c` ab `2907faed` mit Python 3.13.5. Die Beispiele laufen aus dem Wurzelverzeichnis des Kandidaten. Dateien und Produktcode bleiben dabei unverändert.

## MT-I386 · Lokaler Import

Die [R867-Probe mit der echten Funktion](maschinentag.r867.codex-probes.md) jetzt mit `5538cff3` und mit einem Gegenversuch ohne den neu angelegten Modulimport.

```python
import sys, typing
sys.path[:0] = ["scripts", "lcnc-gateway"]
import gateway_move as gm
gs = gm.gd._source()
gs.LAYERS = (*gs.LAYERS, "gw_core.py")
b = gm.at_commit("5538cff3")
b["gateway.py"] = "import gw_core\n" + b["gateway.py"]
b["gw_core.py"] = "def helper():\n    import asyncio\n    return asyncio.get_running_loop()\n"
a = gm.move(b, ["_handler_end"], "gw_core.py")
print(a["gw_core.py"])
print(gm.proof(b, a, {}))
env = {}
exec(a["gw_core.py"], env)
try:
    print(typing.get_type_hints(env["_handler_end"]))
except NameError as e:
    print(e)
bare = {**a,"gw_core.py":a["gw_core.py"].replace("import asyncio\n", "", 1)}
print(gm.proof(b,bare,{}))
```

Der neue Modulimport von `asyncio` steht neben `from typing import Any`. `proof` meldet `[]` und die Signatur löst sich zu `_asyncio.Task[typing.Any]` und `str` auf. Entfernt man nur den Modulimport, bleibt der lokale Import erhalten und `proof` meldet `type unknown: gw_core.py: _handler_end says asyncio`.

Auch mit `import asyncio as loop`, `from typing import Any as A` und `"loop.Task[A]"` funktionieren beide Kontrollen. Ein lokaler Import wird auf Modulebene ergänzt, ein gleichlautender Import auf Modulebene bleibt einmalig. Die drei Konflikte `import datetime as loop`, `A = 3` und `from typing import Union as A` führen jeweils zu `Refused` mit dem betreffenden Namen.

## MT-I387 · Auswertung eines Ausdrucks in den Metadaten

Der Test liest nach dem Laden nur die Liste `calls`. Bei einer Ablehnung stellt er den unzulässigen Umzug von Hand her, um `proof` unabhängig zu prüfen.

```python
import sys,types
sys.path[:0]=["scripts","lcnc-gateway"]
import gateway_move as gm
gs=gm.gd._source()
gs.LAYERS=("gw_core.py",)
def load(fs):
    core=types.ModuleType("gw_core")
    sys.modules["gw_core"]=core
    exec(fs.get("gw_core.py",""),vars(core))
    mod={}
    try:
        exec(fs["gateway.py"],mod)
        return mod["calls"]
    except Exception as exc:
        return f'{type(exc).__name__}: {exc}'
head = '''from typing import Annotated
calls = []
def mark():
    calls.append(1)
    return 1
class Mine:
    def __class_getitem__(cls, arg):
        calls.append(1)
        return arg
class Settings:
    @property
    def limit(self):
        return mark()
    def __add__(self, k):
        return mark() + k
config = Settings()
'''
for expr in ('"Annotated[Link, mark()]"','"Annotated[\'Link\', mark()]"','"Mine[Link]"','Annotated["Link", mark()]','"Annotated[Link, config + 1]"','"Annotated[Link, config.limit]"','"Annotated[Link, 1 / 0]"','"Link | None"'):
    b={"gateway.py":head+f"class Link:\n    pass\ndef ask(x: {expr}):\n    pass\n"}
    try:
        a=gm.move(b,["Link"],"gw_core.py")
        acted = 'moved'
    except gm.Refused:
        a={"gateway.py":head+"import gw_core\ndef ask(x: "+expr[1:-1].replace("'","").replace("Link","gw_core.Link")+"):\n    pass\n","gw_core.py":"class Link:\n    pass\n"}
        acted = 'refused, forced manually'
    print(expr,acted,load(b),load(a),gm.proof(b,a,{}))
```

| Angabe | `move` | Vorher → nachher beim Laden | `proof` |
|---|---|---|---|
| `"Annotated[Link, mark()]"`, `"Annotated['Link', mark()]"`, `"Mine[Link]"` | verweigert | jeweils `[]` → `[1]` bei Handeingriff | `changed: ask` |
| `Annotated["Link", mark()]` | verschoben | `[1]` → `[1]` | `[]` |
| `"Annotated[Link, config + 1]"` | verschoben | `[]` → `[1]` durch `__add__` | `[]` |
| `"Annotated[Link, config.limit]"` | verschoben | `[]` → `[1]` durch die Property | `[]` |
| `"Annotated[Link, 1 / 0]"` | verschoben | `[]` → `ZeroDivisionError` | `[]` |
| `"Link \| None"` | verschoben | `[]` → `[]` | `[]` |

### Kontrollversuch mit engerer Regel

Nur im Python-Prozess vor `def load` eingesetzt. Diese Variante grenzt die gezeigten Fälle ein. Sie trifft keine allgemeine Aussage über beliebige Python-Ausdrücke.

```python
import ast
original = gm._only_names
def limited(x, means):
    if isinstance(x, ast.BinOp) and not isinstance(x.op, ast.BitOr):
        return False
    if isinstance(x, ast.Subscript) and gm._generic(x.value, means) == "first":
        args = x.slice.elts if isinstance(x.slice, ast.Tuple) else [x.slice]
        if any(not isinstance(a, ast.Constant) for a in args[1:]):
            return False
    return original(x, means)
gm._only_names = limited
```

Alle drei vorher übersehenen Fälle werden verweigert und nach dem Handeingriff jeweils als `changed: ask` gemeldet. `Annotated["Link", mark()]`, `"Link | None"` und zusätzlich `"Annotated[Link, 1]"` ziehen weiter um. Für die echten Umzüge bleiben sowohl am Kopf als auch mit der engeren Regel 13 Hinweise für R3 und acht für R4a. Am Kopf erkennt der Nachweis ausserdem die R866-Änderung von `-1` zu `"-1"` als `changed: _SPINDLE_DIRECTIONS`.

## Testauswahl

In einem temporären Export unter `lcnc-gateway/` mit der Gateway-Virtualenv bestanden 55 Tests und 136 Untertests in 46,81 s. `git diff --check 2907faed..5538cff3` war sauber. Kein eigener Gate-Lauf.

```sh
timeout 220s python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py
```
