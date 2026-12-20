# R722 · Gegenproben am 20. Dezember 2026

## Replay an 3f73fbb7

Aus `/home/cnc/lcnc-suite-hold`. 282 bestanden im ersten Lauf.
Der lokale Socket in `test_a_listening_port_is_seen` war in der
Sandbox gesperrt. Einzeln mit erlaubtem Socket bestand auch dieser
Test. `git diff --check 5aeaa391..3f73fbb7` war sauber.

```bash
/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python3 -I -B -m pytest \
  -p no:cacheprovider -o addopts= -q --tb=short \
  scripts/test_select/test_{http_paths,replay,firefox,selector}.py
```

Im vorliegenden `mg-joint3.json` an `5aeaa391` sind nur
`browser-replay` und `coverage` rot. Aus
`~/claude-work/joint/rp-{old,fixed}/replay.json` kommen 5 bzw. 0
Befunde. Das grüne Replay nennt 2 über späte Lesezugriffe und
19 über Beacon-Marken gedeckte Kontakte. Ab `3cca3022` ändert
sich nur der Beschreibungstext in `rules.py`.

In der folgenden Probe steht die Anfrage in der Datei nach der
Marke, ihr Zeitstempel liegt absichtlich davor. Regulär deckt nur
`close` die GET einmal. Bei `two` bleibt ein Befund. POST,
Navigation und andere Seite werden abgewiesen. Auch der künstliche
Leerstring in beiden Feldern ergibt aktuell Deckung.

```bash
/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python3 -I -B - <<'PY'
import runpy
from tempfile import TemporaryDirectory
from pathlib import Path
D=runpy.run_path('scripts/test_select/test_http_paths.py')
for name,pg,nav,method,n in [
    ("close","0.p1",None,"GET",1),("two","0.p1",None,"GET",2),
    ("post","0.p1",None,"POST",1),("reload","0.p1","reload","GET",1),
    ("goto","0.p1","goto","GET",1),("false-page","0.p2",None,"GET",1),
    ("blank","",None,"GET",1)]:
    path='/static/font.woff'
    q=D["Rec"]().pageclosing(5,[],page=("0.p1" if pg else pg),nav=nav)
    q.req('1',path,page=pg,method=method,t=2)
    for i in range(n):
        q.contact(path,None,method=method)
    with TemporaryDirectory() as td:
        r=q.judge(Path(td))
    print(name,r["idless_covered_by_closing_requests"],len(r["findings"]))
PY
```

## Run-Playhead an f12e9650

Aus `/home/cnc/lcnc-suite-runbar/lcnc-webui`. 130/130 bestanden.
`git diff --check 72aa56be..f12e9650` war sauber.
Während des Reviews änderte sich der Worktree. Zum Abschluss liefen
die vier Testdateien und die Gegenproben einschließlich der lokalen
Aufzeichnungen noch einmal in einem temporären `git archive` von
`f12e9650` mit denselben Abhängigkeiten. Alle Ergebnisse stimmen überein.

```bash
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers=1 \
  src/viewer/runDisplay.test.ts src/viewer/runWatcher.test.ts \
  src/viewer/scrubTrack.test.ts src/trackHighlight.test.ts
```

### Was die zusätzliche Probe misst

Das Skript bündelt die Module im Speicher. Es ersetzt den Transport
und gibt Uhr und Timer vor. Die Startlogik, der Watcher, die Projektion,
der Verbindungswechsel im Statusspeicher und `resolveCurrentLine`
laufen aus dem geprüften Kopf. Die synthetische Datei endet mit M2
auf Zeile 100. Die letzte Bewegung trägt Zeile 99. Jede Eingabe
erhält einen eigenen Vue-Takt. Die Ausgabe nennt Millisekunden,
`runCum`, `runOffPath`, die aufgelöste Zeile und `atEnd`.

| Fall | Beobachtung |
|---|---|
| cross-time / cross-distance | Am stehenden Start cum 10 bzw. 100 trotz Obergrenze 1 bzw. 10. Beides Zeile 100. |
| rescue | Kein Anhang, offPath, aufgelöste Zeile 99 aus dem Hinweis. |
| still | Ohne Bewegung erst cum 0,9 und Zeile 2, nach 33 ms cum 2,4 und Zeile 100. |
| timer-close | Bei 20 ms geschlossen. Bei 1012 ms entsteht aus dem alten Bild Zeile 100. |
| new-link / late | Nach dem Wiederverbinden noch offPath. Dieselbe Pose beim späten Einstieg ergibt Zeile 100. |
| steady / gap | Eine weitere Standmeldung vor der Bewegung hält den Start begrenzt. Fehlt sie, reichen 0,1 nach 30 s für Zeile 99. |
| slow-30 / slow-15 | Derselbe Weg unter Abtastung alle 33 bzw. 66 ms. Am Schluss offPath gegenüber cum 4,6. |
| noise | Pendeln zwischen 100 und 100,009 öffnet auf der Wegbahn bis zum Ende. |
| A-time / A-dist | Reine A-Drehung bleibt in beiden Fällen bis zum Schluss offPath. |
| X-time / X-dist | Derselbe Zahlenverlauf auf X erreicht jeweils Zeile 100. |
| first-idle-sent | Schon das erste Idle trägt die neue ID als sent. Bei 1012 ms Vollscan zum Ende. |

### Vorhandene Läufe als Positivkontrolle

Ohne `R722_TRACES` sind alle Fälle synthetisch. Der optionale letzte
Teil liest die lokalen Aufzeichnungen ab der zweiten Veröffentlichung
wie in R721. Er nimmt pro Lauf **ein Idle an der ersten Pose, einen
passenden neuen Startdatensatz, AUTO und die Startzeile 0** an. Die
alten Aufzeichnungen enthalten diese Kante nicht vollständig.
Dreiachsdaten, ABC der Bahn null, gespeicherte WCS-Epoche, keine
externe Live-Tabelle, alle Punktzeilen im Modell freigegeben. Gezählt
werden die **getroffenen Segmentzeilen**. `back` zählt Rückgänge um
mehr als zwei Zeilen zwischen Anhängen. `early` zählt Zeilen ab 229
vor den letzten fünf Prozent der Bilder. Damit prüft die Rechnung die
Position, weder die tatsächliche Anzeige im Browser noch die Ankunft des
Laufdatensatzes.

| Lauf | Bilder | back | early | ohne Anhang | erste drei Treffer bzw. Leerbilder |
|---|---:|---:|---:|---:|---|
| 3 | 843 | 0 | 0 | 31 | 19, 19, 19 |
| 4 | 889 | 0 | 0 | 40 | 19, 19, 19 |
| 5 | 867 | 0 | 0 | 35 | 19, 19, 19 |
| 6 | 885 | 0 | 0 | 62 | leer, leer, leer |

```bash
R722_TRACES=1 node <<'JS'
const {effectScope,nextTick}=require("vue")
const fs=require("node:fs")
const contents='import "../testGlobals";\n'+fs.readFileSync("src/viewer/runDisplay.ts","utf8")
 .replace(/^import .* from "..\/lcncWs";/m,`
 import {status,runBasis} from "../ws/statusStore"
 export const viewerGcode=shallowRef(null)
 const viewerInit=ref({axes:["X","Y","Z","A"]}),gcodeContent=ref(Array(99).fill("").join("\\n")+"\\nM2"),emitTelemetry=()=>{}
 export {runLineState,runPlayhead,status,runBasis}
 export {resetOnClose,noteConnectionEdge} from "../ws/statusStore"
 export {buildLineIndex} from "./lineIndex"
 export {resolveCurrentLine} from "../trackHighlight"
 export {mainLinesTrusted} from "./scrubTrack"
`)
const code=require("esbuild").buildSync({
 stdin:{contents,resolveDir:process.cwd()+"/src/viewer",loader:"ts"},
 define:{"import.meta.hot":"false"},write:false,bundle:true,format:"cjs",platform:"node",external:["vue"]}).outputFiles[0].text
const m={exports:{}}
let now=0, timer
new Function("module","exports","require","performance","setTimeout","clearTimeout",code)(
 m,m.exports,require,{now:()=>now},f=>{timer=f;return 1},()=>{timer=null})
const d=m.exports
const rb={runId:2,programId:"p",state:"sent",startLine:0}
async function probe(name,xs,cum,frames,timeBased=true,rot=false) {
 const scope=effectScope()
 const count=xs.length,lines=xs.map((_,i)=>i===0?0:i===count-1?99:i)
 const track={count,lines,cum,timeBased,lineIndex:d.buildLineIndex(lines,cum),
  lineOk:new Uint8Array(count).fill(1),pos:xs.flatMap(x=>[rot?0:x,0,0]),abc:xs.flatMap(x=>[rot?x:0,0,0])}
 d.status.value=d.runBasis.value=d.runLineState.value=d.viewerGcode.value=null
 d.runPlayhead.value=d.runCum.value=null
 now=0
 scope.run(d.useRunDisplay)
 d.viewerGcode.value={scrubTrack:track,programId:"p"}
 await nextTick()
 const result=[]
 for (const [t,x,record,ml=0,state=2] of frames) {
  now=t
  if(x==="close"){d.resetOnClose();continue}
  if(x==="open"){d.noteConnectionEdge();continue}
  if(x==="timer"){timer?.()}else{
   d.runBasis.value=record
   d.status.value={data:{interp_state:state,task_mode:2,motion_line:ml,
    joint_pos:rot?[0,0,0,x]:[x,0,0,0],tool_offset:[0,0,0]}}
  }
  await nextTick()
  const line=d.resolveCurrentLine({rls:d.runLineState.value,running:true,motionLine:ml,linesUntrusted:false,
    trustedLines:d.mainLinesTrusted(track)})
  if(state===2) result.push([t,d.runCum.value,d.runOffPath.value,line,d.runLineState.value?.atEnd||false])
 }
 scope.stop()
 console.log(name,JSON.stringify(result.length>5?result.slice(-2):result))
}
;(async()=>{
 const idle=[0,100,null,0,1], start=[10,100,rb]
 await probe("cross-time",[0,5,100],[0,.5,10],[idle,start])
 await probe("cross-distance",[0,5,100],[0,5,100],[idle,start],false)
 await probe("rescue",[0,50,100],[0,5,10],[idle,[10,100,rb,99]])
 await probe("still",[0,1,2,0,5],[0,.6,.9,1.4,2.4],[[0,5,null,0,1],[10,5,rb],[43,5,rb]])
 await probe("timer-close",[0,50,100],[0,5,10],[idle,[10,100,null],[20,"close"],[1012,"timer"]])
 await probe("new-link",[0,50,100],[0,5,10],[idle,start,[20,"close"],[2000,"open"],[2100,100,rb]])
 await probe("late",[0,50,100],[0,5,10],[[2100,100,rb]])
 await probe("steady",[0,50,100],[0,5,10],[idle,start,[29977,100,rb],[30010,99.9,rb]])
 await probe("gap",[0,50,100],[0,5,10],[idle,start,[30010,99.9,rb]])
 const pts=Array.from({length:21},(_,k)=>5*k), seconds=pts.map(v=>v/10)
 const slow=Array.from({length:6001},(_,i)=>[10+i*33,100-i*.009,rb])
 await probe("slow-30",pts,seconds,[idle,...slow])
 await probe("slow-15",pts,seconds,[idle,...slow.filter((_,i)=>!(i%2))])
 const noise=Array.from({length:11201},(_,i)=>[10+i*33,100+(i%2)*.009,rb])
 await probe("noise",pts,pts,[idle,...noise],false)
 const motion=[[0,-12,null,0,1],[10,-12,rb],[510,40,rb],[1020,95,rb],[2030,100,rb]]
 for (const rot of [true,false]) {
  await probe(rot?"A-time":"X-time",pts,pts.map(v=>v/60),motion,true,rot)
  await probe(rot?"A-dist":"X-dist",pts,pts,motion,false,rot)
 }
 await probe("first-idle-sent",[0,50,100],[0,5,10],[[0,100,rb,0,1],start,[1012,"timer"]])
 if(!process.env.R722_TRACES) return

 for(const run of [3,4,5,6]) {
  const {rows,tracks}=JSON.parse(fs.readFileSync(process.env.HOME+'/claude-work/runbar/op'+run+'-obs.json'))
  const scope=effectScope()
  d.status.value=d.runBasis.value=d.viewerGcode.value=d.runLineState.value=d.runPlayhead.value=d.runCum.value=null
  scope.run(d.useRunDisplay)
  const rr=rows.filter(r=>r.at>=tracks[1].at)
  const first=rr[0]
  for (const t of tracks) {
   t.abc=new Float32Array(t.count*3)
   t.lineIndex=d.buildLineIndex(t.lines,t.cum)
   t.lineOk=new Uint8Array(t.count).fill(1)
  }
  let cur=null
  let prev=null,back=0,early=0,off=0,firsts=[]
  for (const [i,r] of rr.entries()){
   now=r.at-first.at
   const t=tracks.filter(t=>t.at<=r.at).at(-1)
   if (cur!==t) {
     d.viewerGcode.value={programId:"p",scrubTrack:t,toolBasis:first.tool,lines_untrusted:!!r.lu}
     cur=t
     await nextTick()
   }
   const data={task_mode:2,joint_pos:r.jp,tool_offset:r.tool,g5x_offset:r.g5x,motion_line:r.ml}
   if (i===0) {
    d.status.value={data:{...data,interp_state:1}}
    await nextTick()
    d.runBasis.value=rb
   }
   d.status.value={data:{...data,interp_state:2}}
   await nextTick()
   const j=d.runPlayhead.value?.index
   const a=j==null?null:t.lines[j]
   if(a==null)off++
   if(a!=null && prev!=null && prev-a>2) back++
   if(a!=null)prev=a
   if(i<rr.length*.95&&a>=229) early++
   if(i<3)firsts.push(a)
  }
  console.log(run,{n:rr.length,back,early,off,firsts})
  scope.stop()
 }
})()
JS
```

## Lokaler Abnahmerichter vor dem LAN-Lauf

Der erste Aufruf meldet PASS, der zweite FAIL. Beide enden mit Code 0.
In `acc-one.sh` werden die Rückgaben des Fahrers und des Beobachters
nur ausgegeben. Die letzte Pipe endet bei `head`.

```bash
printf '%s\n' '{"rows":[],"errs":["test"]}' | python3 ~/claude-work/runbar/accjudge.py /dev/stdin
echo "$?"
printf '%s\n' '{"rows":[{"lab":"99 / 100 (99 %)","at":0},{"lab":"1 / 100 (1 %)","at":1000}]}' \
  | python3 ~/claude-work/runbar/accjudge.py /dev/stdin
echo "$?"
```
