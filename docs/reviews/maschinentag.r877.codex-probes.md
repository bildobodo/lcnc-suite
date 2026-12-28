# R877 · Bedingte Importe beim Umzug · 28. Dezember 2026

Geprüft gegen `f5dfe6df` am Kopf `e249634dffee5bf619d63780795946ae8d8eac69`. Die zwei Commits seit `4f32b57d` ändern nur `scripts/gateway_move.py` und `lcnc-gateway/test_gateway_move.py`. Die Laufzeitproben erfolgten unter Python 3.13 in einem separaten Export.

## MT-I394

Beide Blöcke der [R876-Probe](maschinentag.r876.codex-probes.md) unverändert wiederholt. Die vier Fälle mit bedingter Bindung des gelesenen Namens werden vor dem Schreiben verweigert. Beide direkten Importe liefern weiter π. Beide Kontrollen mit Pythons `pow` liefern weiter 3. Sicht und Nachweis sind bei allen vier zulässigen Umzügen leer.

Die folgende Erweiterung lief im Wurzelverzeichnis des Exports. Jede Prüfung eines Handeingriffs läuft in beiden Richtungen.

```python
import sys
sys.path[:0]=["scripts","lcnc-gateway"]
import gateway_move as gm
gs=gm.gd._source()
gs.LAYERS=("gw_core.py",)
def pick(a,b):
    return f"try:\n    from math import {a} as x\nexcept ImportError:\n    from math import {b} as x\n"
p,q=pick("pi","e"),pick("e","pi")
def pair(here,there):
    return {"gateway.py": "import gw_core\n"+here, "gw_core.py":there}
def compare(b,a,label):
    for src,dst in [(b,a),(a,b)]:
        assert any(label in line for line in gm.proof(src,dst,{})), (label,src,dst)
uses=["def calc(): return x\n", "def calc(v=x): return v\n",
      "def calc(v: 'x'): return v\n", "def calc(): return [x for x in range(x)]\n",
      "def calc(): return (lambda v=x: v)()\n", "def calc(): return f'{x}'\n"]
refusals=0
for h,t in ((p,q),(p,p),(p,""),("",q),("from math import pi as x\n",p)):
    for use in uses+["print(x)\n"]:
        compare(pair(h+use,t), pair(h,t+use),"asked of another file")
        if use.startswith("def"):
            try: gm.move(pair(h+use,t),["calc"],"gw_core.py")
            except gm.Refused: refusals+=1
            else: raise AssertionError((h,t,use))
print(refusals,"refusals")
compare(pair(p+"def calc(): return x\n",q),pair(p+"def calc(): return gw_core.x\n",q),"asked of another file")
for a,b in [(p,q),(p,p+"from math import pi as x\n"),("if False:\n    from math import pow\n","if True:\n    from math import pow\n")]:
    compare(pair("",a),pair("",b),"otherwise now")
for use in ["def calc(x): return x\n","def calc():\n    from math import e as x\n    return x\n",
            "def calc(): return [x for x in (1,2)]\n","def calc(): return (lambda x: x)(1)\n"]:
    b=pair(p+use,q)
    a=gm.move(b,["calc"],"gw_core.py")
    assert not gm.proof(b,a,{}),gm.proof(b,a,{})
print("ok")
```

- 30 von 30 automatischen Umzügen mit bedingt gebundenem Namen verweigert. 35 Paare von Handeingriffen einschliesslich der unbenannten Anweisung in beiden Richtungen erkannt.
- Auch der Wechsel des angesprochenen Moduls bei unverändertem Ort von `calc` und die drei Änderungen des Imports selbst werden jeweils in beiden Richtungen gemeldet.
- Vier Kontrollen mit lokalen Bindungen blieben zulässig. Ihr Nachweis war leer.

## Bestehende Grenze des Nachweises bei Handänderungen

Eine separate Zuweisung `x = None` wandert innerhalb derselben Datei über einen bedingten Import hinweg. An `f5dfe6df`, `4f32b57d` und `e249634d` liefert `calc` danach jeweils `None` statt π. Beide Sichten und `proof` bleiben leer. Für den Vergleich mit den älteren Ständen reicht der folgende Block bis einschliesslich der Ausgabe der beiden Werte. Die anschliessenden drei Umzugsversuche werden am Kandidaten alle verweigert.

```python
import sys, types
sys.path[:0]=["scripts","lcnc-gateway"]
import gateway_move as gm
gs=gm.gd._source()
gs.LAYERS=("gw_core.py",)
def observe(files):
    mod=sys.modules["gw_core"]=types.ModuleType("gw_core")
    exec(files["gw_core.py"],vars(mod))
    env={}
    exec(files["gateway.py"],env)
    return env["read"]()
for block in ["if True:\n    from math import pi as x\n", "try:\n    from math import pi as x\nexcept ImportError:\n    pass\n"]:
    default="x = None\n"
    b,a=({"gateway.py":"import gw_core\ndef read(): return gw_core.calc()\n","gw_core.py":t+"def calc(): return x\n"} for t in [default+block,block+default])
    print(observe(b),observe(a),gs.Joined(b).faults(),gs.Joined(a).faults(),gm.proof(b,a,{}))
    for names in [["x"],["calc"],["x","calc"]]:
        try: print(gm.move(b,names,"gateway.py","gw_core.py"))
        except gm.Refused as e: print("refused",e)
```

`_unsettled` verzeichnet die Reihenfolge der Importe. Die unabhängige konstante Zuweisung fehlt dort und gilt in `_running` als fest. Als Gegenversuch habe ich nur im Speicher in `_unsettled` direkt vor `for n in brings & names` die Zeile `brings |= set(gd._source().bound(s))` ergänzt. Damit meldet `proof` beide Varianten. Die obige Erweiterung bleibt grün. Bei allen 42 verschiedenen Dateiständen der geprüften Gateway-Historie bleibt der Rückgabewert von `_unsettled` mit dieser Ergänzung identisch.

Dieser Hinweis betrifft eine manuelle Umordnung im selben Modul. Die tatsächliche optionale Bindung `cv2` steht mit dem Ersatzwert im selben `try/except` in `gateway.py:19318–19321`. Sie bleibt beim ganzen Paket unverändert.

## Gemeinsamer Stand

Für die 21 Änderungen aus `git rev-list --reverse f5dfe6df..e249634d -- lcnc-gateway/gateway.py 'lcnc-gateway/gw_*.py'` die Dateien mit `gm.at_commit` geladen. `_by_another_condition` blieb zwischen je zwei aufeinanderfolgenden Ständen und über die Gesamtstrecke leer. Am Kopf hat nur `gateway.py` einen Eintrag in `_unsettled` für `cv2`. `Joined(head).faults()` ist leer. Die zwölf Produktdateien stimmen mit `026a17aa` überein.

`python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short test_gateway_move.py test_gateway_source.py` in `lcnc-gateway` ergab 82 bestandene Tests und 257 bestandene Untertests. `git diff --check f5dfe6df e249634d` sauber. Kein eigener Voll-, Browser-, Maschinen- oder Merge-Gate-Lauf.
