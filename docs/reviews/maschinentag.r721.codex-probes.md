# R721 · Gegenproben vom 20. Dezember 2026

## Gemeinsamer Kopf

`/home/cnc/lcnc-suite-hold` stand auf `5aeaa391`. Der Diff ab
`2988e077` umfasst zwei CSS-Regeln und den neuen Test.
`git diff --check 72aa56be..5aeaa391` war sauber. Die [206 gezielten
Tests aus R720](maschinentag.r720.codex-probes.md) liefen am Kopf
erneut grün. Die Browserläufe habe ich nachgelesen. In
`~/claude-work/joint/mutant3.log` scheitert der Vergleich der
Hintergründe in Z. 284, nachdem die Prüfung auf `:active` bestanden hat.
`specs3.log` meldet 13/13.

Der lokale Vue-Compiler liefert aus `lcnc-webui` diese Reihenfolge
(auf die drei Selektoren gekürzt).

```css
.b[data-v-probe]:active:not(:disabled):where(:not(.holding))
.b.tab-main.selected[data-v-probe]
.b.tab-sub.selected[data-v-probe]
```

```bash
node <<'JS'
const {parse,compileStyle}=require("@vue/compiler-sfc")
const x=parse(require("node:fs").readFileSync("src/Btn.vue","utf8")).descriptor.styles[0]
const out=compileStyle({source:x.content,scoped:true,filename:"Btn.vue",id:"data-v-probe"})
console.log(out.errors, out.code.split("\n").filter(l=>l.includes("active:") || l.includes("selected[")))
JS
```

## Speeds v4 · Rapid

Für 25 bis 100 in 25er-Schritten ergeben Z. 90–98 die folgenden
Entwürfe. In der mittleren Spalte gilt der Ausgangswert der Zeile.

| Start | −3 | −2 | −1 | 0 | +1 | +2 | +3 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 10 | 10 | 10 | 10 | 10 | 25 | 50 | 75 |
| 90 | 25 | 50 | 75 | 90 | 100 | 100 | 100 |
| 110 | 50 | 75 | 100 | 110 | 110 | 110 | 110 |

## Run-Playhead v2 · Vue und Watcher

Die folgenden Proben bündeln die Module nur im Speicher. In
`useRunDisplay` ersetzt ein Stub den Transport wie in
`runDisplay.test.ts`. Pro Beispiel ein eigener Scope und zwei getrennte
Vue-Takte für Idle und Running. `live` tauscht die beiden Aufrufe aus
Plan A aus. `seed` setzt für die erste Projektion nach dem Track-Reset
`lastCum = 0`. Damit ist die gesehene Startkante mit bekannter
Startzeile 0 für die Gegenprobe vorausgesetzt. Die Probe testet die
Wirkung dieser Vorgabe, keine Erkennung der Kante.

Der Schnitt hat 20 Einerschritte in X. Ein Bruch trennt ihn vom
Fuß des Rückzugs bei X = 5. Kein Hinweis für A. Die Zahlen sind
Zeilen des getroffenen Segments. Bei fehlendem Offset bleibt die
synthetische physische Pose wie bei wirksamer Länge 50.

| Variante | Basis | Live-Z | X 10,5 | X 5 | X 18,5 | X 5,5 |
|---|---:|---:|---:|---:|---:|---:|
| Stand | 0 | 50 | 21 | 21 | off | 21 |
| Stand | 50 | 0 | off | off | off | off |
| Live | 0 | 50 | 11 | 5 | 19 | 6 |
| Live | 50 | 0 | 11 | 5 | 19 | 6 |
| Live | 50 | 50 | 11 | 5 | 19 | 6 |
| Stand | 50 | fehlt | 11 | 5 | 19 | 6 |
| Live gemäß v2 | 50 | fehlt | 21 | 21 | off | 21 |
| Live mit Startfenster | 0 | 50 | 4 | 4 | 19 | 4 |

Für B startet die Pose am Ende des Rückzugs über dem Start-XY.
Jedes Segment dauert eine Sekunde. Ohne Saat melden alle vier Fälle
`atEnd`. Mit Saat ergibt sich folgendes Bild.

| Segmente | Z am Ende | Hinweis | Ergebnis | Grund |
|---:|---:|---:|---|---|
| 20 | 50 | 0 | Ende | Fenster verfehlt, Vollscan trifft |
| 20 | 5 | 0 | Zeile 1 | Fenster trifft |
| 20 | 5 | 20 | Ende | Hinweis gewinnt mit kleinerem Rest |
| 3 | 5 | 0 | Ende | Rückzug liegt im Fenster |

## Vergleich mit vorhandenen Aufzeichnungen

Mit `R721_TRACES=1` liest der zweite Teil die lokalen Aufzeichnungen
3–6. Ausgewertet ist jeweils das erste beobachtete Bild ab der zweiten
Track-Veröffentlichung. Das lässt in Lauf 4 die MDI-Vorbereitung vor dem
Laden aus. In allen vier Bildern gilt `motion_line = 0`. Für die
Dreiachsdaten verwende ich die ersten sechs Gelenkwerte wie bei der
Identitätsabbildung, ABC der Bahn null und die gespeicherte WCS-Epoche
ohne externe Live-Tabelle. Die Dateien enthalten keine vollständigen
Verbindungs- und Idle-Verläufe. Die Rechnung vergleicht die beiden
Anfangsprojektionen bei gültigem Live-Offset.

| Lauf | beobachteter Start | Fenster-d² | ohne Saat | mit Saat |
|---|---:|---:|---|---|
| 3 | 99 % | 2,56 | 229 | 19 |
| 4 | 99 % | 2,56 | 229 | 19 |
| 5 | 99 % | 2,56 | 229 | 19 |
| 6 | 0 % | 57831,25 | offPath | offPath |

Über alle beobachteten Bilder von Lauf 6 lief der echte Watcher mit
Live-Offset und Trackwechseln. Von 824 Bildern mit `motion_line`
19–229 war eines offPath. 41 der übrigen hatten eine abweichende
Segmentzeile, keines eine Abweichung über drei Zeilen. Das ist ein
Vergleich mit dem Steuerungshinweis. Ob eine Abweichung ein Fehler ist,
entscheidet er für sich allein nicht.

Aus `lcnc-webui` ausführen. Ohne die Umgebungsvariable laufen allein
die synthetischen Fälle.

```bash
R721_TRACES=1 node <<'JS'
const fs=require("node:fs"), {effectScope,nextTick}=require("vue")
function build(live,seed) {
 let src=fs.readFileSync("src/viewer/runDisplay.ts","utf8")
 src=src.replace(/^import .* from "..\/lcncWs";/m,`
 export const status=shallowRef(null),viewerGcode=shallowRef(null)
 const viewerInit=ref({axes:["X","Y","Z"]}),gcodeContent=ref(null),emitTelemetry=()=>{}
 `)
 if(live) src=src.replaceAll("wcsOf(d)", "({...wcsOf(d),tool:d.tool_offset??[]})")
 if(seed) {
  const watcher=fs.readFileSync("src/viewer/runWatcher.ts","utf8")
  src=src.replace(/^import .* from ".\/runWatcher";/m,watcher
    .replace("export function createRunWatcher", "function createRunWatcher")
    .replace(/import type .* from ".\/partFrame";/,"")
    .replace("if (!window) window = computeWindow(t);","if (!window) { window = computeWindow(t); lastCum = 0; }"))
 }
 src+='\nexport {runLineState,runPlayhead,createRunWatcher,epochTermsFor,lineRange}; export {buildLineIndex} from "./lineIndex"; export {projectOntoTrack} from "./scrubTrack";'
 const code=require("esbuild").buildSync({stdin:{contents:src,resolveDir:process.cwd()+"/src/viewer",loader:"ts"},write:false,bundle:true,format:"cjs",platform:"node",external:["vue"]}).outputFiles[0].text
 const m={exports:{}}
 new Function("module","exports","require",code)(m,m.exports,require)
 return m.exports
}
async function test(d,pts,lines,pose,tool,basis,hint=0) {
 const scope=effectScope(),n=pts.length,cum=pts.map((_,i)=>i)
 const track={count:n,pos:pts.flat(),abc:new Float32Array(3*n),timeBased:true,cum,lines,lineIndex:d.buildLineIndex(lines,cum)}
 if(n===23){track.brk=[];track.brk[21]=1}
 d.status.value=null
 scope.run(d.useRunDisplay)
 d.viewerGcode.value={scrubTrack:track,toolBasis:[0,0,basis]}
 d.status.value={data:{interp_state:1}}
 await nextTick()
 d.status.value={data:{interp_state:2,joint_pos:pose,tool_offset:tool,motion_line:hint}}
 await nextTick()
 const i=d.runPlayhead.value?.index
 const result=d.runOffPath.value?"off":d.runLineState.value?.atEnd?"end":lines[i]
 scope.stop()
 return result
}
;(async()=>{
 const cut=[...Array.from({length:21},(_,i)=>[i,0,0]),[5,0,0],[5,0,100]]
 const lines=cut.map((_,i)=>i===21?0:i===22?21:i)
 for(const [live,seed] of [[false,false],[true,false],[true,true]]) {
  const d=build(live,seed)
  for(const [basis,tool] of [[0,[0,0,50]],[50,[0,0,0]],[50,[0,0,50]],[50,null]]){
   const row=[]
   for (const x of [10.5,5,18.5,5.5]) row.push(await test(d,cut,lines,[x,0,tool?.[2]??50],tool,basis))
   console.log({live,seed,basis,tool,row})
  }
  const row=[]
  for(const [n,z,hint] of [[20,50,0],[20,5,0],[20,5,20],[3,5,0]]){
   const p=Array.from({length:n+1},(_,i)=>[i===n?0:Math.min(i,n-1-i),0,i===n?z:0])
   row.push(await test(d,p,p.map((_,i)=>i),[0,0,z],[0,0,0],0,hint))
  }
  console.log("B",row)
 }

if (!process.env.R721_TRACES) return
const plain=build(true,false),seeded=build(true,true)
for (const run of [3,4,5,6]) {
 const {tracks,rows}=JSON.parse(fs.readFileSync(process.env.HOME+"/claude-work/runbar/op"+run+"-obs.json"))
 for (const t of tracks) {
  t.abc=new Float32Array(t.count*3)
  t.lineIndex=plain.buildLineIndex(t.lines,t.cum)
 }
 function input(r) {
  const track=tracks.filter(t=>t.at<=r.at).at(-1)
  const wcs={g5x:r.g5x,g92:[],rotationDeg:0,tool:r.tool}
  const epochTerms=plain.epochTermsFor(track.wcsEvents,wcs,undefined)
  const hintSpan=r.ml&&!r.lu?plain.lineRange(track.lineIndex,r.ml):null
  return {track,wcs,machine:r.jp.slice(0,6),epochTerms,nowMs:r.at,hintSpan}
 }
 const r=rows.find(r=>r.at>=tracks[1].at)
 const a=input(r), t=a.track
 const win=plain.projectOntoTrack(t,a.machine,a.wcs,a.epochTerms,{lo:-t.window/4,hi:t.window*0.75})
 console.log(run,r.lab,r.ml,win.dist2,...[plain,seeded].map(lib=>{
  const x=lib.createRunWatcher().update(a)
  return [x.phase,x.probed,t.lines[x.index]]
 }))
 if(run!==6) continue
 const watcher=plain.createRunWatcher()
 let n=0,off=0,diff=0,far=0
 for (const row of rows) {
  const i=input(row), x=watcher.update(i)
  if(!(row.ml>=19 && row.ml<=229)) continue
  n++
  if(x.index==null) {off++;continue}
  const delta=Math.abs(i.track.lines[x.index]-row.ml)
  if(delta) diff++
  if(delta>3) far++
 }
 console.log({n,off,diff,far})
}
})()
JS
```
