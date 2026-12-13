# R644 · Gegenproben zu den Wächtern für Echtzeithalte

Geprüft wurde `6b1bd468..53bcf28b` in zwei getrennten Archiven von `53bcf28b` mit `lcnc-webui`, `scripts` und `test-fixtures`. Ausführung aus dem jeweiligen `lcnc-webui` mit lokal installierten Abhängigkeiten und unter der Testsperre bei den Browserläufen. Die [Messwerte](maschinentag.r644.codex-evidence.json) enthalten die Ergebnisse des Round-Gates, der eigenen Läufe und der Änderungen in den temporären Kopien. Zeiten in ms.

## Unveränderter Stand

Die lokale Konfiguration `playwright.codex.config.ts` und die Sonde `rest-r643.spec.ts` stammen unverändert aus [R643](maschinentag.r643.codex-probes.md). Die Sonde liegt anfangs im Verzeichnis über `lcnc-webui`. Die einzige ausgelassene Belegung ist wie dort die 20-s-Probe in Firefox. In `r643.runs` ist `fail` die Meldung des Helfers. Bei beabsichtigter Zeitüberschreitung erwartet der Test diese Meldung. `blocks` enthält pro Block den relativen Zeitstempel des Frames sowie Beginn und Ende der Arbeit ab der ersten Anmeldung.

```sh
set -eu
npm run build >../build.log 2>&1 || { tail -8 ../build.log; exit 1; }
npm test -- src/realTimeHolds.test.ts src/holdGesture.test.ts src/holdFill.test.ts >../units.log 2>&1 || { tail -16 ../units.log; exit 1; }
tail -5 ../units.log
REPORT=../base.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --workers=3 --retries=0 --project=e2e e2e/telemetry-metrics.spec.ts e2e/hold-stall-mouse.spec.ts e2e/hold-stall.spec.ts e2e/start-cost.spec.ts e2e/pageRest.spec.ts >../base.log 2>&1 || { tail -14 ../base.log; exit 1; }
tail -2 ../base.log
cp ../rest-r643.spec.ts e2e/
REPORT=../probe.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --workers=1 --retries=0 e2e/rest-r643.spec.ts >../probe.log 2>&1 || { grep -E '[✓✘]|failed|passed' ../probe.log | cut -c1-146; exit 1; }
tail -2 ../probe.log
```

## MT-I113 · Erkennt der Scan jeden ersten Druck?

Im zweiten Archiv lief jeweils die ganze Datei `src/realTimeHolds.test.ts`. Das Skript stellt die geänderte Spec nach jedem Test wieder her. `exit: 1` bedeutet, dass der Wächter die Änderung erkannt hat. Die Konsolenauszüge für die fehlgeschlagenen Tests stehen in `guard`.

| Änderung | Beobachtung |
| --- | --- |
| Unveränderter Stand | grün |
| Aufruf in `start-cost`, dritter in `telemetry-metrics` oder jeweils einziger Aufruf im gemeinsamen Öffner entfernt | alle vier rot |
| Touch-Warteaufruf aus dem Öffner in nur einen der beiden Testblöcke verschoben | beide Varianten grün |
| Öffnen mit identischem Seitenaufbau und ausgelassener Wartezeit jeweils nur im ersten, zweiten oder dritten Maustest | grün, grün, rot |
| In `start-cost` den Aufruf nur anstoßen oder auskommentieren | beide Varianten grün |

Für die Maus trennt das Skript die Seiteneinrichtung in `load` ab. `open` ruft weiterhin die Einrichtung und danach die Wartefunktion auf. Genau ein Test ruft nur `load` auf. Diese Änderungen prüfen ausschließlich die statische Erkennung. Es braucht keinen belasteten Browser, um sie auszuwerten.

```python
import json, subprocess, pathlib
root=pathlib.Path("e2e")
cases=[]
def run(label,filename,transform):
    p=root/(filename+".spec.ts")
    original=p.read_text()
    changed=transform(original)
    if label!='original':assert changed!=original
    p.write_text(changed)
    try:
        c=subprocess.run(["npm","test","--","src/realTimeHolds.test.ts"],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        pathlib.Path("../"+label+".log").write_text(c.stdout)
        assert c.returncode in (0,1)
        assert "Tests " in c.stdout
        cases.append(dict(case=label,file=p.name,exit=c.returncode,summary=next(l.strip() for l in c.stdout.splitlines() if "Tests " in l)))
        print(cases[-1],flush=True)
    finally:p.write_text(original)
w='await pageAtRest(page);'
start='start-cost'
mouse='hold-stall-mouse'
touch='hold-stall'
tel='telemetry-metrics'
run('original',start,lambda s:s)
run('start-gone',start,lambda s:s.replace(w,''))
run('tel-third-gone',tel,lambda s:s.replace('      '+w,''))
run('mouse-all-gone',mouse,lambda s:s.replace('return pageAtRest(page);','return 0;'))
run('touch-all-gone',touch,lambda s:s.replace(w,''))
# Move the wait out of open, keeping it only in the other test.
run('touch-last-only',touch,lambda s:s.replace(w,'').replace('  // across the block:','  '+w+'\n  // across the block:'))
run('touch-first-only',touch,lambda s:s.replace(w,'').replace('    const rows = [];','    '+w+'\n    const rows = [];'))
# The same page setup, with a separate helper for opening only.
def separate(s,n):
    s=s.replace('async function open(page: Page): Promise<number> {','async function open(page: Page): Promise<number> {\n  await load(page);\n  return pageAtRest(page);\n}\nasync function load(page: Page) {')
    s=s.replace('  return pageAtRest(page);\n}', '}',2)
    s=s.replace('  await load(page);\n}', '  await load(page);\n  return pageAtRest(page);\n}',1)
    chunks=s.split('await open(page);')
    assert len(chunks)==6 and s.count('return pageAtRest(page);')==1
    return ''.join(('' if i==0 else 'await load(page);' if i==n else 'await open(page);')+c for i,c in enumerate(chunks))
for n in (1,2,3):run('mouse-without-wait-'+str(n),mouse,lambda s:separate(s,n))
run('start-void',start,lambda s:s.replace(w,'void pageAtRest(page);'))
run('start-comment',start,lambda s:s.replace(w,'// '+w))
pathlib.Path('../guard-results.json').write_text(json.dumps(cases,indent=2))
```

## MT-I114 · Prüft der Fristfall die Reihenfolge?

Der einzige Unterschied des veränderten Helfers sind zwei vertauschte Zeilen. Die fünf vorhandenen Testfälle laufen mit einem geänderten Import in Chromium. Für die zweite Probe beträgt die erlaubte Lücke nur im Test 500 ms. Der unveränderte Block von 310 ms überschreitet die 1.100-ms-Frist während des für den Erfolg ausreichenden Frames. Ohne Neustart des Ruhefensters hängt das Ergebnis jetzt von der Reihenfolge der Prüfungen ab. Die zusätzliche Beobachtung stellt sicher, dass der Block tatsächlich bis über die Frist lief. `gap500.runs[].elapsedToBlockEnd` ist die Zeit von der ersten Frame-Anmeldung bis zum Ende des Blocks.

Die folgenden beiden Dateien gehören ins Verzeichnis über dem zweiten `lcnc-webui`. Der zweite Browserlauf endet absichtlich rot für beide Varianten des vertauschten Helfers.

### deadline.py

```python
from pathlib import Path
src=Path('e2e/pageRest.ts').read_text().splitlines(keepends=True)
assert 'now - t0 >= timeout' in src[45] and 'Math.min(' in src[46]
src[45],src[46]=src[46],src[45]
Path('e2e/pageRestSwap.ts').write_text(''.join(src))
spec=Path('e2e/pageRest.spec.ts').read_text()
swap=spec.replace('from "./pageRest"', 'from "./pageRestSwap"')
Path('e2e/r644-swap.spec.ts').write_text(swap)
for variant,code in [('head',spec),('swap',swap)]:
    code=code.replace('pageAtRest(page, { timeout })','pageAtRest(page, { timeout, gapMs: 500 })')
    code=code.replace('    expect(fail, "no release")', '''    const {start,blockEnd} = await obs(page);
    console.log("R644", JSON.stringify({timeout,start,blockEnd,fail:fail?.split("\\n")[0] ?? null}));
    expect(blockEnd).not.toBeNull();
    expect(blockEnd! - start).toBeGreaterThanOrEqual(timeout);
    expect(fail, "no release")''')
    Path('e2e/r644-gap500-'+variant+'.spec.ts').write_text(code)
```

### Aufruf aus lcnc-webui

```sh
set -eu
python3 ../deadline.py
REPORT=../swap.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --workers=1 --retries=0 e2e/r644-swap.spec.ts >../swap.log 2>&1 || { tail -12 ../swap.log; exit 1; }
tail -2 ../swap.log
REPORT=../gap500.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --workers=1 --retries=0 e2e/r644-gap500 --grep "release past" >../gap500.log 2>&1 || { grep -E 'R644|passed|failed|[✓✘]' ../gap500.log | cut -c1-210; exit 1; }
```
