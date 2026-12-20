# R724 · Gegenproben zu A und zum Abnahmerichter v3 · Codex · 20. Dezember 2026

## A · MT-I182

Im Web-Worktree `~/lcnc-suite-runa/lcnc-webui` an `97d12228`
bestanden 108/108 Tests. Die zehn `runDisplay`-Tests dieses Standes
mit nur `runDisplay.ts` aus `e730f29a` in einer temporären Kopie
ergaben 1 rot, 9 grün. Mit der Korrektur waren es 10 grüne.

```sh
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers=1 \
  src/viewer/runDisplay.test.ts src/viewer/runWatcher.test.ts \
  src/viewer/scrubTrack.test.ts src/trackHighlight.test.ts
```

Die [Node-Probe aus R723](maschinentag.r723.codex-probes.md) lässt
sich im selben Verzeichnis mit folgendem Befehl wiederholen. Er gibt
das kurze Programm für die Shell aus. Es verwendet die echte Anzeige
mit einer lokalen Statusquelle. Die zusätzliche Kontrolle übergibt
fehlende Gelenke bei gültigem Offset.

```sh
python3 -I -B - <<'PY'
from pathlib import Path
file=Path.home()/'lcnc-suite/docs/reviews/maschinentag.r723.codex-probes.md'
script=file.read_text().split('```sh\n')[2].split('\n```')[0]
script=script.replace('e730f29a','97d12228')
script=script.replace('[[jp,live],[null,null]', '[[jp,live],[null,live],[jp,live],[null,null]')
script=script.replace('d.runLineState.value?.line)', 'd.runLineState.value?.line,d.runOffPath.value,d.subExecState.value)')
print(script)
PY
```

| Folge im selben Lauf | Index | cum | Zeile | Off-Path | Sub |
|---|---:|---:|---:|---|---|
| gültig | 2 | 15 | 2 | false | null |
| Gelenke null, Offset gültig | – | – | – | false | null |
| gültig | 2 | 15 | 2 | false | null |
| beide null | – | – | – | false | null |
| Gelenke gültig, Offset null | – | – | – | false | null |
| gültig | 2 | 15 | 2 | false | null |
| Gelenke null, Offset kurz | – | – | – | false | null |
| Gelenke gültig, Offset kurz | – | – | – | false | null |
| gültig | 2 | 15 | 2 | false | null |

Alle 3.486 Vergleiche mit `replayA-op{3,4,5,6}.json` stimmen bei
Zeitpunkt, Segmentzeile und Off-Path überein. Ohne Anhang bleiben
31 / 40 / 35 / 62 Bilder. Ein Abstieg 229 → 19 über die Lücke in
3–5, keiner in 6. Die Basis `72aa56be` hat in 6 noch 798 Bilder ohne
Anhang. Die Probe rekonstruiert keine sichtbaren Browsertexte.

Zusatzprobe mit XYZ, identischer Bahn und explizitem Null-Offset.
`joint_pos=[15,0]` ergibt Index 2 und cum 15, weil die dritte
Komponente in `kins.ts:136–141` durch 0 ersetzt wird. Mit
`[15,0,NaN]` ergibt sich Off-Path. Nur synthetische Eingaben,
kein Nachweis einer solchen kurzen XYZ-Lieferung im Betrieb.

## Richter v3

Lokale Kopie `~/claude-work/runbar/accjudge.r724.py` und `accjudge.py`
bei Prüfung identisch, SHA-256
`a9a58332b00e830ef3efa417f9c8f0fd0e7fb6da15a8250709e33951101d043a`.
Alle Änderungen an der vorhandenen `acc-a`-Aufzeichnung von
`f12e9650` nur im Speicher. Die beiden Spalten geben die Exitcodes
für `--work-from-line 19` und `--whole` an. 0 bedeutet PASS, 1 FAIL
und 2 INVALID.

| Probe | A | ganz |
|---|---:|---:|
| acc-a unverändert / 40 zusätzliche Bilder am Ende | 0 | 0 |
| op3, op4, op5, op6 jeweils | 2 | 2 |
| Startblitz 5 Bilder | 0 | 1 |
| Eingefroren auf 19 bis vor das letzte Bild | 2 | 2 |
| Rückschritt in der Mitte / über eine Lücke | 1 | 1 |
| Zweiter, kürzerer Lauf mit Rückschritt ab 19 | 1 | 1 |
| Fehlender Modus / abweichende Vorschau-ID / unbelegte Idle-Kante davor oder danach | 2 | 2 |
| Beide IDs gemeinsam fremd | 0 | 0 |
| Alter Idle-Nenner 225, wirkliches Ende 229 erreicht | 0 | 0 |
| Alter Idle-Nenner 225, Anhang nur bis 225 | 0 | 0 |
| Gleicher Verlauf bis 225 ohne altes Label | 2 | 2 |
| Gleicher Verlauf bis 225, spätere Bahn mit letzter passender Zeile 225 | 0 | 0 |
| Label ab AUTO-Bild 694 auf 174/232 (75 %) oder danach 0/232 | 0 | 0 |
| Alle sichtbaren Endwerte auf höchstens 94 % begrenzt | 0 | 0 |
| Beide Anzeigen ab Bild 700 auf dem Ende, regulär ab 819 | 0 | 0 |
| Zeile 64 bis zum ersten Anhang 19 in Bild 220 | 0 | 1 |
| Ende statt Arbeitsbeginn, erst in Bild 70 Zeile 19 | 0 | 1 |

Alle Bildindizes zählen ab 0 im AUTO-Abschnitt. Der zweite kurze
Lauf dieser Probe enthält einen Anhang auf 19 vor dem Rückschritt.
Ein zweiter Lauf ohne diesen Anhang kann bei A INVALID ergeben.

```sh
python3 -I -B - <<'PY'
import json, sys, subprocess, copy
from pathlib import Path
p = Path.home()/'claude-work/runbar'
a = json.loads((p/'acc-a-obs.json').read_text())
def judge(d, *args):
    r = subprocess.run([sys.executable,'-I','-B',str(p/'accjudge.r724.py'),'/dev/stdin',*args],
                       input=json.dumps(d),text=True,capture_output=True)
    if r.returncode not in (0,1,2):
        raise RuntimeError(r.stderr)
    return r.returncode
def show(name,d):
    print(name,judge(d,'--work-from-line','19'),judge(d,'--whole'))
def fresh():
    d = copy.deepcopy(a)
    return d,[r for r in d['rows'] if not r.get('idle') and r.get('tm')==2]
def paint(dst,src):
    for key in ('lab','phIdx','phLine','rls','off','runCum'):
        dst[key]=src.get(key)
show('control',a)
d,u=fresh()
d['rows'][d['rows'].index(u[0])-1]['is']=None
show('unknown-start',d)
d,u=fresh()
for r in u[395:400]: r.update(phLine=None,lab=None)
for r in u[400:410]: paint(r,u[54])
show('back-after-gap',d)
for j in (3,4,5,6):
    show('op'+str(j),json.loads((p/f'op{j}-obs.json').read_text()))
d,u=fresh()
for r in u[:5]: paint(r,u[-1])
show('start',d)
d,u=fresh()
for r in u[54:-1]: paint(r,u[54])
show('frozen-19',d)
d,u=fresh()
for r in u[400:420]: paint(r,u[54])
show('middle-back',d)
d,u=fresh()
d['rows'][-1]['is']=None
show('unknown-return',d)
d,u=fresh()
for r in u: r['tm']=None
show('no-mode',d)
d,u=fresh()
for r in u: r['rb']['pid']='other'
show('pid-mismatch',d)
d,u=fresh()
i=d['rows'].index(u[-1])+1
for r in d['rows'][i:]: r['at']+=1320
d['rows'][i:i]=[dict(u[-1],at=u[-1]['at']+33*j) for j in range(1,41)]
show('long-end',d)
d,u=fresh()
for r in u: r['pid']=r['rb']['pid']='other'
show('different-target',d)
d,u=fresh()
d['rows'][0]['lab']='0 / 225 (0 %)'
show('old-idle-total',d)
for r in u[-3:]: paint(r,u[-4])
show('old-idle-225-instead-of-229',d)
d['rows'][0]['lab']=None
show('same-225-without-old-label',d)
d,u=fresh()
for r in u[-3:]: paint(r,u[-4])
d['tracks'].append(dict(d['tracks'][-1],at=d['rows'][-1]['at']+1,lines=[min(x,225) if x<=232 else x for x in d['tracks'][-1]['lines']]))
show('future-track',d)
d,u=fresh()
k=next(i for i,r in enumerate(u) if '(75 %)' in (r.get('lab') or ''))
print('freeze-at',k,u[k]['lab'])
for r in u[k+1:]: r['lab']=u[k]['lab']
show('label-stops-75',d)
for r in u[k+1:]: r['lab']='0 / 232 (0 %)'
show('label-lost-after-75',d)
d,u=fresh()
for r in u[-15:]: r['lab']='219 / 232 (94 %)'
show('no-visible-95',d)
d,u=fresh()
for r in u[700:]: paint(r,u[-1])
show('both-premature-end',d)
d,u=fresh()
first=copy.deepcopy(u[54])
for r in u[54:220]: paint(r,u[300])
paint(u[220],first)
show('late-reset-to-19',d)
d,u=fresh()
first=copy.deepcopy(u[54])
for r in u[54:70]: paint(r,u[-1])
paint(u[70],first)
show('delayed-19',d)
d,u=fresh()
x = [dict(r,at=r['at']+500000,rb=dict(r['rb'],id=2)) for r in u[:160]]
for r in x[100:110]: paint(r,u[54])
d['rows'].extend(x+[dict(d['rows'][-1],at=x[-1]['at']+1)])
show('second-short-red',d)
PY
```

## Prüfgrundlage B

- Lokale Quellkopie `~/claude-work/bg/upstream-2.9.4/src/emc/`,
  `usr_intf/axis/extensions/emcmodule.cc:338–339` und
  `task/emctaskmain.cc:499–545,623–628,717–735,2604–2619,3402–3405`.
  Die lokale Datei `~/claude-work/lcnc-src-2.9.10/emctaskmain.cc`
  ist bytegleich. `task/emctask.cc:653–672,702–708` zeigt die
  Interpreterabfragen und die Übernahme einer positiven Bewegungs-ID.
- `~/claude-work/runbar/run4.log:7–11` belegt Laden um 23:31:19,
  Start um 23:31:44, Wechselbestätigung um 23:31:47. Im zugehörigen
  Treiber `run4.py:45–49` liegen 25 s Wartezeit vor dem Start.
  Von den sieben 229-Anhängen im A-Replay liegen zwei vor der neuen
  Bahn, fünf auf ihr. Der Abstand zwischen deren erstem und letztem
  Bild ist 146 ms. In Lauf 6 beginnen die aufgezeichneten Labels bei
  0/232, auch das A-Replay hat dort keinen anfänglichen 229-Treffer.
- Die Zeilen der ersten Bahn in `acc-a` beginnen mit 10, dann folgen
  Einträge jenseits der Hauptdateilänge 232 bis 601, dann 18 und 19.
  Die letzte Bewegung ist 229. Die Rohzeile allein identifiziert keine
  Datei. Die Altaufnahmen 3–6 haben keine mitgeschriebenen synchronen
  `read_line`- und `call_level`-Werte.
