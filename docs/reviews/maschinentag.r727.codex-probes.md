# R727 · Gegenproben zu Plan B v5 und Speeds S1.0 · Codex · 20. Dezember 2026

Die ersten drei Node-Proben laufen in `~/lcnc-suite-runa/lcnc-webui` an
`41bf4c97`. Sie prüfen die für v5 vorgesehenen Bausteine. Es gibt noch
keinen gebauten Startschutz. Die Proben schreiben keine Dateien.

## S0 und Web-Aufnahmen

Den ersten Python-Block in [R726](maschinentag.r726.codex-probes.md)
erneut ausgeführt. In syn1 und syn2 ergeben sich jeweils 0 direkte,
591 fortgeschriebene und davon 418 innen liegende Treffer auf 27–40.
In short1–3 sind es 2/2/1 Änderungen mit Lesezeile 7 am stehenden
Anfang. In opb2 liegen die ersten sechs Änderungen bei 0–0,172 s,
die nächste Rückkehr bei 13,5101–13,6250 s und die letzte laufende
Änderung bei 451,9098 s.

Separat in `~/claude-work/runbar/acc-{b3,b5}-obs.json` die ersten
laufenden AUTO-Zeilen mit der letzten Idle-Pose verglichen. Abweichung
jeweils erstmals über 0,01 nach 250 bzw. 196 ms.

| Lauf | Bilder vorher | `lab` in diesen Bildern | `phLine` | `ml` | Breite `jp` |
|---|---:|---|---:|---:|---:|
| b3 | 7 | 229 / 232 (99 %) | 229 | 0 | 16 |
| b5 | 6 | 230 / 232 (99 %) | 229 | 0 | 16 |

`observer8.cjs:61–68` schreibt bei Idle `at, idle, is, tm, rb, lab, jp`.
`at` kommt von `Date.now()` im Beobachter. Empfang, Verbindungs- und
Sichtbarkeitsepoche sowie die Idle-Bewegungszeile fehlen.

## MT727-01 · Lücke und neue Bahn

Echter Status- und Bahn-Watcher mit lokaler Quelle wie R726.
Einziger künstlicher Schreibzugriff auf die Zeilenanzeige ist
`hide()` nach Regel 3. Die Maske erlaubt Zeile 229. In allen vier
Fällen bleibt `runCum` leer.

| Schritt | `runLineState` | `resolveCurrentLine` |
|---|---|---:|
| Fehlender Werkzeugversatz, Pfad A | null | 229 |
| Unterdrückung gemäß Regel 3 | Objekt ohne offPath | null |
| Fehlende Gelenke, Pfad A | null | 229 |
| Wieder unterdrückt, dann nur Bahn ausgetauscht | null | 229 |

```sh
HEAD_A="$(git show 41bf4c97:lcnc-webui/src/viewer/runDisplay.ts)" node <<'JS'
const fs=require('node:fs')
const {effectScope,nextTick}=require('vue')
const load=name=>JSON.parse(fs.readFileSync(process.env.HOME+'/claude-work/runbar/'+name+'.json'))
let now=0
function display() {
 const src=process.env.HEAD_A
 const contents=src.replace(/^import .* from "..\/lcncWs";/m,`
   export const status=shallowRef(null),viewerGcode=shallowRef(null)
   const viewerInit=ref({axes:['X','Y','Z']}), gcodeContent=ref(null),emitTelemetry=()=>{}
   export {runPlayhead,runLineState,subExecState}
   export {resolveCurrentLine} from "../trackHighlight"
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

;(async()=>{
 const d=display(), scope=effectScope()
 const t=track(d,{count:5,pos:[0,0,0,32,0,0,64,0,0,32,0,0,0,0,0],
          lines:[1,19,72,151,229],cum:[0,32,64,96,128]})
 scope.run(d.useRunDisplay)
 d.viewerGcode.value={scrubTrack:t,toolBasis:[0,0,0],lines_untrusted:false}
 await nextTick()
 const frame=async(changes)=>{now+=35
   d.status.value={data:{interp_state:2,task_mode:2,joint_pos:[0,0,0],tool_offset:[0,0,0],motion_line:229,...changes}}
   await nextTick()}
 const mask=new Uint8Array(230); mask[229]=1
 const hide=()=>{d.runLineState.value={line:0,trusted:false,subName:null}}
 const check=what=>console.log(what,d.runCum.value,d.runLineState.value,d.resolveCurrentLine({
    rls:d.runLineState.value,running:true,motionLine:d.status.value.data.motion_line,linesUntrusted:false,trustedLines:mask}))
 await frame({interp_state:1})
 await frame({tool_offset:null}); check("A offset gap")
 hide();check("v5 rule 3")
 await frame({joint_pos:null});check("A joints gap")
 hide(); d.viewerGcode.value={...d.viewerGcode.value,scrubTrack:{...t}}
 await nextTick();check("new track only")
 scope.stop()
})()
JS
```

## MT727-02 · Zeitleiste beim Wiederstart

Die Ausschnitte aus `ScrubBar.vue` laufen mit Vue, ohne DOM.
Unveränderte Distanzbahn, Maximum 128, Sim aus, Leiste eingeblendet.
Der Regler ist im Template an `sPos` gebunden (Z. 1480–1483).

| Schritt | `sPos` | `posText` | `lineText` |
|---|---:|---|---|
| voriges Ende | 128 | ~100 % | L229 |
| Idle | 128 | 100 % | leer |
| neuer Start mit Regel 3 | 128 | ~100 % | ··· |
| Lücke mit Pfad A | 128 | ~100 % | L229 |

```sh
node <<'JS'
const {ref,computed,watch,nextTick}=require('vue')
const s=require("fs").readFileSync("src/ScrubBar.vue","utf8").split("\n")
const take=(i,j)=>s.slice(i-1,j).join("\n")
const running=ref(true),simMode=ref(false),entryTrack=ref(null),baseTrack=ref({timeBased:false}),track=baseTrack,cumMax=ref(128),runCum=ref(null),runOffPath=ref(false),runLineState=ref(null),viewerGcode=ref({lines_untrusted:false}),st=ref({motion_line:229}),playing=ref(false)
const code=[take(205,205),take(272,272),take(402,418),take(461,468),take(580,589),take(595,596),take(601,638),take(648,648),"({sPos,lineText,posText})"].join("\n")
const ui=eval(require('esbuild').transformSync(code,{loader:'ts'}).code)
;(async()=>{
 const see=tag=>console.log(tag,ui.sPos.value,ui.posText.value,ui.lineText.value)
 runCum.value=128;await nextTick();see("previous")
 running.value=false;runCum.value=null;await nextTick();see("idle")
 running.value=true;runLineState.value={line:0,trusted:false,subName:null};await nextTick();see("guard")
 runLineState.value=null;await nextTick();see("gap")
})()
JS
```

## MT727-03 · Ein Empfangsstempel pro Sammelbild

Echter Store, manuell ausgelöste Bildwechsel, lokale Uhrstempel in ms
ab `performance.timeOrigin`. Die erste Kante hat im Store einen
Stempelabstand von 40 ms, obwohl der AUTO-Status 2010 ms nach dem
zuletzt angezeigten Idle eintraf. Die zweite Kante liegt 310 ms
auseinander, dazwischen wechselt die Sichtbarkeit.

| Interpreter | `statusReceiptOf − timeOrigin` | Verbindung | `vis_epoch` |
|---:|---:|---:|---:|
| 1 | 10 | 0 | 0 |
| 2 | 50 | 0 | 0 |
| 1 | 2100 | 0 | 0 |
| 2 | 2410 | 0 | 2 |

```sh
node <<'JS'
const fs=require('fs'),raf=[]
global.localStorage={getItem:()=>null,setItem:()=>{}}
global.requestAnimationFrame=f=>raf.push(f)
const src=fs.readFileSync("src/ws/statusStore.ts","utf8").replace(/^import .* from ".\/telemetry";/m,"const emitTelemetry=()=>{}")
const code=require('esbuild').buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()+"/src/ws"},bundle:true,platform:"node",write:false,format:"cjs",external:["vue"]}).outputFiles[0].text
const m={exports:{}}
new Function("module","exports","require",code)(m,m.exports,require)
const d=m.exports,t0=performance.timeOrigin
const frame=(t,state)=>d.handleStatusMessage({type:"status",data:{interp_state:state},vis_epoch:d.currentVisEpoch()},t0+t)
function flush() {
 for(const f of raf.splice(0))f()
 const s=d.status.value
 console.log("state/rx/conn/vis",s.data.interp_state,d.statusReceiptOf(s)-t0,d.connectionEpoch(),s.vis_epoch)
}
frame(10,1);flush();frame(50,1);frame(2020,2);flush()
frame(2100,1);flush();d.noteVisibility(true);d.noteVisibility(false);frame(2410,2);flush()
JS
```

## MT727-04 · Gelenke

`gateway.py:16776–16785,16861–16875` liefert für XYZ und XYYZ
dieselbe Achsliste aus der Maske. Bei XYYZ und einer Änderung
`[0,0,0,0] → [0,0,0,0.02]` bleibt der Vergleich über drei Plätze
unverändert. Die vierte Stelle ist Z. Die echte Gelenkfolge wäre
auch für den Vergleich auf einer Zollmaschine mit einem Drehgelenk
an anderer Stelle wichtig. `gateway_util.py:1217–1249` lässt die
Mehrfachbelegung bei der Einzelzuordnung offen.

## MT727-05 · Speeds

`~/claude-work/speeds/s10`, lokale Auswertung der drei Ergebnisdateien.
Der erste native Schritt in `repro-result.json` kommt bei 16 px
(waagrecht 45 → 60, senkrecht 160 → 130). `candidates-result.json`
meldet 11/27/0 native Events für c0/c1/c2. c2 hält 100 beim Aufsetzen,
dann 95/90/85/80/75/70 bei 4/7/10/13/16/19 px, am Ende 35. Der
Mitschrieb speichert die ersten sechs Änderungen und den Endwert.
`gaps-result.json` meldet auf dem Griff für c0 16 px bis 75,
für c2 4 px bis 95 und für den nativen Stift 2 px bis 95
(abseits 3 px bis 140 nach dem Sprung auf 145).

Zusatzprobe im selben Verzeichnis mit der originalen Funktion
`relDrag`. Das Testobjekt nimmt die bereits gerasterten Eingabewerte
100/25 für die Zeilenwerte 90/10 an. Weg 123 px, drei Schritte,
positives Y verringert. Links steht jeweils der Zeilenwert.

| Start | +1 px | −1 px | +41 px | zurück | −41 px |
|---:|---:|---:|---:|---:|---:|
| 90 | 100 | 100 | 75 | 100 | 100 |
| 10 | 25 | 25 | 25 | 25 | 50 |

Das sind die Werte des Spike-Inputs. Die Probe macht keine Aussage
über einen Versand. Es gibt dort weder Zeilenmodell noch Commit.

```sh
node <<'JS'
const src=require("fs").readFileSync("candidates.cjs","utf8")
const drag=new Function(src.slice(src.indexOf("function relDrag"),src.indexOf("relDrag(document."))+";return relDrag")()
for(const [owner,dom] of [[90,100],[10,25]]){
 const h={},e={min:25,max:100,step:25,value:String(dom),id:"c2",setPointerCapture(){},
   getBoundingClientRect:()=>({height:143}),addEventListener:(k,f)=>h[k]=f}
 drag(e)
 h.pointerdown({pointerType:"touch",pointerId:7,clientY:70})
 console.log(owner,[1,-1,41,0,-41].map(dy=>{
   h.pointermove({pointerId:7,clientY:70+dy})
   return Number(e.value)
 }))
}
JS
```
