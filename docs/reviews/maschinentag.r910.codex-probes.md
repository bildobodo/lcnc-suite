# R910 · Gegenproben zu MT-I436 · 31. Dezember 2026

Geprüft an `c2cf7e372c17bb7bb502c1d88cf6d60df0a03661`. Beide Proben im Projektverzeichnis starten.

## Standalone-Interpreter

Die erste Folge entspricht [R909](maschinentag.r909.codex-probes.md). Der zweite Versuch lässt den falschen Anfang weg, damit Q3.9 auch allein geprüft wird. Der Interpreter selbst liest die Programme. Die Testumgebung stellt den Remap ohne Maschine bereit. Das temporäre HOME hält auch die Werkzeugdatei getrennt.

Fünf Ablehnungen ohne Veröffentlichung, danach fünf gültige Programme mit je einer Veröffentlichung. Sowohl mit ausdrücklichem Q0 als auch bei ausgelassenem ersten Q lag der P2-Ursprung bei (4,0,0).

```bash
python3 -B - <<'PY'
from pathlib import Path
import tempfile, os, subprocess
src=Path.cwd() / 'lcnc-gateway'
ini="""[PYTHON]
TOPLEVEL=./toplevel.py
PATH_PREPEND=.
[RS274NGC]
PARAMETER_FILE=./params.var
REMAP=G68.2 modalgroup=1 argspec=pqxyzijkr python=readq
"""
remap="""import os, sys
import interpreter as api
sys.path.insert(0,os.environ["TWP_TEST_PATH"])
from test_twp_transform import TestTheRemapsThreePoints as Test
t=Test()
env=t._commands()
for name in ("INTERP_OK","INTERP_EXECUTE_FINISH","INTERP_ERROR","INTERP_EXIT"):
    env[name]=getattr(api,name)
env["_canon_error"] = lambda _,msg: print("REFUSED",msg,flush=True)
def readq(self,**words):
    b=self.blocks[self.remap_level]
    print("block",self.filename,b.q_flag,b.q_number,flush=True)
    res=yield from env["g682"](self,**words)
    print("origin",env['twp_matrix'][:3,3].T,t.errors,flush=True)
    return res"""
with tempfile.TemporaryDirectory(prefix='r910-codex.') as d:
    home=Path(d)
    (home/"isolated.ini").write_text(ini)
    (home/"toplevel.py").write_text("import remap\n")
    (home/"remap.py").write_text(remap)
    bad="G68.2 P2 Q0 X4\nG68.2 P2 Q0.9 X99\nG68.2 P2 Q1 X0\nG68.2 P2 Q2 X10\nG68.2 P2 Q3.9 Y5\n"
    end=bad.replace("G68.2 P2 Q0.9 X99\n","")
    cases=[bad,end,"G68.2 P3 Q0 I1\nG68.2 P3 Q1.9 K1\n","G68.2 P0 Q313.9 I30\n","G68.2 P1 Q123.9 I30\n",
           end.replace('3.9','3.0'),end.replace('3.9','3').replace('Q0 ',''),"G68.2 P3 Q0 I1\nG68.2 P3 Q1 K1\n","G68.2 P0 Q313 I30\n","G68.2 P1 Q123 I30\n"]
    for i, program in enumerate(cases):
        (home/'p.ngc').write_text(program+'M2\n')
        r=subprocess.run(['/usr/bin/rs274','-g','-i','isolated.ini','p.ngc'],cwd=d,env=dict(os.environ,HOME=d,TWP_TEST_PATH=str(src),PYTHONDONTWRITEBYTECODE='1'),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=5)
        lines=[l for l in r.stdout.splitlines() if 'REFUSED' in l or 'SET_AUX_OUTPUT' in l or l.startswith('origin')]
        print(i,lines[-2:])
        assert r.stdout.count("REFUSED")==int(i<5) and r.stdout.count("SET_AUX_OUTPUT_VALUE(2,1.000000)")==int(i>=5), r.stdout
PY
```

## Beide Befehle in Vorschau und simuliertem Task

128 Ablehnungen mit unveränderter Matrix, Vordrehung, Pose und unverändertem Status. 32 erfolgreiche Kontrollen mit fehlendem oder explizitem Standardwert. Die nicht endlichen Werte werden direkt in der Testbindung eingespeist.

```bash
cd lcnc-gateway
python3 -B - <<'PY'
from test_twp_transform import TestTheRemapsThreePoints as T
import math
import numpy as np
t=T()
count=0
accepted=0
for name in ("g682","g684"):
  for task in (0,1):
    def prepare():
        m=t._machine(task)
        if name=="g684": m.orient()
        return m
    for p,default in enumerate((313,123,0,0)):
        last=(313,123,3,1)[p]
        invalid=[default+0.9,last+0.9,-0.5] if p>=2 else [last+0.9]
        invalid.extend([math.nextafter(float(last),x) for x in (math.inf,-math.inf)])
        invalid.extend((math.nan,math.inf,-math.inf,1e300))
        for q in invalid:
            m=prepare()
            old=m.env["twp_matrix"].copy()
            snapshot=lambda:(m.defined,m.status,m.env["pre_rot"],*[m.env.get("twp_pose_"+a) for a in 'abc'])
            before=snapshot()
            if p>=2:
                assert m.call(name,p=p,q=0,x=4,i=1)=='ok'
                if p==2 and q>2: assert m.points(name,t.GOOD,(1,2))=="ok"
            assert m.call(name,p=p,q=q,x=99,y=5,k=1)=='exit'
            assert len(t.errors)==1 and m.env["twp_build_params"]=={} and snapshot()==before
            np.testing.assert_array_equal(m.env["twp_matrix"],old)
            count+=1
        for kw in ({},{'q':float(default)}):
            m=prepare()
            was=m.defined
            assert m.call(name,p=p,x=4,i=1,**kw)=='ok'
            if p==2: assert m.points(name,t.GOOD,(1,2,3))=='ok'
            if p==3: assert m.call(name,p=3,q=1.0,k=1)=='ok'
            assert m.defined==was+1 and not t.errors
            accepted+=1
print('rejected',count,'accepted',accepted)
PY
```
