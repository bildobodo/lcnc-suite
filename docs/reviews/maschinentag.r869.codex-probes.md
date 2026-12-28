# R869 · Ein Aufruf vor dem letzten Attribut

Geprüft an `921d4e3043c19c557f43026acb7e353e536867a8` ab `5538cff3` mit Python 3.13.5. Beide Fassungen des Werkzeugs laufen mit derselben Modulansicht. Die Probe wird im Wurzelverzeichnis von `921d4e30` mit `python3 -B` ausgeführt. Sie zählt nur die Aufrufe beim Laden der beiden Module. Die Typangaben werden danach nicht abgefragt.

## MT-I387 · Vergleich unmittelbar gegen die Basis

```python
import subprocess,sys,types
sys.path[:0]=["scripts","lcnc-gateway"]
import gateway_move as gm
gs=gm.gd._source()
gs.LAYERS=("gw_core.py",)
old=types.ModuleType("old")
old.__file__=gm.__file__
exec(subprocess.check_output(["git","show","5538cff3:scripts/gateway_move.py"]),vars(old))
def load(fs):
    log = []
    provider = types.ModuleType("provider")
    provider.current = lambda: log.append(1) or types.SimpleNamespace(Item=int)
    provider.Item = int
    sys.modules["provider"] = provider
    core = types.ModuleType("gw_core")
    sys.modules["gw_core"] = core
    exec(fs.get("gw_core.py",""),vars(core))
    m = {}
    exec(fs["gateway.py"],m)
    return len(log)
for name in ("provider.current().Item", "provider.Item"):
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

| Fassung | Letzter Typ in `dict` | `move` | Aufrufe vorher → nachher | `proof` |
|---|---|---|---|---|
| `5538cff3` | `provider.current().Item` | abgelehnt, dann von Hand entquotet | 0 → 1 | `changed: ask` |
| `921d4e30` | `provider.current().Item` | verschoben | 0 → 1 | `[]` |
| Beide | `provider.Item` | verschoben | 0 → 0 | `[]` |

Die Wahrheitsprobe für `ast.Attribute` in `scripts/gateway_move.py:127–129` sieht jeweils `provider` als erstes Wort. Nur in der zweiten Schreibweise ist der Empfänger des Attributs ein `ast.Name`. In der ersten ist er ein `ast.Call`.

## Gegenversuch

In einem separaten Export nur den Zweig für `ast.Attribute` ersetzt.

```python
if isinstance(says, ast.Attribute):
    return isinstance(says.value, ast.Name) and says.value.id in means and ":" not in means[says.value.id]
```

Die Klasse `test_gateway_move.py::TestASmallMove` bestand dort mit 21 Tests und 90 Untertests. Für die obige Probe und die beiden echten Umzüge wurde die äquivalente Einschränkung im Speicher nach `gs.LAYERS=("gw_core.py",)` bzw. vor der Schleife über die Umzüge eingesetzt.

```python
import ast
at_head = gm._only_names
def direct(e, means):
    if isinstance(e, ast.Attribute) and not isinstance(e.value, ast.Name):
        return False
    return at_head(e, means)
gm._only_names = direct
```

Damit wird die Variante mit Aufruf abgelehnt und der Handeingriff als `changed: ask` gemeldet. Die direkte Referenz `provider.Item` funktioniert weiter. Die Variante ist bewusst eng. Sie verweigert auch längere Attributketten, wenn sie für den Umzug aus Anführungszeichen gelöst werden müssten.

## Kontrollen am Kopf

Die [R868-Probe](maschinentag.r868.codex-probes.md) mit den Ergänzungen aus R869 ergab bei allen neun Negativfällen eine Ablehnung und nach dem Handeingriff `changed: ask`. Alle fünf positiven Kontrollen zogen ohne Befund um. Das gilt auch mit der engeren Regel.

```python
import sys
sys.path[:0] = ['scripts', 'lcnc-gateway']
import gateway_move as gm
gs = gm.gd._source()
heads = gs.LAYERS
for old,new in (('9d207fb8','af3ec753'),('42496036','0d8a0e14')):
    b,a = gm.at_commit(old), gm.at_commit(new)
    gs.LAYERS = tuple(n for n in heads if n in a)
    p = gm.proof(b,a,{})
    print(new,len(p),{s.split(':')[0] for s in p})
    if new == "af3ec753":
        gs.LAYERS = heads
        q = gm.proof(b,a,{})
        print("today", len(q), [s for s in q if s not in p])
    else:
        m = {**a, "gateway.py": a["gateway.py"].replace('Dict[str, Literal[-1, 1]]', 'Dict[str, Literal["-1", 1]]')}
        assert m != a
        print("literal", [s for s in gm.proof(b,m,{}) if s not in p])
```

Mit der Liste der zum jeweiligen Umzug vorhandenen Module erscheinen 13 Hinweise bei R3 und acht bei R4a. Mit der heutigen Liste kommt bei R3 nur `view: gw_facts.py: in LAYERS, but no such file` hinzu. Die Änderung der Zahl `-1` zur Zeichenkette `"-1"` erzeugt `changed: _SPINDLE_DIRECTIONS`. Die engere Regel liefert dieselben Ergebnisse.

In einem unveränderten temporären Export des Kopfs unter `lcnc-gateway/` bestanden 55 Tests und 147 Untertests in 44,96 s.

```sh
timeout 220s python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py
```

`git diff --check 5538cff3..921d4e30` war sauber. Kein eigener Backend-Vollauf und kein Merge-Gate.
