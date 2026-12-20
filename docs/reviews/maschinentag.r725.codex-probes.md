# R725 · Run-Playhead A und Abnahmerichter v5 · Codex · 20. Dezember 2026

Lokale Auswertung der vorhandenen Aufnahmen in `~/claude-work/runbar`.
`accjudge.py` und `r725/accjudge.r725.py` stimmen überein, SHA-256
`0c329373fa29727456a88ae3e1568bb55481859fc689ef15a36f96c855aa3843`.
Die beiden lokalen Programmkopien sind bytegleich. Die Datei endet
mit LF, die Anzeige zählt wie `GcodePanel.vue:191–212` auch die leere
Schlusszeile. Zeilen 20–22, 225, 229 und 230 passen zum Richter.

## Vergleich und Tests

Im Web-Worktree `~/lcnc-suite-runa/lcnc-webui` an `41bf4c97` ist
der Vergleich leer und Vitest meldet 108/108 grün.

```sh
git diff --exit-code 97d12228 41bf4c97 -- ../docs/architecture/scrub-and-run.md src/viewer/runDisplay.ts src/viewer/runDisplay.test.ts
node_modules/.bin/vitest run --configLoader runner --no-cache --maxWorkers=1 \
  src/viewer/runDisplay.test.ts src/viewer/runWatcher.test.ts \
  src/viewer/scrubTrack.test.ts src/trackHighlight.test.ts
```

## Direkter Vergleich der Rohbilder

Bildnummern ab 0 im AUTO-Abschnitt. Aus den Gelenken alle drei
Komponenten von G5x, G92 und Werkzeug abgezogen, Rotation 0 geprüft.
Die erste Spalte mit Bildnummern nennt die Ankunft am ersten XY
und den Eintritt in das erweiterte Z-Intervall beim selben Besuch.
Die zweite nennt den Anfang des letzten zusammenhängenden Besuchs am
End-XY und die erste Überschreitung von Z 5,5 bei diesem Besuch.

| Lauf | Anfang | Letzter Hub | Erste 225 ab Arbeitsbeginn | Sichtbare Zeile = Anhang ab Arbeitsbeginn | Startbilder ≥95 % |
|---|---:|---:|---:|---:|---:|
| a4 | 43 / 45 | 784 / 786 | 784 | 745 / 745 | 0 |
| a5 | 43 / 45 | 879 / 884 | 879 | 844 / 844 | 0 |
| b5 | 41 / 44 | 884 / 889 | 884 | 851 / 851 | 6 |
| c5 | 38 / 41 | 878 / 884 | 878 | 848 / 848 | 0 |

Bei den drei neuen Läufen sind die letzten drei laufenden Bilder jeweils
auf 229 in Label, Anhang und `motion_line`. In `reda` sieben Rückschritte
des Labels, zwei des Anhangs und ein frühes Ende. Der unabhängige
Vergleich überspringt fehlende Zeilen, behält die letzte bekannte Zeile
über die Lücke und zählt Rückschritte um mehr als zwei.

## Richter

Exitcodes in der Reihenfolge `--work`, `--whole`. 0 PASS, 1 FAIL,
2 INVALID. Die Ausgaben der vier Hauptläufe mit `--work` und der
hinterlegten Mutationen in beiden Modi stimmen mit den Protokollen
überein. Bei `a4` stammt das alte negative Protokoll von v4.

| Aufnahme | Arbeitsabschnitt | Gesamt |
|---|---:|---:|
| reda | 1 | 1 |
| a5, c5, a4, c3, acc-a | 0 | 0 |
| b5, b3, m4-flash | 0 | 1 |
| a3, m4-foreign, m4-freeze174, m4-zero | 2 | 2 |
| m4-back45, m4-endearly | 1 | 1 |
| m4-last225, m4-oldlabel | 0 | 0 |
| a5 mit vorgezogener 225 ab Bild 760 | 0 | 0 |
| a5 ohne Bilder 45–49 oder mit fünf Gelenklücken | 2 | 2 |
| Jeweils zusätzlich Bild 154 mit Anzeige und Anhang 19 | 0 | 1 |

Die Gegenproben ändern nur Kopien im Arbeitsspeicher. Für die
vorgezogene 225 werden die Ausgaben des ersten echten 225-Bildes
64,993 s früher eingesetzt. Für den zweiten Besuch stammen die
Ausgaben von Bild 44 aus `reda`. Dort zeigt die Seite beim ersten
Eintauchen 19, in Bild 154 von `a5` folgt sie auf 38. In beiden Fällen bleiben
die Bewegungsdaten des veränderten Anzeigebildes unangetastet.

```sh
python3 -I -B - <<'PY'
import json, subprocess, sys
from pathlib import Path
p=Path.home()/'claude-work/runbar'
def judge(obs,drv):
    out=[]
    for mode in ('--work','--whole'):
        args=[sys.executable,'-I','-B',str(p/'r725/accjudge.r725.py'),'/dev/stdin','--driver',str(drv),mode]
        rc=subprocess.run(args,input=json.dumps(obs),text=True,capture_output=True).returncode
        assert rc in (0,1,2)
        out.append(rc)
    return out
def read(n):
    d=json.loads((p/f'acc-{n}-obs.json').read_text())
    return d,[r for r in d['rows'] if r.get('tm')==2 and not r.get('idle')]
def line(r):
    return int(r['lab'].split('/')[0]) or None
def backs(values):
    a=[x for x in values if x]
    return [(x,y) for x,y in zip(a,a[1:]) if x-y>2]
def tip(r):
    assert r['rot']==0 and r['g92'] and not r.get('gap')
    return [j-g-h-t for j,g,h,t in zip(r['jp'][:3],r['g5x'],r['g92'],r['tool'])]
def near(v,x):
    return abs(v[0]-x)<=.05 and abs(v[1]-227.9)<=.05
for n in ('reda','a3','a4','b3','c3','a5','b5','c5'):
    d,u=read(n)
    driver=p/f'acc-{n}-driver.json'
    print(n,judge(d,driver))
    if n not in ('reda','a4','a5','b5','c5'): continue
    t=json.loads(driver.read_text())
    assert not d['errs'] and t['run_state']=='sent' and t['file']=='hyper_kontur_150mm.ngc'
    assert t['program_id']==t['program_id_at_start']==t['run_program_id']
    for r in u:
        assert r['is'] in (2,3,4) and r['pid']==r['rb']['pid']==t['program_id']
        assert r['rb']['id']==t['run_id'] and r['rb']['st']=='sent'
    v=list(map(tip,u))
    start=next(i for i,q in enumerate(v) if near(q,154.2))
    s=next(i for i,q in enumerate(v) if near(q,154.2) and -4.25<=q[2]<=14.95)
    assert all(near(q,154.2) for q in v[start:s+1]) and v[start][2]>=15
    end=next(i for i in range(s,len(v)) if near(v[i],155.8) and v[i][2]>5.5)
    k=end
    while k>s and near(v[k-1],155.8): k-=1
    print('  visits',start,s,k,end,'flashes',sum((line(r) or 0)>=220 for r in u[:s]))
    print('  back',backs(map(line,u[s:])),backs(r['phLine'] for r in u[s:]))
    if n=='reda': continue
    assert all(line(r)==r['phLine'] and r['phLine']>0 for r in u[s:])
    assert all(line(r)<225 for r in u[s:k])
    assert all(r['ml']==line(r)==r['phLine']==229 for r in u[-3:])
    print('  matched',len(u)-s,'first 225',next(i for i in range(s,len(u)) if line(u[i])==225))
for path in [p/'acc-a-obs.json',*sorted((p/'r725').glob('m4-*.json'))]:
    print(path.stem,judge(json.loads(path.read_text()),p/'r725/drv-a.json'))
def paint(dst,src):
    for key in ('lab','phIdx','phLine','rls','off','runCum'):
        dst[key]=src.get(key)
drv=p/'acc-a5-driver.json'
d,u=read('a5')
for r in u[760:879]: paint(r,u[879])
print('early225',judge(d,drv),u[879]['at']-u[760]['at'])
_,red=read('reda')
for omit in (True,False):
    d,u=read('a5')
    if omit:
        j=d['rows'].index(u[45])
        del d['rows'][j:j+5]
    else:
        for r in u[45:50]:
            r.update(jp=None,gap='nojoints',phLine=None,phIdx=None,rls=None,runCum=None,lab='0 / 232 (0 %)')
    print('missing only',judge(d,drv))
    paint(u[154],red[44])
    print('missing then 19',judge(d,drv),u[153]['phLine'],u[154]['phLine'],u[154]['at']-u[45]['at'])
PY
```
