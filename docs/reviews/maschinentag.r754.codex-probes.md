# R754 · Gegenproben zum INI-Inventar · 22. Dezember 2026

Geprüfter Kopf `db657d300c42f5ba9606406c9e1635c8c1d3e3e7` auf
`5e6f365d`. Nur die drei Inventardateien unterscheiden sich.
In `atoms.py.json` hat sich nur die Beschreibung der Formen geändert.

## Unveränderter Kopf

Die [Probe aus R753](maschinentag.r753.codex-probes.md) lief unverändert
auf einem temporären Git-Auszug. Angegeben sind die neuen Atome,
die Anzahl der ungelösten Stellen und die Gleichheit mit der Referenz.

```text
opener ['ini:EXTRA/OPEN'] 0 unchanged False
method [] 4 unchanged False
factory [] 4 unchanged False
getattr [] 2 unchanged False
self [] 2 unchanged False
tuple [] 1 unchanged False
direct [] 2 unchanged False
```

Die zusätzliche Lesung `kept.opened().find("EXTRA", "KEPT")` in
`_ini_open` macht jetzt auch im vollständigen Inventartest
`test_gateway_atoms_are_the_committed_file` rot (1 rot, 58 grün).

Die kombinierte Prüfung lief zuerst im Auszug. Dort fehlten Git und
die Node-Module, und die Sandbox sperrte den lokalen Porttest
(334 grün, 8 rot). Die Wiederholung am unveränderten Worktree
`/home/cnc/lcnc-suite-3b2` außerhalb der Sandbox ergab **342/342 grün**.
Die Abdeckungstests im Auszug ergaben weitere **75/75 grün**.

```sh
python3 -B -m pytest -p no:cacheprovider -q --tb=short scripts/inventory/test_inventory.py scripts/test_select
python3 -B -m pytest -p no:cacheprovider -q scripts/inventory/test_coverage.py --tb=short
```

## MT-I217 · Zugriff auf den Speicher mit festem Attributnamen

Die Probe setzt in einer Kopie von `_WriteStatus.release` vor
`self._held = False` je eine Schleife ein. Sie führt nur die drei
Definitionen mit einer Fake-INI aus. Der Adapter liest jeweils den
vollständigen Gateway-Quelltext. Die Spalten zeigen den Ausdruck,
die tatsächlich gestellten Fragen, die Anzahl ungelöster Stellen und
die Gleichheit des Inventars mit dem unveränderten Stand.

```text
original [('BASE', 'KEPT')] 0 True
self.inis [('BASE', 'KEPT'), ('EXTRA', 'PROBE')] 1 False
getattr(self, "inis", {}) [('BASE', 'KEPT'), ('EXTRA', 'PROBE')] 0 True
```

```python
from __future__ import annotations
import ast
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, 'scripts/inventory')
from py_atoms import ini_adapter

path = Path("lcnc-gateway/gateway.py")
source = path.read_text()
pos = source.index("        self._held = False", source.index("    def release(", source.index("class _WriteStatus:")))
def variant(expr):
    return source[:pos]+f'        for ini in {expr}.values():\n            ini.find("EXTRA", "PROBE")\n'+source[pos:]

def calls(text):
    tree = ast.parse(text)
    tree.body = [n for n in tree.body if getattr(n, 'name', None) in {'_WriteStatus','_ini_open','_WriteIni'}]
    assert len(tree.body) == 3
    trace = []
    binding = SimpleNamespace(find=lambda *args: trace.append(args))
    thread = SimpleNamespace()
    env = dict(_HAL_UNTAKEN=object(), _writing=thread, current_link=lambda:None, _ini_file=lambda p:binding)
    exec(compile(tree, "gateway.py", "exec"), env)
    owner = env['_WriteStatus'](None)
    thread.mine = (None, owner)
    env['_ini_open']("example.ini").find("BASE", "KEPT")
    owner.hold()
    owner.release()
    return trace

def scan(text):
    return ini_adapter({"gateway.py": text}, {})
ref = scan(source)
for expr in ('original', 'self.inis', 'getattr(self, "inis", {})'):
    text = source if expr == 'original' else variant(expr)
    a = scan(text)
    print(expr, calls(text), len(a['unresolved']), a == ref, flush=True)
```

Für den Test mit der vollständigen Inventarsuite in einem separaten
Auszug die beiden Zeilen der Variante mit `getattr` in die Datei
einsetzen. Die gespeicherte `atoms.py.json` bleibt unverändert.

```python
        for ini in getattr(self, "inis", {}).values():
            ini.find("EXTRA", "PROBE")
```

**Kontrolle der Korrekturrichtung.** In einer temporären Kopie von
`scripts/inventory/py_atoms.py` vor dem Zweig für `ast.Attribute`
bei `INI_STORES` diese Bedingung ergänzt.

```python
            elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                  and n.func.id in {"getattr", "setattr", "delattr"}
                  and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant)
                  and (file, n.args[1].value) in INI_STORES):
                unresolved.append(site(file, "the INI holder's store named outside its boundary", ast.unparse(n)))
```

| `scripts/inventory/test_inventory.py` | Am Kopf | Mit Probeänderung im Adapter |
|---|---|---|
| Gateway unverändert | 59 grün | 59 grün |
| Gateway mit der zusätzlichen Frage über `getattr` | 59 grün | 58 grün, `test_gateway_atoms_are_the_committed_file` rot |

Der einzige veränderte Eintrag der kleinen Probe ist die letzte Zeile.

```text
getattr(self, "inis", {}) [('BASE', 'KEPT'), ('EXTRA', 'PROBE')] 1 False
```

## Reichweite der Angaben zur Definition

In einer separaten Probe gegen `ini_adapter` mit dem vollständigen
`gateway.py` habe ich die Top-Level-Definition aus
`ast.get_source_segment` verwendet. Eine zusätzliche abweichende
Definition wird gemeldet. Beim Entfernen oder identischen Wiederholen
der Definition und bei `from other import read as _ini_open` am Dateiende
bleibt die Adapterantwort jeweils gleich. Das sind Quelltextvarianten,
keine ausgeführten Importe. Ein geänderter Docstring bleibt wie gewollt
ohne Wirkung.

Alle Änderungen der Proben waren auf temporäre Kopien beschränkt.
Kein Maschinenzugriff, kein Browser- oder natives Gate, kein Merge.
