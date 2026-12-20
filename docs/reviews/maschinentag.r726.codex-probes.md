# R726 · S0, Vorprobe für B und Abnahmerichter v6 · Codex · 20. Dezember 2026

Alle Daten aus lokalen Aufzeichnungen. Kein Prozess wurde mit der Sim
verbunden. Die folgenden Proben schreiben weder Konfigurationen noch
Aufzeichnungsdateien. Die Zeilen der Stat-Aufnahmen sind **Änderungen**.
`s0rec.py:21–37` speichert nur geänderte Feldwerte, die Vektoren auf
vier Dezimalstellen gerundet.

## S0 · Direkte Ebene 0 und beibehaltene Zeile

`s0/verdicts.md:29–32` verlangt eine Beobachtung auf Ebene 0.
`s0judge.py:63–66` führt außerdem die zuletzt beobachtete positive
Ebene-0-Zeile fort. Das sind zwei unterschiedliche Prüfungen.
`python3 -I -B s0judge.py syn rec-syn1.ndjson` und analog für
`syn2` melden beim direkten Vergleich für beide Felder 0 und beim
fortgeführten Zeilenwert je 591 Treffer. Der unabhängige Vergleich
unten betrachtet nur den Hinweg mit der eindeutigen X-Zuordnung.
Die Tabelle setzt keine erfundene Bahnkoordinate für M66 ein.

| Beobachtung | syn1 | syn2 |
|---|---:|---:|
| Positive aktuelle Lesezeile auf Ebene 0 unter dem kleinsten möglichen Hauptsatz | 0 | 0 |
| Letzte Ebene-0-Zeile 18 unter dem kleinsten möglichen Hauptsatz, aktuell Ebene 1 | 591 | 591 |
| Abstand erster bis letzter solcher Messwert in s | 6,4329 | 6,4419 |
| Abstand > 0,05 zu den Schrittgrenzen, tatsächlicher Hauptsatz 27–40 | 418 | 418 |
| Lesezeile 200, Ebene 1, Bewegungszeile 25 | 67 | 68 |
| Lesezeile 2, Ebene 1, Bewegungszeile 40 | 526 | 525 |

Zeile 41 ist bei X 240 als nächster Aufruf möglich, zusammen mit
40. Die eindeutig zugeordneten Innenpunkte reichen bis 40. Zeilen
16 und 17 bewegen pro Schleifendurchgang, Zeile 18 ist M66
(`gen.py:44–51`, `truth.json`). Weder 26 noch 41 erscheint als
Lesezeile. Auch die zweite Hälfte des Beispiels reicht für den
Einwand gegen die Fortschreibung.

| Aufnahme | Änderungssätze im ersten Stillstand | davon Lesezeile 7 | Ebene 2 insgesamt | Lesezeile 230 ab Laufsekunde |
|---|---:|---:|---:|---:|
| short1 / short2 / short3 | 3 / 3 / 2 | 2 / 2 / 1 | 0 | – |
| opb1 | 3 | – | 750 | 8,3970 |
| opb2 | 6 | – | 745 | 8,2908 |

In `opb2` liegt der letzte anfängliche Messwert innerhalb der Toleranz
bei 0,172 s, der erste außerhalb bei rund 0,184 s. Erneut innerhalb
bei 13,5101–13,6250 s und am echten Ende. `drv-op.log` meldet beide
Läufe beendet nach 453 bzw. 452 s. Letzte laufende Statusänderung
nach 452,1192 bzw. 451,9098 s. Kein protokollierter Abbruch.
Der zweite Lauf belegt den Wiederstart ohne Neuladen.

```sh
python3 -I -B - <<'PY'
from pathlib import Path
from itertools import groupby
from collections import Counter
import json
s=Path.home()/'claude-work/runbar/s0'
T=json.loads((s/'truth.json').read_text())
seq=[n if f=='main' else T['call_'+f] for f,n in T['seq']]
def run(name):
    a=[json.loads(line) for line in (s/f'rec-{name}.ndjson').open()]
    assert not any('err' in r for r in a)
    live=[i for i,r in enumerate(a) if r['interp_state']!=1]
    start,end=live[0],live[-1]+1
    assert start and end<len(a) and len(live)==end-start
    return a[start-1],a[start:end]
for name in ('syn1','syn2'):
    idle,rows=run(name)
    peak=max(range(len(rows)),key=lambda j: rows[j]['actual_position'][0])
    print(name,'read/lvl',[(k,len(list(g))) for k,g in groupby(rows,key=lambda r:(r['read_line'],r['call_level']))])
    held=None
    cuts=[]; direct=[]; strict=[]; sub=[]; interior=[]
    for i,r in enumerate(rows):
        x=r['actual_position'][0]
        q=(x-T['x0'])/T['step']
        if i>=peak or q>=len(seq)-.01:
            continue
        if q<.01: low=5
        else:
            cand=[n for j,n in enumerate(seq) if j-.01<=q<=j+1+.01]
            low=min(cand)
        if r['call_level']==0 and r['read_line']:
            held=r['read_line']
            if held<low: direct.append(i)
        if held and held<low:
            cuts.append((i,r['t'],x,held,low,r['call_level']))
            if .01 < q%1 < .99:
                f,n=T['seq'][int(q)]
                (sub if f!='main' else strict).append(i)
                if f=='main' and 27<=n<=40: interior.append(n)
    assert cuts[-1][0]-cuts[0][0]+1==len(cuts)
    print('V2 direct',len(direct),'held',len(cuts),round(cuts[-1][1]-cuts[0][1],4),
          'X',cuts[0][2],cuts[-1][2], 'held/level',set((r[3],r[5]) for r in cuts),
          'low',sorted(set(r[4] for r in cuts)))
    print('interior main/sub',len(strict),len(sub),'27..40',len(interior),sorted(set(interior)))
    print('read file / motion at level 1',Counter((r['read_line'],r['motion_line']) for r in rows if r['call_level']))
for name in ('short1','short2','short3','opb1','opb2'):
    idle,rows=run(name)
    def dt(r): return round(r['t']-rows[0]['t'],4)
    def same(r): return max(abs(a-b) for a,b in zip(idle['joint_actual_position'],r['joint_actual_position']))<=.01
    near=[]
    for k,g in groupby(rows,key=same):
        if k:
            z=list(g)
            near.append((len(z),dt(z[0]),dt(z[-1]),sum(r['read_line']==7 and not r['call_level'] for r in z)))
    print(name,near,'level2',sum(r['call_level']==2 for r in rows),'230 from-to',[(dt(z[0]),dt(z[-1])) for k,g in groupby(rows,key=lambda r:r['read_line']==230) if k and (z:=list(g))], 'last',dt(rows[-1]))
PY
```

## Richtung 2 · Abschätzung mit der vorhandenen Anzeige

Im Web-Verzeichnis `~/lcnc-suite-runa/lcnc-webui` auf `41bf4c97`.
Die Node-Probe verwendet `useRunDisplay` mit einer lokalen Statusquelle,
Aufnahmezeit, XYZ und den jeweils veröffentlichten Bahnen. Für die
Positionsprobe sind Punktzeilen freigegeben. Die Kontrolle füttert alle
laufenden Bilder. Die Variante lässt nur den Anfang bis zur ersten
Gelenkabweichung > 0,01 gegenüber dem letzten Idle-Bild aus. Das ist
eine Gegenprobe ohne implementierte Sperre, keine Browserabnahme.
Der Vergleich prüft die rohe Anhangzeile einschließlich fehlendem
Anhang, keine Textrettung und keine Zeit zwischen den Bildern.

| Aufnahme | Ausgelassene Bilder | Erste größere Abweichung ab erstem Laufbild in ms | Darunter Endtreffer | Abweichende spätere Anhangzeilen |
|---|---:|---:|---:|---:|
| a5 | 6 | 218 | 0 | 0 |
| b5 | 6 | 196 | 6 | 0 |
| c5 | 6 | 202 | 0 | 0 |
| b3 | 7 | 250 | 7 | 0 |

Auch die Kontrollen stimmen in jedem Bild. In den zwei H8-Fällen
verschwindet bei ausgelassenem Start der Übergang 229 → 19.
In diesen beiden Aufnahmen ist am ersten größeren Positionswechsel
auch der Werkzeugversatz bereits null. Ein allgemeiner Erfolg beim
Anfahren mit unverändertem Versatz folgt daraus nicht.

Die synthetische Hin- und Rückfahrt liegt geometrisch übereinander.
Nach Idle mit Bewegungszeile 229 folgt der erste versetzte Messwert
X 0,03125. Ohne Hinweis ergeben sich Anhangzeilen 19, 19, 19. Mit
altem Hinweis im ersten bewegten Bild ergeben sich 229, 229, 229,
obwohl im zweiten und dritten Bild der Hinweis bereits 19 ist.
`runWatcher.ts:125–150` lässt den ersten plausiblen Hinweis zu,
danach gewinnt bei gleichem Abstand der Fenstertreffer.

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

async function trial(tag,skip) {
 const d=display(), scope=effectScope(), {rows,tracks}=load('acc-'+tag+'-obs')
 const list=tracks.map(t=>track(d,t))
 scope.run(d.useRunDisplay)
 const k=rows.findIndex(r=>r.tm===2&&!r.idle)
 const idle=rows[k-1], run=rows.slice(k).filter(r=>!r.idle&&r.tm===2)
 const start=run.findIndex(r=>r.jp.some((v,j)=>Math.abs(v-idle.jp[j])>.01))
 let hits=[],early=[],mismatch=[],falls=[]
 let prev=null
 for(const [i,r] of run.entries()) {
  const t=list.filter(t=>t.at<=r.at).at(-1)
  if(d.viewerGcode.value?.scrubTrack!==t) {
   d.viewerGcode.value={scrubTrack:t,toolBasis:r.tb,lines_untrusted:r.lu}
   await nextTick()
  }
  if(skip && i<start)continue
  now=r.at
  d.status.value={data:{interp_state:r.is,task_mode:r.tm,joint_pos:r.jp,tool_offset:r.tool,
      g5x_offset:r.g5x,g92_offset:r.g92,rotation_xy:r.rot,motion_line:r.ml}}
  await nextTick()
  const idx=d.runPlayhead.value?.index, ph=idx==null?null:t.lines[idx]
  if(r.phLine!==ph) mismatch.push([i,r.phLine,ph])
  if(ph==null)continue
  if(i<start)hits.push(ph)
  if(ph>=225&&i<80)early.push(i)
  if(prev!=null && prev-ph>2)falls.push([prev,ph])
  prev=ph
 }
 console.log(tag,skip,start,'ms',run[start].at-run[0].at,'hits',hits.length,'early',early.length,'mismatch',mismatch.length,mismatch.slice(0,3),'falls',falls)
 scope.stop()
}
async function release(hint) {
 const d=display(), scope=effectScope()
 const t=track(d,{count:5,pos:[0,0,0,32,0,0,64,0,0,32,0,0,0,0,0],
          lines:[1,19,72,151,229],cum:[0,32,64,96,128]})
 scope.run(d.useRunDisplay)
 d.viewerGcode.value={scrubTrack:t,toolBasis:[0,0,0],lines_untrusted:false}
 await nextTick()
 const h=[]
 for(const [x,ml] of [[0,229],[0.03125,hint],[0.125,19],[1,19]]) {
  now+=35
  d.status.value={data:{interp_state:x===0?1:2,task_mode:2,joint_pos:[x,0,0],tool_offset:[0,0,0],motion_line:ml}}
  await nextTick()
  if(x)h.push([t.lines[d.runPlayhead.value?.index],d.runCum.value])
 }
 console.log("departure",hint,h)
 scope.stop()
}
;(async()=>{for(const tag of ['a5','b5','c5','b3']) for(const skip of [false,true]) await trial(tag,skip);await release(0);await release(229)})()
JS
```

## Richter v6

`accjudge.py` und `r725/accjudge.r726.py` sind bytegleich, SHA-256
`6f1069a1acb7c06862881f5550b919abe4f5b9d63f1bab6ca1cfcb5b60722e3a`.
Je 21 Fälle für `--work` und `--whole`. Die vier neuen Mutationen
ergeben 1/1 für `m6-early225`, je 2/2 für `m6-heal154`,
`m6-jointgaps` und `m6-noplunge`. Die unveränderten Aufnahmen und
m4-Fälle ergeben alle berichteten Werte. Die letzten Hübe beginnen
bei a5/b5/c5 jeweils 5/5/6 Bilder vor dem Höhentreffer.
Zusätzlich die [R725-Probe](maschinentag.r725.codex-probes.md) mit
dem Richterpfad `r725/accjudge.r726.py` wiederholt. Auch die Kombination
aus fünf expliziten Gelenklücken **und** falschem Treffer beim zweiten
Besuch bleibt in beiden Modi INVALID.

```sh
python3 -I -B - <<'PY'
from pathlib import Path
import subprocess,sys
p=Path.home()/'claude-work/runbar'
def run(obs,driver):
    rc=[]
    for mode in ('--work','--whole'):
        c=subprocess.run([sys.executable,'-I','-B',str(p/'r725/accjudge.r726.py'),str(obs),'--driver',str(driver),mode],text=True,capture_output=True)
        assert c.returncode in (0,1,2)
        rc.append(c.returncode)
        if mode=='--work':
            hub=[x.split('(')[-1].split(' ')[0] for x in c.stdout.splitlines() if 'last hub at' in x]
    print(obs.stem,*rc,*hub)
for n in ('reda','a3','a4','b3','c3','a5','b5','c5'):
    run(p/f'acc-{n}-obs.json',p/f'acc-{n}-driver.json')
for f in [p/'acc-a-obs.json',*sorted((p/'r725').glob('m[46]-*.json'))]:
    run(f,p/'r725'/('drv-a5.json' if f.name.startswith('m6') else 'drv-a.json'))
PY
```
