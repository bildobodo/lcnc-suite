# R867 · Gegenproben zum Umzugswerkzeug

Kopf `2907faedfe5afa540587273b6cb5875dacda1d4b` ab `9b2e76cf`. Python 3.13.5. Die folgenden Blöcke laufen einzeln aus dem Wurzelverzeichnis dieses Kopfs mit `python3 -B`. Die Beispiele ändern nur Zeichenketten im jeweiligen Prozess.

## R866 wiederholt

Die [R866-Proben](maschinentag.r866.codex-probes.md) zu `Literal`, `Annotated`, beiden Schreibweisen von `Optional`, den beiden Umzügen und `_handler_end` erneut ausgeführt. Für die letzte Probe den Quelltext aus `2907faed` gelesen.

| Probe | Ergebnis |
|---|---|
| `Literal["Link"]` und `Annotated[int, "Link"]` | Der Text bleibt jeweils Text. |
| `Optional["Link"]` und `"Optional[Link]"` | Beide ergeben `Optional[gw_core.Link]`. |
| R3 und R4a | 13 Hinweise zu Importreihenfolge und Namen in Zeichenketten bzw. acht zur Importreihenfolge. Keine geänderte Definition. |
| R4a mit `"-1"` oder `-2` anstelle von `-1` | Jeweils zusätzlich `changed: _SPINDLE_DIRECTIONS`. |
| `_handler_end` in ein neues Modul | `import asyncio` und `from typing import Any` vorhanden. `get_type_hints` liefert den Task und `str`. |
| Nur `ask` mit `"list[Link]"`, `"Optional[Link]"` oder `Optional["Link"]` | Jeweils wegen des zurückbleibenden `Link` abgelehnt. |

Auch `Literal as L`, `Annotated as A`, `t.Literal`, verschachteltes `t.Optional[L["Link"]]` und `t.Callable[["Link"], L["Link"]]` unterscheiden Nutzwerte und Typverweise korrekt.

## MT-I386 Rest · Vorhandene Zieldatei

Das zusätzliche Modul ist künstlich, die verschobene Funktion stammt unverändert aus dem Kandidaten. Die drei vorhandenen Zielmodule importieren `asyncio` auf Modulebene.

```python
import sys, typing
sys.path[:0] = ["scripts", "lcnc-gateway"]
import gateway_move as gm
gs = gm.gd._source()
gs.LAYERS = (*gs.LAYERS, "gw_core.py")
b = gm.at_commit("2907faed")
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
print(gm._unknown_types(a["gw_core.py"].replace("    import asyncio\n", "")))
```

Der erzeugte Teil enthält oben nur `from typing import Any`. Der einzige Import von `asyncio` steht innerhalb von `helper`. `proof` liefert `[]`, danach scheitert `get_type_hints` mit `name 'asyncio' is not defined`. Wird nur der lokale Import entfernt, meldet `_unknown_types` nun `{('_handler_end', 'asyncio')}`, obwohl sich an den global verfügbaren Namen nichts ändert.

Bei der kleinen Kontrolle mit gleicher Signatur gelingt der Umzug in beiden Vergleichsfällen. Ein vorhandener Modulimport genügt, bei gänzlich fehlendem Import fügt `move` ihn ein. Auch ein nachträglich ergänzter Modulimport neben dem lokalen behebt den Fehler. `gs._binds(tree)[0]` enthält für diesen lokalen Fall nur `helper`, `ends` und `Any`. Erst das zusätzliche `ast.walk` nimmt `asyncio` fälschlich auf.

## MT-I387 · Auswertung während des Imports

Die Probe führt die Module aus und liest nur die Liste `calls`. Es gibt keinen Aufruf von `get_type_hints`. Zum Vergleich wird ausserdem das Werkzeug der Basis mit denselben Eingaben geladen.

```python
import sys,types,subprocess
sys.path[:0]=['scripts','lcnc-gateway']
import gateway_move as gm
gs=gm.gd._source()
gs.LAYERS=("gw_core.py",)
prev=types.ModuleType("prev")
prev.__file__=gm.__file__
exec(subprocess.check_output(["git","show","9b2e76cf:scripts/gateway_move.py"]),vars(prev))
def load(fs):
    core=types.ModuleType("gw_core")
    sys.modules["gw_core"]=core
    exec(fs.get("gw_core.py",""),vars(core))
    mod={}
    exec(fs["gateway.py"],mod)
    return mod["calls"]
for expr in ('"Annotated[Link, mark()]"','"Annotated[\'Link\', mark()]"','Annotated["Link", mark()]'):
    b={"gateway.py":f'''from typing import Annotated
calls = []
def mark():
    calls.append(1)
    return "x"
class Link:
    pass
def ask(x: {expr}):
    pass
'''}
    for m in (prev,gm):
        a=m.move(b,["Link"],"gw_core.py")
        print(m.__name__,expr,a["gateway.py"].split('def ask')[1].splitlines()[0],load(b),load(a),m.proof(b,a,{}))
```

| Eingabe | Vor dem Umzug | Nach `move` der Basis | Nach `move` des Kopfs | `proof` am Kopf |
|---|---|---|---|---|
| `"Annotated[Link, mark()]"` | `[]` | `[1]` | `[1]` | `[]` |
| `"Annotated['Link', mark()]"` | `[]` | `[]` | `[1]` | `[]` |
| `Annotated["Link", mark()]` | `[1]` | `[1]` | `[1]` | `[]` |

In Zeile zwei liess das alte Werkzeug die Zeichenkette samt unaufgelöstem Verweis stehen. Der neue Kopf erzeugt in allen drei Fällen `def ask(x: Annotated[gw_core.Link, mark()]):`. Nur in Zeile drei lief der Aufruf schon vorher beim Import. Die beiden echten Umzüge enthalten keinen solchen Aufruf.

## Testauswahl

In der temporären Kopie von `2907faed` unter `lcnc-gateway/` mit der Gateway-Virtualenv bestanden 53 Tests und 130 Untertests in 43,52 s.

```sh
timeout 220s python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py
```

`git diff --check 9b2e76cf..2907faed` war sauber. Kein eigener Gate- oder Produktlauf.
