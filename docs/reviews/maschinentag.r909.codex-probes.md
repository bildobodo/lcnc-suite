# R909 · Reihenfolge der Q-Wörter · 31. Dezember 2026

Geprüft an `be61ad1f3a0693a748600dd49e9968eba91b5edd`.

## MT-I436 · Echter Parser, Remap in der Testumgebung

Im Projektverzeichnis in einer eigenen Shell starten. Standalone-`rs274` 2.9.4 liest die Blöcke und führt `g682` aus der Testumgebung des Kopfes mit den echten Interpreter-Rückgabecodes aus. Eigener temporärer Ordner für HOME einschließlich der Werkzeugdatei. Keine Verbindung zur Maschine. Der Versuch nutzt die Geometrie und die Ausführungsfolge des Remaps, mit den Ersatzfunktionen des Tests für die Maschinenumgebung.

```bash
export TWP_TEST_PATH="$PWD/lcnc-gateway"
scratch=$(mktemp -d) || exit 1
cd "$scratch" || exit 1
export HOME="$PWD" PYTHONDONTWRITEBYTECODE=1
cat > isolated.ini <<'EOF'
[PYTHON]
TOPLEVEL=./toplevel.py
PATH_PREPEND=.
[RS274NGC]
PARAMETER_FILE=./params.var
REMAP=G68.2 modalgroup=1 argspec=pqxyzijkr python=readq
EOF
cat > toplevel.py <<'EOF'
import remap
EOF
cat > fractional.ngc <<'EOF'
G68.2 P2 Q0 X4
G68.2 P2 Q0.9 X99
G68.2 P2 Q1 X0
G68.2 P2 Q2 X10
G68.2 P2 Q3.9 Y5
M2
EOF
cat > remap.py <<'PY'
import os, sys
import interpreter as api
sys.path.insert(0,os.environ["TWP_TEST_PATH"])
from test_twp_transform import TestTheRemapsThreePoints as Test
t=Test()
env=t._commands()
for name in ("INTERP_OK","INTERP_EXECUTE_FINISH","INTERP_ERROR","INTERP_EXIT"):
    env[name]=getattr(api,name)
def readq(self,**words):
    b=self.blocks[self.remap_level]
    print("block",self.filename,b.q_flag,b.q_number,flush=True)
    res=yield from env["g682"](self,**words)
    print("origin",env['twp_matrix'][:3,3].T,t.errors,flush=True)
    return res
PY
timeout 5s /usr/bin/rs274 -g -i isolated.ini fractional.ngc 2>&1 |head -36
```

Der Parser liefert 0.0, 0.9, 1.0, 2.0 und 3.9. Der letzte Block erzeugt `SET_AUX_OUTPUT_VALUE(2,1.000000)`, der Ursprung ist (99,0,0), die Fehlerliste leer. Das trennt zwei Effekte. Q0.9 ersetzt die gültige Angabe X4 und Q3.9 schließt die Definition ab.

## Einzelproben in der Testbindung

Aus `lcnc-gateway` am geprüften Kopf mit NumPy. Die Kontrolle ändert nur eine Speicherkopie des Remaps. Sie prüft vor der Umwandlung, ob der Zahlenwert einem erlaubten Index entspricht.

```bash
python3 -B - <<'PY'
from test_twp_transform import TestTheRemapsThreePoints as T
from pathlib import Path
from unittest.mock import patch, mock_open
import numpy as np
t=T()
src=Path("../examples/sim_config/twp/python/remap.py").read_text()
expr="int(c.q_number if c.q_flag else 0)"
assert src.count(expr)==4
control=src.replace(expr,"c.q_number if c.q_flag else 0").replace(
    "    source = (command, self.filename)",
    "    if q not in range(calls): return False\n    q = int(q)\n    source = (command, self.filename)")
def machine(task,name,s):
    with patch("builtins.open",mock_open(read_data=s)):
        m=t._machine(task)
    if name=="g684":
        assert m.call("g682",x=10,y=20,z=30)==m.call("g53x_core")=="ok"
    return m

for version in (src,control):
    bad=good=0
    for task in (0,1):
        for name in ("g682","g684"):
            for p in (2,3):
                for q in (-0.5,0.9,3.9 if p==2 else 1.9):
                    m=machine(task,name,version)
                    parent=m.env["twp_matrix"].copy()
                    status,was=m.status,m.defined
                    assert m.call(name,p=p,q=0.0,x=4,i=1)=="ok"
                    if q>3: assert m.points(name,t.GOOD,(1,2))=="ok"
                    got=m.call(name,p=p,q=q,x=99,y=5 if q>3 else 0,i=100 if q<1 else 0,k=1 if q>1 else 0)
                    if version is control:
                        assert got=="exit" and len(t.errors)==1
                        assert m.env["twp_build_params"]=={} and (m.status,m.defined)==(status,was)
                        np.testing.assert_array_equal(parent,m.env["twp_matrix"])
                    elif got=="ok":
                        bad+=1
                m=machine(task,name,version)
                assert m.call(name,p=p,q=0.0,x=4,i=1)=="ok"
                if p==2: assert m.points(name,t.GOOD,(1,2))=="ok"
                assert m.call(name,p=p,q=3.0 if p==2 else 1.0,y=5,k=1)=="ok"
                assert m.status==1 and m.origin()[0]==(4 if name=="g682" else 14)
                good+=1
    print("control",version is control,"fractional accepted",bad,"valid",good)
PY
```

Vier Kombinationen aus Befehl und P-Wort, zwei Zweige, jeweils Q−0.5, Q0.9 und ein gebrochener Endindex. Original 24 Annahmen, Kontrolle 24 Ablehnungen unter Erhalt der alten Matrix und des Status. Die acht regulären Folgen bleiben in beiden Versionen grün.

## Neustart und Fortsetzung

Jeweils mit allen möglichen nichtleeren unvollständigen Anfängen beider Befehle. Neues Q0 und Fortsetzung ohne Q0 werden getrennt geprüft. Alle 32 Fallpaare bestehen. Bei gleichem Namen setzt der passende nächste Block die Folge fort. Ein abweichender Dateiname sperrt die Fortsetzung. Ein neues Q0 liefert immer dasselbe Ergebnis wie ein frischer Entwurf.

```bash
python3 -B - <<'PY'
from test_twp_transform import TestTheRemapsThreePoints as T
import numpy as np
t=T()
for name in ("g682","g684"):
    for task in (0,1):
        def setup():
            m=t._machine(task)
            if name=="g684": m.orient()
            return m
        n=0
        for p in (2,3):
            for length in range(1,4 if p==2 else 2):
                def feed(m, start, end, old=False):
                    if p==2:
                        return m.points(name,t.OLD if old else t.GOOD,range(start,end))
                    r=None
                    for q in range(start,end):
                        r=m.call(name,p=3,q=q,x=(9 if old else 1) if not q else 0,i=10 if not q else 0,k=q)
                    return r
                size=4 if p==2 else 2
                for source in ("part.ngc","other.ngc"):
                    m=setup()
                    was=m.defined
                    assert feed(m,0,length,True)=="ok"
                    m.filename=source
                    assert feed(m,0,size-1)=="ok" and m.defined==was
                    assert feed(m,size-1,size)=="ok" and m.defined==was+1
                    clean=setup()
                    assert feed(clean,0,size)=="ok"
                    np.testing.assert_allclose(m.env["twp_matrix"],clean.env["twp_matrix"])
                    m=setup()
                    assert feed(m,0,length,True)=="ok"
                    m.filename=source
                    ret=feed(m,length,size)
                    assert ret==("ok" if source=="part.ngc" else "exit")
                    assert m.defined==was+(source=="part.ngc")
                    n+=1
        print(name,task,n,"pairs")
PY
```
