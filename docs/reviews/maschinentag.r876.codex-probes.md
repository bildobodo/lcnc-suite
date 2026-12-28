# R876 · Umzug und bedingte Importe · 28. Dezember 2026

Gemeinsame Basis `f5dfe6df`, Kopf `4f32b57d14f110040f0865ce65596fe0e579b87f`. Seit R875 sind nur `scripts/gateway_move.py` und `lcnc-gateway/test_gateway_move.py` verändert. Gegenproben mit Python 3.13 im separaten Export, Vergleiche der Quellstände direkt aus Git.

## MT-I393 geschlossen

Die [fünf Fälle aus R875](maschinentag.r875.codex-probes.md) unverändert wiederholt. Bei vorhandener Definition, direktem Import, Alias und Ausweichimport verweigert `move` den Umzug von `pi`. Der Nachweis bei Handeingriffen nennt für die Definition `view before`, für alle drei Importe sowohl `reads another` als auch `gw_core.py had another: pi`. Ein Import innerhalb von `existing()` bleibt zulässig und liefert weiter π.

## MT-I394 · Die Menge der möglichen Importe verrät nicht, welcher gilt

Im neuen Fall zieht nur die Funktion `calc` um. Sie greift auf den Namen `x` zu. In beiden Dateien steht derselbe Satz möglicher Bindungen, die Reihenfolge in `try` und `except` ist vertauscht. Beide Erstimporte gelingen. Vorher liest die Funktion π, danach e. Der Rückgabewert wurde durch Ausführen der beiden Quelltexte in getrennten Modulnamensräumen geprüft.

`scripts/gateway_move.py:109–166` speichert für `x` beidseits die Menge `{math:pi, math:e}`. Bei einem nur bedingten Import fehlt auch die Möglichkeit, dass der Name gar nicht gebunden wird. In `move` erfasst `_meanings` nur direkte Importe. Bei fehlendem Eintrag vergleicht `means.get(n, what) != what` den Import des Ziels mit sich selbst. Der Vergleich in `proof` ab Zeile 614 akzeptiert die gleichen Mengen.

### Ausführbare Probe

Beide Blöcke der Reihe nach in einem eigenen Python-Prozess im Wurzelverzeichnis ausführen. Der erste Block ist eine zusätzliche, konservative Kontrolle auf Dateigrenzen. Er verändert das Werkzeug nicht.

```python
import ast
def movement(b, a):
    old, new = gs.Joined(b), gs.Joined(a)
    was, now = old.owners(), new.owners()
    hits = set()
    def conditional(p):
        return {k for k, _ in gm._under_a_condition(p.tree)}
    for file, p in old.parts.items():
        if file not in new.parts:
            continue
        changed = set(gm._meanings(new.parts[file].tree)) - set(gm._meanings(p.tree))
        hits |= {(file, "import", k) for k in changed & conditional(p)}
        for stmt in p.tree.body:
            for who in gs.bound(stmt):
                for dest in set(now.get(who, [])) - set(was.get(who, [])):
                    tree = ast.Module(body=[stmt], type_ignores=[])
                    reads = {n.id for n in gs.of_the_module(tree) if isinstance(n.ctx, ast.Load)}
                    reads |= gm._type_names(stmt, gm._meanings(p.tree))
                    at_risk = conditional(p) | conditional(new.parts[dest])
                    hits |= {(file, who, k) for k in reads & at_risk}
    return sorted(hits)
```

```python
import sys, types
sys.path[:0] = ["scripts","lcnc-gateway"]
import gateway_move as gm
gs = gm.gd._source()
gs.LAYERS = ("gw_core.py",)

def observe(files):
    m = sys.modules["gw_core"] = types.ModuleType("gw_core")
    exec(files["gw_core.py"], vars(m))
    env = {}
    exec(files["gateway.py"], env)
    return env["read"]()

def probe(left, right, expr):
    b = {"gateway.py": "import gw_core\n" + left + "def calc(): return " + expr + "\ndef read(): return calc()\n",
         "gw_core.py": right}
    print("before", gs.Joined(b).faults(), observe(b))
    try:
        a=gm.move(b, ["calc"], "gw_core.py")
    except gm.Refused as e:
        print("refused",e)
        return
    print("after", gs.Joined(a).faults(), gm.proof(b, a, {}), movement(b, a))
    try: print("result",observe(a))
    except Exception as e: print(type(e).__name__,e)

def pick(first,other):
    return f"try:\n    from math import {first} as x\nexcept ImportError:\n    from math import {other} as x\n"

probe(pick("pi","e"),pick("e","pi"),"x")
probe("if False:\n    from math import pow\n","if True:\n    from math import pow\n","pow(2, 3, 5)")
probe(pick("pi","e"),"","x")
probe(pick("pi","e"),pick("pi","e"),"x")
probe("from math import pi as x\n","from math import pi as x\n","x")
probe("from math import pi as x\n","","x")
probe("","","pow(2,3,5)")
probe("",pick("pi","e"),"pow(2,3,5)")
```

Die Zeile `after` zeigt die Fehler der Zielsicht, den Nachweis des Kandidaten und die zusätzliche Kontrolle. Alle Ausgangssichten sind leer.

| Fall | Laufzeit vor → nach | `proof` | Zusatzkontrolle |
| --- | --- | --- | --- |
| Vertauschte Importe unter `try` | π → e | leer | `calc` liest `x` |
| Nur im Ziel wirksamer Import von `math.pow` | 3 → `TypeError` | leer | `calc` liest `pow` |
| Ausweichimport bleibt in der Quelle, Ziel leer | π → `NameError` | `reads another` | `calc` liest `x` |
| Identischer Ausweichimport in beiden Dateien | π → π | leer | vorsorglicher Treffer |
| Direkter identischer Import, auch bei leerem Ziel | π → π | leer | leer |
| Eingebautes `pow`, auch mit unbeteiligtem Ausweichimport | 3 → 3 | leer | leer |

**Eingrenzung.** Ein konservatives Werkzeug kann beim Wechsel der Datei einen benutzten, dort bedingt importierten Namen als ungeklärt zurückweisen und den Handeingriff melden. Das schliesst auch die Quelle ein, wenn der Import dort zurückbleibt. Ein einzelner Zweig mit nur einem möglichen Import reicht bereits für den zweiten Fehler. Die zusätzliche Kontrolle meldet auch identische bedingte Importe, da selbst gleiche Bedingungen in zwei Dateien unterschiedliche Werte lesen können.

Ergänzend habe ich `from math import pow` aus der Quelle mit einer Funktion in ein Ziel gebracht, das diesen Import schon unter `if False` hat. Eine dort vorhandene Funktion mit `pow(2, 3, 5)` wechselte von 3 zu `TypeError`. Hier meldete bereits die Ausgangssicht `pow is not here`, nach dem Umzug blieben Sicht und Nachweis leer. Die Zusatzkontrolle erkennt auch den neuen direkten Import im Ziel. Der entsprechende Umzug ohne bedingten Import im Ziel wird bereits vom Kandidaten verweigert.

## Vergleich der realen Umzüge

Für die 21 Änderungen an `lcnc-gateway/gateway.py` oder `lcnc-gateway/gw_*.py` aus `git rev-list --reverse f5dfe6df..4f32b57d` die Quellstände mit `gm.at_commit` geladen. Jeweils gegen den vorherigen Stand verglichen. Kein geänderter Wert der gemeinsamen Schlüssel von `_reads`, kein überschriebener Name aus `_Has`. Die Zusatzkontrolle `movement` mit der echten Layerliste blieb in jedem Schritt und über den Gesamtbereich leer. Der letzte Stand der Produktdateien an `026a17aa` stimmt mit dem Kopf überein.

`python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py` in `lcnc-gateway` ergab 77 bestandene Tests und 239 bestandene Untertests. `git diff --check f5dfe6df 4f32b57d` sauber. Kein eigener Voll-, Maschinen- oder Merge-Gate-Lauf.
