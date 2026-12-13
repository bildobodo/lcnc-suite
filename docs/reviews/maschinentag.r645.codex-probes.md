# R645 · Erste Drücke, Warteaufrufe und Frist

Prüfstand `53bcf28b..8a6cdb41`. Die [Ergebnisse](maschinentag.r645.codex-evidence.json) enthalten die Zähler des Round-Gates, die unabhängigen Läufe am Kopf und die Gegenproben in zwei temporären Archiven. Alle Befehle liefen aus dem jeweiligen `lcnc-webui` mit den installierten Abhängigkeiten des Worktrees.

## MT-I113

Das [Skript aus R644](maschinentag.r644.codex-probes.md) im Abschnitt MT-I113 als `../guard.py` ablegen. `python3 ../guard.py` prüft den Originalstand und elf Varianten. Alle elf Änderungen lösten jetzt den erwarteten Fehler in `src/realTimeHolds.test.ts` aus. Die folgenden zwei Python-Skripte verwenden die gleiche Testfunktion. Sie verändern je Lauf nur eine Spec im temporären Archiv, rufen jeweils die vier Unit-Tests auf und stellen die Datei anschließend wieder her. `exit: 0` bedeutet, dass der Scan die Variante akzeptiert.

### Reihenfolge in der bestehenden Touch-Funktion

Beide Varianten verschieben exakt eine Anweisung. `touch-gesture-before` wartet vor dem ersten Druck, `touch-gesture-after` erstmals nach dem Loslassen. Beide bleiben grün. Der Scan hat also keinen Beleg für die Reihenfolge.

```python
from pathlib import Path
exec(Path('../guard.py').read_text().split("run('original'")[0])
def move(s,where):
    start='  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [p] });'
    end='  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });'
    s=s.replace('  '+w+'\n','')
    assert s.count(start)==s.count(end)==1 and w not in s
    if where=='before': return s.replace(start,'  '+w+'\n'+start)
    return s.replace(end,end+'\n  '+w)
for where in ['before','after']:
    run('touch-gesture-'+where,touch,lambda s:move(s,where))
Path('../order.json').write_text(json.dumps(cases,indent=2))
```

### Weitere Vergleichsfälle

In `start-cost` erkennt der Wächter die falsche Reihenfolge auf getrennten Zeilen im Test. Legt man dieselben zwei Anweisungen in eine lokale Funktion oder auf dieselbe Zeile, akzeptiert er beide Reihenfolgen. Ein Blockkommentar genügt ebenfalls, um den Dateitest zu erfüllen. Im Touch-Fall bleibt der zweite Test bewusst mit Warteaufruf erhalten. So prüft die Probe auch die Zuordnung zum ersten Test unabhängig von der Dateiprüfung.

```python
from pathlib import Path
exec(Path('../guard.py').read_text().split("run('original'")[0])
run('start-block-comment',start,lambda s:s.replace(w,'/* '+w+' */'))
run('start-remove-await',start,lambda s:s.replace(w,'pageAtRest(page);'))
def mixed(s,waitFirst):
    down='await page.mouse.down();'
    body=[w,down] if waitFirst else [down,w]
    assert s.count(down)==1 and s.count(w)==1
    code='async function pressStart(page: Page) {\n  '+'\n  '.join(body)+'\n}\n\n'
    return s.replace('  '+w+'\n','').replace(down,'await pressStart(page);').replace('test.afterEach(',code+'test.afterEach(')
run('wait-then-press',start,lambda s:mixed(s,True))
run('press-then-wait',start,lambda s:mixed(s,False))
# Same two statements at the same callsite, reversed, inline.
run('ordered-inline',start,lambda s:s.replace('  '+w+'\n','').replace('await page.mouse.down();',w+' await page.mouse.down();'))
run('reversed-inline',start,lambda s:s.replace('  '+w+'\n','').replace('await page.mouse.down();','await page.mouse.down(); '+w))
run('reversed-lines',start,lambda s:s.replace('  '+w+'\n','').replace('await page.mouse.down();','await page.mouse.down();\n    '+w))
# Keep the second test's wait so the file-level check cannot decide it.
def partial(s,first):
    return s.replace('  '+w+'\n','').replace('    const rows = [];','    '+first+'\n    const rows = [];').replace('  // across the block:', '  '+w+'\n  // across the block:')
run('touch-both',touch,lambda s:partial(s,w))
run('touch-void',touch,lambda s:partial(s,'void pageAtRest(page);'))
run('touch-comment',touch,lambda s:partial(s,'// '+w))
run('touch-block-comment',touch,lambda s:partial(s,'/* '+w+' */'))
Path('../adjacent.json').write_text(json.dumps(cases,indent=2))
```

## MT-I114

Separates Archiv mit `scripts` und `test-fixtures`. Die lokale Konfiguration `playwright.codex.config.ts` stammt unverändert aus [R643](maschinentag.r643.codex-probes.md). Der erste Browserlauf verwendet die fünf unveränderten Specs am Mock. Erst danach entstehen die beiden Varianten. Die eine vertauscht die zwei Entscheidungen im Helfer, die andere verzögert auf der leeren Seite nur die erste Frame-Anmeldung um 160 ms. Die echte Browseruhr läuft weiter. Die zwei roten Fälle im zweiten Lauf sind genau die vertauschten Prüfungen. Bei der verzögerten Anmeldung ergibt die Differenz von `blockEnd` und `start` in beiden Browsern rund 1.480 ms.

### ../variants.py

```python
from pathlib import Path
src=Path('e2e/pageRest.ts').read_text().splitlines(keepends=True)
assert 'now - t0 >= timeout' in src[45] and 'Math.min(' in src[46]
src[45],src[46]=src[46],src[45]
Path('e2e/pageRestSwap.ts').write_text(''.join(src))
spec=Path('e2e/pageRest.spec.ts').read_text()
Path('e2e/r645-swap.spec.ts').write_text(spec.replace('from "./pageRest"', 'from "./pageRestSwap"'))
# Delay only the first scheduling, then deliver ordinary browser frames.
late=spec.replace('if (!w.__obs.start) w.__obs.start = performance.now();','''if (!w.__obs.start) {
        w.__obs.start = performance.now();
        return window.setTimeout(() => window.requestAnimationFrame(f), 160);
      }''')
late=late.replace('      expect(o.blockEnd, "the block ran").not.toBeNull();','''      console.log("R645",JSON.stringify({o,fail:fail?.split("\\n")[0]}));
      expect(o.blockEnd, "the block ran").not.toBeNull();''')
Path('e2e/r645-delay.spec.ts').write_text(late)
```

### Lauf unter der Testsperre

```sh
set -eu
npm run build >../build.log 2>&1 || { tail -9 ../build.log; exit 1; }
npm test -- src/realTimeHolds.test.ts src/holdGesture.test.ts src/holdFill.test.ts >../units.log 2>&1 || { tail -14 ../units.log; exit 1; }
tail -5 ../units.log
REPORT=../base.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --workers=3 --retries=0 --project=e2e e2e/telemetry-metrics.spec.ts e2e/hold-stall-mouse.spec.ts e2e/hold-stall.spec.ts e2e/start-cost.spec.ts e2e/pageRest.spec.ts >../base.log 2>&1 || { tail -18 ../base.log; exit 1; }
tail -2 ../base.log
python3 ../variants.py
REPORT=../edge.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --workers=1 --retries=0 e2e/pageRest.spec.ts e2e/r645-swap.spec.ts e2e/r645-delay.spec.ts --grep "release past" >../edge.log 2>&1 || { grep -E 'R645|passed|failed|[✓✘]' ../edge.log | cut -c1-225; exit 1; }
```
