# R875 · Namensauflösung beim Umzug · 28. Dezember 2026

Gemeinsame Basis `f5dfe6df`, Kopf `cec6a10fe5640c824b93e1b6ae9f02017248c43e`. Die beiden Commits nach `589a921d` ändern `gateway_source.py`, `scripts/gateway_move.py` und `test_gateway_move.py`. Getestet in einem separaten Export mit Python 3.13.

## MT-I393 · Import im Ziel

Im Wurzelverzeichnis des Exports in einem eigenen Prozess ausführen. Die Probe legt die Module im Speicher an. Sie vergleicht den Wert von `read()` und den im Ziel schon vorher verwendeten oder von aussen gelesenen Wert. Anschliessend kommen die Meldungen der beiden Sichten und von `proof` für den Handeingriff. Der letzte Vergleich prüft, ob `move` genau diesen Stand schreibt.

```python
import ast, sys, types
sys.path[:0] = ["scripts", "lcnc-gateway"]
import gateway_move as gm
gs = gm.gd._source()
gs.LAYERS = ("gw_core.py",)

def observe(files, exported):
    mod = types.ModuleType("gw_core")
    sys.modules["gw_core"] = mod
    exec(files["gw_core.py"], vars(mod))
    env = {}
    exec(files["gateway.py"], env)
    return env["read"](), mod.pi if exported else mod.existing()

fallback = "try:\n    from math import pi\nexcept ImportError:\n    from cmath import pi\n"
for target, exported in [
    ("pi = 7\ndef existing(): return pi\n", False),
    ("from math import pi\ndef existing(): return pi\n", False),
    ("from math import e as pi\ndef existing(): return pi\n", False),
    (fallback, True),
    ("def existing():\n    from math import pi\n    return pi\n", False),
]:
    b = {"gateway.py": "import gw_core\npi = 2\ndef read(): return pi\n", "gw_core.py": target}
    a = {"gateway.py": "import gw_core\ndef read(): return gw_core.pi\n",
         "gw_core.py": target + "\n\npi = 2\n"}
    tests = {"test_core.py": "import gw_core\nassert gw_core.pi > 3\n"} if exported else {}
    print(target.splitlines()[0], observe(b, exported), observe(a, exported))
    print(gs.Joined(b).faults(), gs.Joined(a).faults(), gm.proof(b, a, tests))
    try:
        print("same as manual", gm.move(b, ["pi"], "gw_core.py") == a)
    except gm.Refused as exc:
        print("refused", exc)
```

| Bisherige Belegung von `pi` in `gw_core.py` | Vorher → nach dem Handeingriff | `move` | `proof` |
| --- | --- | --- | --- |
| Definition `pi = 7` | (2, 7) → (2, 2) | verweigert | `view before: pi: defined by gateway.py and gw_core.py` |
| `from math import pi` | (2, 3.14159…) → (2, 2) | wie Handeingriff | `[]` |
| `from math import e as pi` | (2, 2.71828…) → (2, 2) | wie Handeingriff | `[]` |
| Import unter `try` mit Ausweichimport | (2, 3.14159…) → (2, 2) | wie Handeingriff | `[]` |
| Import nur in `existing()` | (2, 3.14159…) → (2, 3.14159…) | wie Handeingriff | `[]` |

Die direkten Importe ergeben vorab `pi: gw_core.py imports it, gateway.py defines it`. Die Meldung entfällt nach dem Überschreiben und fehlt in `_NOT_TOLD_APART`. Beim Import unter `try` sind sogar beide Sichten fehlerfrei. In diesem Fall liest die Gegenprobe das Modulattribut von aussen. Der als Text mitgegebene Test `assert gw_core.pi > 3` wäre danach rot. `proof` führt die Tests selbst nicht aus.

### Eingrenzung

`scripts/gateway_move.py:233–239` bildet `there_too` aus `bound`, das Importe ausdrücklich auslässt. Die spätere Kollisionsprüfung für mitgebrachte Importe betrachtet eine andere Menge. Vor dem Schreiben zusätzlich `want` mit `imported_there` des bisherigen Ziels schneiden. Für den Nachweis lässt sich unabhängig davon prüfen, welche Namen neu im Ziel definiert sind und dort vorher durch einen Import belegt waren.

```python
def imported_there(text):
    t = ast.parse(text)
    return ({k for s in t.body for k in gs.imported(s)}
            | {k for k, _ in gm._under_a_condition(t)})
def hit(before, after):
    b, a = gs.Joined(before).owners(), gs.Joined(after).owners()
    return sorted((file, n) for n in b.keys() & a.keys()
                  for file in set(a[n]) - set(b[n])
                  if n in imported_there(before.get(file, "")))
```

Die Zusatzprobe `hit(b, a)` vor dem Aufruf von `move` meldete genau in den drei fehlerhaften Zeilen `[('gw_core.py', 'pi')]`. Die reine Definition bleibt durch die vorhandene Prüfung abgedeckt. Der lokale Import bleibt zulässig. Für `hit(gm.at_commit("f5dfe6df"), gm.at_commit("cec6a10f"))` im Git-Arbeitsbaum mit der echten Layerliste kam `[]`. Der gleichnamige Import und die Ausweichzuweisung von `cv2` stehen beide in `gateway.py` und sind kein Umzug.

## Nachprüfung und Reichweite

- [Alle fünf Proben aus R874](maschinentag.r874.codex-probes.md) wiederholt. `range(gw_core.y)` ergibt wieder `[0, 1]`. `r` allein wird bei beiden Lambda-Vorgabewerten verweigert. Mit `r` und `y` zusammen ergibt sich jeweils wieder 2, beide Sichten und Nachweis leer. Einfacher Zugriff und Lambda-Rumpf bleiben bei 2 und `[3, 3]`.
- `class K: step = step` und das Lesen vor einer späteren Klassenbindung werden verweigert. Die getrennten Klassennamen `a = 11`, `b = a` und der Modulzugriff `c = step` bleiben beim Umzug von `step` zulässig. Der gelesene Wert bleibt 7.
- Alle zwölf echten Dateien am Kopf mit `Joined` geprüft, keine Meldung. Pro Datei die Menge aus `bound` der obersten Anweisungen und `of_the_module` gegen die global gelesenen oder zugewiesenen Namen aus `symtable` samt Kindern geprüft. Nur Python führt zusätzlich die Schleifenziele `o` in `gateway.py:504` und `n`, `d` in `gw_lane.py:1125`.
- `python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py` in `lcnc-gateway` ergab 70 bestandene Tests und 227 bestandene Untertests. `git diff --check f5dfe6df cec6a10f` sauber. Kein eigener Voll-, Maschinen- oder Merge-Gate-Lauf.
