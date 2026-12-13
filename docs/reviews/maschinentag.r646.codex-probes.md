# R646 · Syntaxbaum und erster Druck

Stand `8a6cdb41..bb6259ae` in einem temporären Archiv des Verzeichnisses `lcnc-webui` mit installierten Abhängigkeiten. Alle Befehle im Archiv aus `lcnc-webui` ausführen. Die Python-Skripte verändern in dieser Kopie jeweils eine Spec, führen die vier Tests in `src/realTimeHolds.test.ts` aus und stellen die Datei wieder her. Geprüft wurde die statische Erkennung der Aufrufe. Die Browserzahlen in den [Messwerten](maschinentag.r646.codex-evidence.json) stammen aus dem Round-Gate am Kopf.

Für die Wiederholung das [Skript aus R644](maschinentag.r644.codex-probes.md) als `../guard.py` sowie die beiden [Skripte aus R645](maschinentag.r645.codex-probes.md) in der dortigen Reihenfolge als `../order.py` und `../adjacent.py` ablegen. Die drei Dateien wurden unverändert wiederverwendet.

```sh
npm test -- src/realTimeHolds.test.ts src/holdGesture.test.ts src/holdFill.test.ts
python3 ../guard.py
python3 ../order.py
python3 ../adjacent.py
python3 ../r646.py
```

| Durchlauf | Grün | Rot |
| --- | ---: | ---: |
| R644 einschließlich Original | 1 | 11 |
| R645 Reihenfolge in gesture | 1 | 1 |
| R645 weitere Fälle | 3 | 8 |
| R646 weitere Fälle | 5 | 10 |

`exit: 1` bedeutet, dass der Wächter die Änderung beanstandet hat. `site` unterscheidet die Dateiprüfung in Zeile 252 und die Druckprüfung pro Test in Zeile 256. Alle 30 roten Fälle stammen von diesen beiden Prüfungen. Unter den grünen Fällen ist `telemetry-module-omit` die in R646-H1 beschriebene Grenze. Die beiden anderen Formen desselben Drucks mit fehlender Wartezeit, `telemetry-local-omit` und `telemetry-ternary-omit`, wurden erkannt.

## ../r646.py

```python
from pathlib import Path
exec(Path('../guard.py').read_text().split("run('original'")[0])
for idx in [1,2]:
 def omit(s):
    seq=s.split(w)
    assert len(seq)==4
    return ''.join(('' if i in [idx,0] else w)+v for i,v in enumerate(seq))
 run('telemetry-omit-'+str(idx),tel,omit)
for idx in [4,5]:
 def omit(s):
    seq=s.split('await open(page);')
    assert len(seq)==6
    return ''.join(('' if i==0 else '0;' if i==idx==5 else 'void open(page);' if i==idx else 'await open(page);')+v for i,v in enumerate(seq))
 run('mouse-omit-'+str(idx),mouse,omit)
run('start-defined-only',start,lambda s:s.replace(w,'const later = async () => { '+w+' };'))
run('start-defined-helper',start,lambda s:s.replace('test.afterEach(', 'const calm = (page: Page) => pageAtRest(page);\ntest.afterEach(').replace(w,'const later = async () => { await calm(page); };'))
run('start-concise',start,lambda s:s.replace('test.afterEach(', 'const calm = (page: Page) => pageAtRest(page);\ntest.afterEach(').replace(w,'await calm(page);'))
run('start-concise-void',start,lambda s:s.replace('test.afterEach(', 'const calm = (page: Page) => pageAtRest(page);\ntest.afterEach(').replace(w,'void calm(page);'))
run('start-comment-in-string',start,lambda s:s.replace(w,'console.info("await pageAtRest(page)");'))
def telcase(s,where,wait=False):
    s=s.replace('      '+w+'\n','' if not wait else '      '+w+'\n')
    assert s.count('type: "touchStart"')==2
    if where=='ternary':
        return s.replace('type: "touchStart"', 'type: pts.length ? "touchStart" : "touchEnd"')
    s=s.replace('type: "touchStart"','type: START')
    declaration='const START = "touchStart" as const;'
    if where=='module':return declaration+'\n'+s
    return s.replace('      let r!: Probe;', '      '+declaration+'\n      let r!: Probe;')
for where in ['local','ternary','module']:
 for wait in [True,False]:
    run('telemetry-'+where+('-wait' if wait else '-omit'),tel,lambda s:telcase(s,where,wait))
Path('../r646-results.json').write_text(json.dumps(cases,indent=2))
```
