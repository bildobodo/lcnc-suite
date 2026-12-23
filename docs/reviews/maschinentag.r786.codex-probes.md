# R786 · 5b · Gegenproben vom 23. Dezember 2026

Stand `fa63aecdac093ef0d5b156bad0fb42986c943afe`, Basis `0db91e7f`.
Jeden Block einzeln aus der Wurzel von `/home/cnc/lcnc-suite-3b2d` starten.
Alle Proben laufen lokal. Keine Verbindung zur Maschine oder LAN-Sim.

## A · G30 während der Eingabe

Die Probe setzt die Vue-Skriptteile aus dem Kandidaten ein. Die sichtbare,
freigegebene X-Eingabe reicht ihr OK wie in `ToolsetterSettings.vue:393–394`
an `editDraft` weiter. Fokus, 3D-Marker und Transport sind ersetzt. Nur die
Antwort auf Refresh wird zugestellt. Die Probe erfasst den Auftrag beim
expliziten Speichern, bevor die Antwort darauf eine Rolle spielt.

Die Eingabe ist in allen Fällen der Ausdruck `100+20`. Die erste und die
zweite Zeile unterscheiden sich nur in der Reihenfolge von OK und dem
Lesen von X=130. In der dritten liegt die Eingabe zwischenzeitlich als
Tastaturentwurf beim Feld. In der vierten ändert sich nur Y.

```sh
cd lcnc-webui/src
node <<'JS'
const part=(name,start,end)=>{const s=require("fs").readFileSync(name+".vue","utf8"),i=s.indexOf(start),j=s.indexOf(end,i+1);if(i<0||j<i)throw Error(name);return s.slice(i,j)}

const src = `
import "./testGlobals"
import {ref,shallowRef,computed,watch,nextTick} from "vue"
import {afterSave,axisDiffers,captureDraft,contextChanged,enterAxis,followContext,followStored,replyApplies,sameG30,savePayload,shownG30} from "./g30Form"
import {openKeypad,keypadState,closeKeypad,draftShown,takeDraft,dropDraft,saveDraft} from "./useNumberKeypad"
import {onShown} from "./confirmedSaves"
import {validateEntry} from "./mathEval"
const returnFocusTo=()=>{}, noteG30Confirmed=()=>{}
async function play(order){
 const sent=[]
 let arrive
 const pending=new Promise(resolve=>{arrive=resolve})
 const request=(msg)=>{if(msg.cmd==="read_g30")return pending;sent.push(msg);return null}
 const props={linearUnit:"mm"},status=ref(null),connected=ref(true),g30Letters=ref(["X","Y","Z"])
 ${part("ToolsetterSettings","const g30Stored =","async function loadG30")}
 ${part("ToolsetterSettings","async function g30Request","// The draft belongs")}
 ${part("NumberKeypadStrip","const expr =","// Drafts")}
 ${part("NumberKeypadStrip","let _owner =","onMounted(loadFromState)")}
 ${part("NumberKeypadStrip","function confirm()","// Discard:")}
 const open=()=>{openKeypad({ownerId:"G30-X",value:shownG30(g30Draft.value,g30Stored.value,"X"),
     canConfirm:()=>true,onConfirm:v=>editDraft("X",v)});loadFromState()}
 takeStored(ticket(),{X:100,Y:0,Z:0},"confirmed")
 const refresh=refreshG30()
 open();expr.value+="+20";_dirty=true
 if(order==="hidden"){saveDraft(_owner,expr.value,_shown);closeKeypad(true)}
 if(order==="after-ok")confirm()
 arrive({ok:true,confirmed:true,values:order==="other-axis"?{X:100,Y:25,Z:0}:{X:130,Y:0,Z:0}})
 await refresh
 if(order==="hidden")open()
 if(order!=="after-ok")confirm()
 await saveG30()
 console.log(order,JSON.stringify({end:g30Ended.value,sent}))
}
;(async()=>{for(const order of ["before-ok","after-ok","hidden","other-axis"])await play(order)})()
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
before-ok {"end":null,"sent":[{"cmd":"set_g30","values":{"X":120},"based_on":{"X":130}}]}
after-ok {"end":{"captured":false,"values":[["X",120]]},"sent":[]}
hidden {"end":null,"sent":[{"cmd":"set_g30","values":{"X":120},"based_on":{"X":130}}]}
other-axis {"end":null,"sent":[{"cmd":"set_g30","values":{"X":120},"based_on":{"X":100}}]}
```

## B · Dieselben X-Werte am Gateway

`TestG30Write` verwendet das Fake-Binding und eine temporäre Parameterdatei.
Auf dem simulierten Controller steht bereits X=130. Die Spalten zeigen
Herkunft, Annahme, Fehler, MDI-Aufrufe und abschließenden Dateiwert.
Nur die Ergebniszeilen sind wiedergegeben.

```sh
cd lcnc-gateway
export HOME="$(mktemp -d)"
/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python -B - <<'PY'
import test_g30 as t, conftest
for basis in [130,100]:
    c=t.TestG30Write()
    conftest.pytest_runtest_setup(None)
    t.gateway._nml_connectable=lambda:False
    t.gateway._message_source=__import__("link_fixture").source()
    __import__("link_fixture").RESTS=True
    c.setUp()
    try:
        c.task.params[5181]=130
        r=c.send({"cmd":"set_g30","values":{"X":120},"based_on":{"X":basis}})
        print(basis, r["ok"], r.get("error"),[a for a in c.task.calls if a[0]=="mdi"], c.file(5181))
    finally:
        c.doCleanups()
PY
```

```text
130 True None [('mdi', '#5181=120.000000')] 120.0
100 False G30 changed meanwhile — reload [] 130.0
```

## C · Werkzeugprüfung in allen acht Winkelroutinen

Der eigenständige Interpreter `rs274` aus LinuxCNC 2.9.4 liest eine
temporäre Parameterdatei mit G54 R17 und eine leere Werkzeugtabelle.
Jede Routine läuft bis zum Abbruch wegen des fehlenden Werkzeugs.
Die Probe zählt die protokollierten Rotationen zusammen mit dem
abschließenden Wert von `#5230`. Die dritte Variante zieht allein den
vorhandenen Block `o100` vor `G92.1`, nur im Speicher. Der Lauf prüft
keinen externen Stopp während der Bewegung.

```sh
python3 -B - <<'PY'
from pathlib import Path
import subprocess, tempfile, os, re
from collections import Counter
for which in ('base','head','check-first'):
    count=Counter()
    for f in sorted(Path("subroutines/probe_basic").glob("probe_*_edge_angle.ngc")):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/"test.var").write_text("5220 1\n5230 17\n")
            (p/"tool.tbl").touch()
            src=subprocess.check_output(["git","show","0db91e7f:"+str(f)],text=True) if which=="base" else f.read_text()
            if which=="check-first":
                i=src.index("o100 if")
                j=src.index("o100 endif",i)+len("o100 endif")
                h=src.index("(Cancel G92 offsets)")
                src=src[:h]+src[i:j]+"\n"+src[h:i]+src[j:]
            (p/"job.ngc").write_text(src.split("M2 (end program)")[0]+"\nG54\n#3014=99 #3030=1 #3031=0\no<"+f.stem+"> call\nM2\n")
            r=subprocess.run(["rs274","-g","-t","tool.tbl","-v","test.var","job.ngc"],cwd=p,env=dict(os.environ,HOME=tmp),text=True,capture_output=True,timeout=4)
            assert r.returncode==1 and "not in spindle" in r.stderr and "STRAIGHT_" not in r.stdout
            count[tuple(re.findall(r"SET_XY_ROTATION\(([^)]*)",r.stdout)),dict(s.split() for s in (p/"test.var").read_text().splitlines())['5230']]+=1
    print(which,dict(count))
PY
```

```text
base {(('17.0000', '0.0000'), '0.000000'): 8}
head {(('17.0000', '0.0000'), '0.000000'): 8}
check-first {(('17.0000',), '17.000000'): 8}
```

## D · Reguläres Ende und Index des aktiven Systems

Der gleiche Offline-Interpreter führt die acht äußeren Routinen mit
kontrollierten Rückgaben der Messunterprogramme aus. G20 passt hier zur
Einheit des eigenständigen Interpreters. Der Gateway prüft die Übereinstimmung
der Einheiten in `gateway.py:13232ff.` für seine Aufträge. Der Versuch
prüft Verzweigungen und Koordinatenrechnung, keine Tastkontakte oder
tatsächlichen Verfahrwege.

Die ersten drei Spalten sind System, `#3030` und `#3031`. Für G54 gibt
jedes Unterprogramm 33 zurück. Gezählt werden X, Y und R. Für G59.3
steigt der Rückgabewert pro Aufruf um 1. Die Probe prüft dort die
Drehung in `#5390` auf 17° bzw. den vorzeichenrichtigen Winkel bei
einer Differenz von 1 über eine Breite von 7.

```sh
python3 -B - <<'PY'
from pathlib import Path
import math,subprocess,tempfile,os,re
from collections import Counter
for fixture,base,step in [('G54',5220,0),('G59.3',5380,1)]:
    for mode,rotate in [(1,0),(0,0),(0,1)]:
        count=Counter()
        for f in sorted(Path("subroutines/probe_basic").glob("probe_*_edge_angle.ngc")):
            with tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                (p/"test.var").write_text(f"5220 1\n{base+1} -300\n{base+2} -180\n{base+10} 17\n")
                (p/"tool.tbl").write_text("T99 P99 D1\n")
                src=f.read_text().split("M2 (end program)")[0]
                defs="".join(f"o<{name}> sub\n#<_seen>= [#<_seen> + 1]\no<{name}> endsub [33 + {step} * #<_seen>]\n" for name in sorted(set(re.findall(r"o<([^>]+)> call ",src))))
                main=f"""
{fixture} G20 G90
#<_seen>=0
T99 M6
G53 G0 X-250 Y-120
#3014=99 #3015=1 #3016=20 #3017=10 #3021=2 #3023=5 #3024=7
#3030={mode} #3031={rotate}
o<{f.stem}> call
M2
"""
                (p/"job.ngc").write_text(defs+src+main)
                r=subprocess.run(["rs274","-g","-t","tool.tbl","-v","test.var","job.ngc"],cwd=p,env=dict(os.environ,HOME=tmp),text=True,capture_output=True,timeout=4)
                assert not r.returncode,(r.stderr,r.stdout[-500:])
                m=dict(s.split() for s in (p/"test.var").read_text().splitlines())
                out=tuple(float(m[k]) for k in map(str,[base+1,base+2,base+10]))
                sign=-1 if any(v in f.stem for v in ("_minus_", "_back_", "_right_")) else 1
                expected=17 if mode or not rotate else sign*math.degrees(math.atan(step/7))
                assert abs(out[2]-expected) < 1e-6,(f,expected,out)
                count[out if not step else out[2]]+=1
        print(fixture,mode,rotate,dict(count))
PY
```

```text
G54 1 0 {(-300.0, -180.0, 17.0): 8}
G54 0 0 {(-267.0, -147.0, 17.0): 4, (-250.0, -147.0, 17.0): 2, (-267.0, -120.0, 17.0): 2}
G54 0 1 {(-267.0, -147.0, 0.0): 4, (-250.0, -147.0, 0.0): 2, (-267.0, -120.0, 0.0): 2}
G59.3 1 0 {17.0: 8}
G59.3 0 0 {17.0: 8}
G59.3 0 1 {-8.130102: 4, 8.130102: 4}
```

## E · Anzeige gegen die wirklichen Auftragswerte

`angleGrid` und `sectionLine` stammen aus `ProbePanel.vue`.
Das Beispiel setzt gelesene, gespeicherte Einstellungen ohne Ablehnung
und eine bis auf `#3031` passende Buchung voraus. `null` bedeutet
`outcome: "unknown"`. Nach Ansicht und Entwurfsfeld stehen Auto Zero
und Set Rotation. `jobs` zeigt für jede Zelle das gesendete `#3031`,
`matched` zählt vollständig passende Aufträge. Die Ausgabe lässt die
Uhrzeit weg. Der Scan sendet kein `#3031`. Die letzten zwei Zeilen
setzen jeweils einen fachfremden Entwurf.

```sh
cd lcnc-webui/src
node <<'JS'
const part=(name,start,end)=>{const s=require("fs").readFileSync(name+".vue","utf8"),i=s.indexOf(start),j=s.indexOf(end,i+1);if(i<0||j<i)throw Error(name);return s.slice(i,j)}

const src = `
import {computed,ref} from "vue"
import {probeJobVars, actsOnJob} from "./probeJob"
import {probeMachineState,probeSectionLine,valuesSource} from "./probeMachine"
import {PROBE_FALLBACK} from "./probeVars"
const states=ref({}), settingsOpen=ref(false), serverSettingsReady=ref(true)
const confirmedSection=()=>({}), sectionRefusal=()=>null,calAxis=ref(0)
${part("ProbePanel","const angleGrid:","const activeGridOp")}
for(const [view,autoZero,wcoRotation,draft] of [["angle",true,0],["angle",false,1],["angle",true,1],["outside",true,0],["outside",true,0,"scanX0"],["surface",false,0,"edgeWidth"]] as const){
 const held={...PROBE_FALLBACK,autoZero,wcoRotation},form={...held},formNow=ref(form),heldProbe=ref(held),probeView=ref(view)
 if(draft){form[draft]+=42;states.value={[draft]:"draft"}}
 const grid=view==="angle"?angleGrid:[{macro:view==="outside"?"probe_back_left_top_corner":"surface_scan"}]
 const jobs=grid.map(op=>probeJobVars({view,routine:op.macro},held,form))
 for(const value of (draft?[0]:[1,null,0])){
   const keys=Object.fromEntries(Object.entries(jobs[0]).map(([k,v])=>[k,{value:v,outcome:"applied",t:1}]))
   if(view!=="surface") keys["3031"]={value,outcome:value===null?"unknown":"applied",t:1}
   const booking={version:1,keys},status=ref({probe_booking:booking})
   ${part("ProbePanel","const sectionLine =","// ─── Surface map")}
   console.log(view,draft??"-",+autoZero,wcoRotation,"#3031",value,"jobs",jobs.map(j=>j["3031"]).join(""),"matched",jobs.filter(j=>probeMachineState(j,"saved",booking).kind==="machine").length,"line",sectionLine.value.text.split(" · ").slice(0,2).join(" · "))
 }
}
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},format:"cjs",platform:"node",bundle:true,packages:"external",write:false,define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
angle - 1 0 #3031 1 jobs 000000000 matched 0 line Saved · on the machine
angle - 1 0 #3031 null jobs 000000000 matched 0 line Saved · on the machine
angle - 1 0 #3031 0 jobs 000000000 matched 9 line Saved · on the machine
angle - 0 1 #3031 1 jobs 000000000 matched 0 line Saved · on the machine
angle - 0 1 #3031 null jobs 000000000 matched 0 line Saved · on the machine
angle - 0 1 #3031 0 jobs 000000000 matched 9 line Saved · on the machine
angle - 1 1 #3031 1 jobs 111101111 matched 8 line Saved · on the machine
angle - 1 1 #3031 null jobs 111101111 matched 0 line Saved · on the machine
angle - 1 1 #3031 0 jobs 111101111 matched 1 line Saved · on the machine
outside - 1 0 #3031 1 jobs 0 matched 0 line Saved · the next probe writes it
outside - 1 0 #3031 null jobs 0 matched 0 line Saved · machine value unknown
outside - 1 0 #3031 0 jobs 0 matched 1 line Saved · on the machine
outside scanX0 1 0 #3031 0 jobs 0 matched 1 line Not saved yet · on the machine
surface edgeWidth 0 0 #3031 0 jobs  matched 1 line Not saved yet · on the machine
```

## Testauswahl

- Vitest mit `--configLoader runner --no-cache --maxWorkers 2` in
  `lcnc-webui` für `g30Form`, `probeJob`, `probeMachine`, `probePanelJobs`,
  `probeRoutines`, `probeFields`, `probeVarFiles`, `confirmedCallers`,
  `sectionSave.random`, `settingsWording`, `toolsetter*.test.ts` und
  `useNumberKeypad`. 121 Tests in 14 Dateien bestanden.
- Gateway mit Fake-Binding und temporärem HOME für `test_g30`,
  `test_cal_routines`, `test_toolsetter_routine_map`, `test_toolsetter_rules`,
  `test_toolsetter_sync`, `test_toolsetter_basis`. 120 Tests und 70 Subtests
  bestanden.
- `scripts/test_native_stage.py -k 'the_procedure_cases or the_g54_judge'`.
  Beide Tests bestanden. Kein eigener nativer Lauf oder Browserlauf.
