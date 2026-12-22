# R755 · MT-I217 am 22. Dezember 2026

Geprüft wurde `db657d30..cb09a48c82055f39a9ff20d8815790e2d03dd50d`.
Der gespeicherte Stand von `origin/development`,
`b65c79e0b3c69b6c10a5349dd283578d1cb8d2d7`, ist Vorfahr.
`git diff --check` war sowohl für das Delta als auch ab diesem Vorfahren sauber.

## Ausgeführte Prüfungen

Im sauberen Worktree `/home/cnc/lcnc-suite-3b2` mit dem Python-Interpreter
der Testumgebung, wegen des lokalen Sockettests außerhalb der Sandbox.

```sh
python3 -B -m pytest -p no:cacheprovider -q --tb=short scripts/inventory scripts/test_select
```

**422 bestanden in 28,74 s.** Die [R753-Probe](maschinentag.r753.codex-probes.md)
und die [R754-Probe](maschinentag.r754.codex-probes.md) liefen unverändert.
R753 zeigt neue Atome, Anzahl der ungelösten Stellen und Gleichheit des
Adapters mit dem Ausgangszustand. R754 zeigt anstelle der Atome die von der
Fake-INI empfangenen Fragen.

```text
opener ['ini:EXTRA/OPEN'] 0 unchanged False
method [] 4 unchanged False
factory [] 4 unchanged False
getattr [] 2 unchanged False
self [] 2 unchanged False
tuple [] 1 unchanged False
direct [] 2 unchanged False
original [('BASE', 'KEPT')] 0 True
self.inis [('BASE', 'KEPT'), ('EXTRA', 'PROBE')] 1 False
getattr(self, "inis", {}) [('BASE', 'KEPT'), ('EXTRA', 'PROBE')] 1 False
```

## Vollständiges Inventar mit einzelnen Quelltextänderungen

Die Probe ersetzt nur die Eingabe von `gateway_sources` im Speicher.
Sie kompiliert die Varianten ohne Gateway-Import. Die letzte Spalte
vergleicht die gesamte Ausgabe von `py_atoms()` mit dem unveränderten
Kopf. Davor steht die Zahl ungelöster INI-Stellen.

```text
missing _ini_open 1 False
duplicate _ini_open 1 False
import _ini_open 1 False
missing _WriteIni 1 False
duplicate _WriteIni 1 False
import _WriteIni 1 False
getattr(o,"inis",{}) 1 False
setattr(o,"inis",{}) 1 False
delattr(o,"inis") 1 False
hasattr(o,"inis") 1 False
getattr(o,"other",{}) 0 True
missing both 0 True
document 0 True
release 1 False
```

`missing both` entfernt beide Definitionen und lässt die Aufrufer
stehen. Das zeigt, wann die Zählung aussetzt. Es ist kein lauffähiger
Ersatz für die beiden Definitionen. `release` verwendet genau die
zusätzliche Frage aus R754.

```python
from pathlib import Path
from hashlib import sha256
import sys, ast
sys.path.insert(0, 'scripts/inventory')
import py_atoms as pa
source = Path("lcnc-gateway/gateway.py").read_text()
parts = {n.name: ast.get_source_segment(source,n) for n in ast.parse(source).body
         if getattr(n,'name',None) in ('_ini_open', '_WriteIni')}
assert len(parts)==2
base = pa.py_atoms()
def report(label, text):
    compile(text,'gateway.py','exec')
    current = pa.gateway_sources
    try:
        pa.gateway_sources = lambda root: {**current(root), 'gateway.py': text}
        result = pa.py_atoms()
    finally:
        pa.gateway_sources = current
    print(label, len(result['adapters']['ini']['unresolved']), result == base, flush=True)
for name, block in parts.items():
    report('missing '+name, source.replace(block, ''))
    report('duplicate '+name, source+'\n'+block+'\n')
    report('import '+name, source+f'\nfrom other import read as {name}\n')
for call in ('getattr(o,"inis",{})', 'setattr(o,"inis",{})', 'delattr(o,"inis")', 'hasattr(o,"inis")', 'getattr(o,"other",{})'):
    report(call, source+'\n'+call+'\n')
report('missing both', source.replace(parts['_ini_open'], '').replace(parts['_WriteIni'], ''))
report('document', source.replace("The ONE way the gateway opens", "The shared way the gateway opens"))
report('release',source.replace('        self._held = False\n        self._hal = _HAL_UNTAKEN\n\n    def renew(', '        for ini in getattr(self, "inis", {}).values():\n            ini.find("EXTRA", "PROBE")\n        self._held = False\n        self._hal = _HAL_UNTAKEN\n\n    def renew('))
```

Kein Merge-Gate, kein nativer Lauf oder Zugriff auf die Maschine.
Der Produkt-Worktree blieb unverändert.
