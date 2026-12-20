# R723 · Run-Playhead A und Abnahme · Codex · 20. Dezember 2026

Nur lokal, ohne Gateway, Browser, LAN-Sim oder Maschine. Die Aufnahmen bleiben
in `~/claude-work/runbar`. Alle Änderungen an Zeilen erfolgen im Speicher.

## A · Vitest und Wiedergabe

Arbeitsverzeichnis `~/lcnc-suite-runa/lcnc-webui`, Stand `e730f29a`.
Die vier Dateien bestanden an `2c73e046` und `e730f29a` mit je 107/107.

```sh
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers=1 \
  src/viewer/runDisplay.test.ts src/viewer/runWatcher.test.ts \
  src/viewer/scrubTrack.test.ts src/trackHighlight.test.ts
```

Rotprobe in einer temporären Kopie von `2c73e046`, dieselben neun
`runDisplay`-Tests mit jeweils ausgetauschtem `runDisplay.ts` aus
`git show`. An `72aa56be` scheitern fünf, an `5a7ab512` einer, an
`2c73e046` keiner. Der Nachtrag ändert ausschließlich die Testdatei.

### MT-I182 · Ausfall im laufenden Zustand

Dieselbe Bahn, durchgehend laufender Interpreter, je Status ein Vue-Tick.
Leer bedeutet hier, dass die jeweilige Referenz null ist.

| Gelenke | Live-Offset | Index | runCum | runLineState.line |
|---|---|---:|---:|---:|
| gültig | gültig | 2 | 15 | 2 |
| null | null | 2 | 15 | 2 |
| gültig | null | leer | leer | leer |
| gültig | gültig | 2 | 15 | 2 |
| null | zwei Werte | 2 | 15 | 2 |
| gültig | zwei Werte | leer | leer | leer |
| gültig | gültig | 2 | 15 | 2 |

### Wiedergabe · Vergleich je Bild

Echte `useRunDisplay` mit ersetzter Statusquelle und Uhr, XYZ, Basis null,
Punktzeilen zugelassen, jeweils die zuletzt veröffentlichte Bahn samt
gespeicherten Epochen. Vergleich gegen `replayA-opN.json` über Zeitpunkt,
Zeile des angehängten Segments und `runOffPath`. Für den Rückschritt bleibt
die letzte bekannte Zeile auch über Lücken erhalten. Keine Idle-Kante in
diesen Daten, keine Rekonstruktion des sichtbaren Textes.

| Kopf | Lauf | Bilder | Abweichungen zu A | vorn 229 | ohne Anhang | Rückschritte > 2 |
|---|---:|---:|---:|---:|---:|---|
| e730f29a | 3 | 843 | 0 | 6 | 31 | 229 → 19 |
| e730f29a | 4 | 891 | 0 | 7 | 40 | 229 → 19 |
| e730f29a | 5 | 867 | 0 | 5 | 35 | 229 → 19 |
| e730f29a | 6 | 885 | 0 | 0 | 62 | keine |
| 72aa56be | 6 | 885 | 823 | 0 | 798 | 229 → 19 |

Für Lauf 4 liegen die sieben ersten Zeitpunkte relativ zum ersten Bild
bei 0, 37, 26612, 26658, 26679, 26725 und 26758 ms. Dazwischen bei
1512 ms wechselt die veröffentlichte Bahn. Die fünf 229-Bilder der
neuen Bahn überspannen 146 ms. Über die Lücke ist die Anzeige unbekannt.

```sh
BASE="$(git show 72aa56be:lcnc-webui/src/viewer/runDisplay.ts)" \
HEAD_A="$(git show e730f29a:lcnc-webui/src/viewer/runDisplay.ts)" node <<'JS'
const fs=require('node:fs')
const {effectScope,nextTick}=require('vue')
const load=name=>JSON.parse(fs.readFileSync(process.env.HOME+'/claude-work/runbar/'+name+'.json'))
let now=0
function display(head) {
 const src=head==='e730f29a'?process.env.HEAD_A:process.env.BASE
 const contents=src.replace(/^import .* from "..\/lcncWs";/m,`
   export const status=shallowRef(null),viewerGcode=shallowRef(null)
   const viewerInit=ref({axes:['X','Y','Z']}), gcodeContent=ref(null),emitTelemetry=()=>{}
   export {runPlayhead,runLineState,subExecState}
   export {buildLineIndex} from "./lineIndex"
 `)
 const code=require("esbuild").buildSync({
  stdin:{contents,resolveDir:process.cwd()+"/src/viewer",loader:"ts"},
  write:false,bundle:true,format:"cjs",platform:"node",external:["vue"]
 }).outputFiles[0].text
 const m={exports:{}}
 new Function("module","exports","require","performance",code)(m,m.exports,require,{now:()=>now})
 return m.exports
}
function track(d,t) {
 return {...t,abc:new Float32Array(t.count*3),lineOk:new Uint8Array(t.count).fill(1),
   lineIndex:d.buildLineIndex(t.lines,t.cum)}
}
async function replay(n,head) {
 const d=display(head), scope=effectScope()
 const {rows,tracks}=load('op'+n+'-obs'), ref=load('replayA-op'+n)
 const list=tracks.map(t=>track(d,t))
 scope.run(d.useRunDisplay)
 let prev=null,off=0,diff=0,falls=[],initial=0,park=true
 for(const [i,r] of rows.entries()) {
  const t=list.filter(t=>t.at<=r.at).at(-1)
  if(d.viewerGcode.value?.scrubTrack!==t) {
   d.viewerGcode.value={scrubTrack:t,toolBasis:[0,0,0],lines_untrusted:!!r.lu}
   await nextTick()
  }
  now=r.at
  d.status.value={data:{interp_state:2,task_mode:2,joint_pos:r.jp,tool_offset:r.tool,
                           g5x_offset:r.g5x,motion_line:r.ml}}
  await nextTick()
  const idx=d.runPlayhead.value?.index
  const ph=idx==null?null:t.lines[idx]
  if(ref[i].at!==r.at||ref[i].ph!==ph||ref[i].off!==d.runOffPath.value)diff++
  if(park && ph===229)initial++
  else park=false
  if(ph==null){off++;continue}
  if(prev!=null && prev-ph>2)falls.push([prev,ph])
  prev=ph
 }
 console.log(head,n,{rows:rows.length,diff,initial,off,falls})
 scope.stop()
}
async function missing(){
 const d=display('e730f29a'), scope=effectScope()
 const t=track(d,{count:3,pos:[0,0,0,10,0,0,20,0,0],lines:[0,1,2],cum:[0,10,20]})
 scope.run(d.useRunDisplay)
 d.viewerGcode.value={scrubTrack:t,toolBasis:[0,0,50]}
 await nextTick()
 const jp=[15,0,50], live=[0,0,50]
 for(const [joint_pos,tool_offset] of [[jp,live],[null,null],[jp,null],[jp,live],[null,[0,0]],[jp,[0,0]],[jp,live]]) {
  d.status.value={data:{interp_state:2,joint_pos,tool_offset}}
  await nextTick()
  console.log(joint_pos?.length,tool_offset?.length,'=>',d.runPlayhead.value?.index,d.runCum.value,d.runLineState.value?.line)
 }
 scope.stop()
}
;(async()=>{
 await missing()
 for(const n of [3,4,5,6])await replay(n,'e730f29a')
 await replay(6,'72aa56be')
})()
JS
```

## Richter · Aufnahme und Gegenproben

`accjudge.py` mit SHA-256
`ee355b7676efd8d1391817beea59b98a7a1f3200d0a740c81cd16eb4fb4b7428`.
Eingabe über stdin. `acc-a` stammt vom gemeinsamen Stand `f12e9650`.

| Fall | Exit | Ergebnis |
|---|---:|---|
| leer mit Fehler | 2 | INVALID |
| synthetische Kontrolle | 0 | PASS |
| op3 / op4 / op5 / op6 | je 1 | FAIL, 3 / 3 / 3 / 8 Verstöße, Ende jeweils unbelegt |
| acc-a unverändert | 0 | PASS, 822 AUTO-Bilder |
| acc-a-frozen, Anzeige und Anhang bei jedem Treffer bis auf den Schluss auf den ersten Treffer gesetzt | 0 | PASS, 19 → 229 |
| acc-a-no-mode / acc-a-wrong-program | je 0 | PASS |
| end-hold, 40 Kopien des letzten laufenden Bildes im Abstand 33 ms, spätere Idle-Zeiten entsprechend verschoben | 1 | FAIL, frühes Ende |
| no-mode / wrong-program / no-idle-before / no-state-end | je 0 | PASS |
| no-playhead / last-label-lost / frozen / 100-of-201 | je 0 | PASS |
| bad-alone / bad-after-longer-good | 1 / 0 | FAIL mit zwei Verstößen / PASS |

```sh
python3 -I -B - <<'PY'
import json, subprocess, sys
from pathlib import Path
root=Path.home()/'claude-work/runbar'
def check(name,rows,errs=None):
    d={'rows':rows,'errs':errs or []}
    p=subprocess.run([sys.executable,'-I',str(root/'accjudge.py'),'/dev/stdin'],
        input=json.dumps(d),text=True,capture_output=True)
    print(name, p.returncode, next((s for s in p.stdout.splitlines() if s.startswith('VERDICT')), 'crash')[:88])
def trial(n=200):
    a=[{'idle':True,'is':1,'tm':2,'at':0}]
    for i in range(n):
        line=1+int(98*i/(n-1))
        a.append({'at':(i+1)*33,'is':2,'tm':2,'pid':'p','rb':{'pid':'p','id':1,'st':'sent'},
                  'lab':f'{line} / 100 ({line} %)','phLine':line})
    return a+[{'idle':True,'is':1,'tm':2,'at':(n+1)*33}]
check('empty',[],['error'])
a=trial()
check('control',a)
check('no-mode',[dict(r,tm=None) for r in a])
check('wrong-program',[dict(r,pid='q') for r in a])
check('no-idle-before',a[1:])
check('no-state-end',a[:-1]+[dict(a[-1],is_missing=True,**{'is':None})])
check('no-playhead',[dict(r,phLine=None) for r in a])
check('last-label-lost',a[:-2]+[dict(a[-2],lab=None),a[-1]])
check('frozen',[a[0]]+[dict(r,lab='1 / 100 (1 %)',phLine=1) for r in a[1:-2]]+a[-2:])
b=trial(201)
for r in b[25:126]: r['lab']=None
check('100-of-201',b)
c=trial(150)
for r in c:r['at']+=8000
c[3]['lab']='99 / 100 (99 %)'
check('bad-alone',c)
check('bad-after-longer-good',a+c)
for name in ('op3','op4','op5','op6','acc-a'):
    d=json.loads((root/(name+'-obs.json')).read_text())
    check(name,d['rows'],d.get('errs'))
real=d['rows']
indices=[i for i,r in enumerate(real) if r.get('tm')==2 and not r.get('idle')]
first=next(real[i] for i in indices if real[i].get('phLine') and real[i].get('lab'))
print("AUTO n, first attached, last",len(indices),first['lab'],real[indices[-1]]['lab'])
mut=real.copy()
for i in indices[:-1]:
    if real[i].get('phLine') is not None:
        mut[i]=dict(real[i],**{k:first[k] for k in ('lab','phLine','phIdx','rls','runCum')})
check('acc-a-frozen',mut)
check('acc-a-no-mode',[dict(r,tm=None) if r.get('tm')==2 else r for r in real])
check('acc-a-wrong-program',[dict(r,pid='other') if r.get('tm')==2 else r for r in real])
tail=next(i for i in range(len(real)-1,-1,-1) if not real[i].get('idle'))
assert tail+1<len(real)
check('end-hold',real[:tail+1]+[dict(real[tail],at=real[tail]['at']+33*j) for j in range(1,41)]
      +[dict(r,at=r['at']+1320) for r in real[tail+1:]])
PY
```
