# R874 · Gegenproben zum Umzugswerkzeug und zu den Seitentests · 28. Dezember 2026

Gemeinsame Basis `f5dfe6df`, Kandidat `589a921dd0889c47c1dc7b278daf742ec120f0c7`. Die drei Änderungen seit `9c5f0b52` betreffen das Werkzeug und die Tests einschliesslich ihrer Hilfsdateien. `git diff --check f5dfe6df..589a921d` war sauber. Proben im separaten Export unter Python 3.13. Die synthetischen Gateway-Module existieren ausschliesslich im Speicher.

## MT-I391 und MT-I392 reproduzieren

Im Wurzelverzeichnis des Exports in einem eigenen Python-Prozess ausführen. Die beiden Dateien sind schon vor dem Umzug verbunden. Die drei Listen sind in dieser Reihenfolge die Fehler der Ausgangssicht, der Zielsicht und des Umzugsnachweises.

```python
import sys, types
sys.path[:0] = ["scripts", "lcnc-gateway"]
import gateway_move as gm
gs = gm.gd._source()
gs.LAYERS = ("gw_core.py",)

def result(files):
    mod = types.ModuleType("gw_core")
    sys.modules["gw_core"] = mod
    env = {}
    exec(files["gw_core.py"], vars(mod))
    exec(files["gateway.py"], env)
    try:
        return env["read"]()
    except NameError as err:
        return str(err)

direct = "[(y := x) for x in (1, 2)]"
for rhs, use, names in [
    (direct, "y", ["r", "y"]),
    (direct, "[y for y in range(y)]", ["r", "y"]),
    ("[(lambda v=(y := x): v)() for x in (1, 2)]", "y", ["r"]),
    ("[(lambda *, v=(y := x): v)() for x in (1, 2)]", "y", ["r"]),
    ("[(lambda: (y := 3))() for x in (1, 2)]", "r", ["r"]),
]:
    before = {"gateway.py": f"import gw_core\nr = {rhs}\ndef read(): return {use}\n",
              "gw_core.py": "step = 7\n"}
    print(rhs, use, names)
    try:
        after = gm.move(before, names, "gw_core.py")
    except gm.Refused as exc:
        print("refused", exc)
        continue
    print(after["gateway.py"].strip())
    print(gs.Joined(before).faults(), gs.Joined(after).faults(), gm.proof(before, after, {}))
    print(result(before), "->", result(after))
```

| Fall | Vorher | Nachher an `589a921d` | Sicht vorher / nachher / Nachweis |
| --- | --- | --- | --- |
| Einfacher Zugriff auf `y` | 2 | 2 über `gw_core.y` | `[] [] []` |
| MT-I391 · `range(y)` im ersten Iterationsausdruck | `[0, 1]` | `NameError` für `y` | `[] [] []` |
| MT-I392 · Vorgabewert von `v` | 2 | `NameError` für `y` | `[] [] []` |
| MT-I392 · Vorgabewert nur per Schlüsselwort | 2 | `NameError` für `y` | `[] [] []` |
| Zuweisung im Rumpf des Lambda | `[3, 3]` | `[3, 3]` | `[] [] []` |

**Vergleich mit `9c5f0b52`.** Dort wurde der gemeinsame Umzug von `r` und `y` in den ersten beiden Fällen noch verweigert. Die falsche Zuordnung des ersten Iterationsausdrucks bestand bereits beim alleinigen Verschieben der lesenden Funktion. Beide Vorgabewerte gingen schon dort unbemerkt durch.

**MT-I391.** Der erste Iterationsausdruck wird im umgebenden Bereich ausgewertet. `gateway_source.py:_binds` behandelt ihn zusammen mit dem Schleifenziel als Teil des inneren Bereichs. Damit verlieren sowohl `gateway_move.py:_qualified` als auch `Joined.faults` denselben Zugriff. Der Gegentest mit von Hand korrigiertem `range(gw_core.y)` liefert wieder `[0, 1]`. Jetzt meldet `proof` allerdings ``view: gateway.py:2: `gw_core.y` beside a local `y`: as one text they are the same``. Bei einer genauen Zuordnung muss auch `_Part._look` den ersten Iterationsausdruck getrennt behandeln.

**MT-I392.** `gateway_source.py:_through_a_comprehension` überspringt beim Lambda auch `args.defaults` und `args.kw_defaults`. Dort läuft `y := x` beim Erzeugen des Lambda in der Comprehension. `bound` kennt nur `r`, daher lässt das Werkzeug `return y` beim Umzug zurück. Die Vorgabewerte mitverfolgen und den Rumpf im eigenen Bereich belassen.

### Abgrenzung am echten Code

Eine konservative Vorprüfung erkennt die drei fehlerhaften Varianten in der Quelle und jeweils auch nach dem fehlerhaften Umzug. Beide positiven Kontrollen bleiben frei. Für den Vergleich mit dem Produkt im eigenen Prozess `gs = gm.gd._source()` mit der echten Layerliste verwenden.

```python
import ast
def risk(text):
    for c in ast.walk(ast.parse(text)):
        if not isinstance(c, gs._Comp):
            continue
        targets = {a.id for g in c.generators for a in ast.walk(g.target) if isinstance(a, ast.Name)}
        first = {a.id for a in ast.walk(c.generators[0].iter) if isinstance(a, ast.Name)}
        if first & targets:
            yield ("first", c.lineno)
        for node in ast.walk(c):
            if isinstance(node, ast.Lambda):
                for d in node.args.defaults + node.args.kw_defaults:
                    if d and any(isinstance(x, ast.NamedExpr) for x in ast.walk(d)):
                        yield ("default", d.lineno)
```

Für `f5dfe6df`, `b56fa14d`, `9c5f0b52` und `589a921d` jeweils alle Dateien aus `gm.at_commit(rev)` geprüft. In keinem Stand traf `risk` zu. Je 267 Comprehensions und drei Zuweisungsausdrücke. Am Kopf stehen diese in `gateway.py:2240,2267` und `gw_facts.py:230` ausserhalb der Comprehensions. `Joined.faults()` ist am Kopf leer. Die über die Originaldateien summierten Zähler `gm._f_texts(ast.parse(source))` mit je 343 Einträgen einschliesslich Mehrfachvorkommen stimmen in allen vier Ständen überein.

## Nachprüfung R873 und Seite

- [Gegenprobe aus R873](maschinentag.r873.codex-probes.md) wiederholt. Das Muster mit `gw_core` liefert beidseits 2. Das Muster mit `step` und die lokale Zuweisung werden verweigert. Einfacher Zugriff und gewöhnlicher F-String liefern weiter 7 bzw. den Text `"7"`. Beide Richtungen mit `=` werden verweigert. Der Handeingriff in Gegenrichtung meldet `an f-string says something else: f: 'gw_core.step='`.
- `lcnc-gateway` mit `python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py` ergab 65 bestandene Tests und 186 bestandene Untertests.
- `lcnc-webui` mit `node node_modules/vitest/vitest.mjs run --maxWorkers=1 src/startCheck.test.ts src/toolLoadWords.test.ts src/tsconfigCoverage.test.ts src/viteProxyCoverage.test.ts` ergab 24 bestandene Tests. Der erste Aufruf in der Sandbox hatte `spawnSync python3 EPERM` gemeldet. Wiederholung mit zugelassenem Python-Unterprozess.
- Nur im Export `startCheck.test.ts` durch den alten Stand aus `9c5f0b52` ersetzt. Die Suche nach `_coord_basis_unconfirmed` ergibt −1 und der Wächter nennt `src/startCheck.test.ts`. Mit dem neuen Test und allein dem geänderten Rückgabewert `"controller status not read"` in `gw_coords.py:503` scheitert genau die Prüfung der wörtlichen Koordinatengründe in `startCheck.test.ts:156`. Beide Änderungen im Export rückgängig gemacht.
- Kein eigener Voll-, Browser-, Maschinen- oder Merge-Gate-Lauf.
