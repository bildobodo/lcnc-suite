# R859 · Poller, Jog-Test und Messbelege

Stand `149de3a5090b0728e9eb98ad2493b75734e7204c`. Der gemeinsame Vorgänger mit `origin/development` im lokalen Repository war `aa05002dceddaf8c53ba2cba5b47cdea28f1d516`. Dazwischen liegen 25 Commits. Von `18459237` bis zum Kopf änderte sich ausschließlich `lcnc-webui/e2e/status-truth.spec.ts`.

## MT-I375

Im temporären Export des Kopfes den [ersten Python-Block aus R858](maschinentag.r858.codex-probes.md) als `lcnc-gateway/test_r858.py` abgelegt. In der Gateway-Testumgebung mit Fake-Bindung ausgeführt.

```sh
python -B -m pytest -p no:cacheprovider -q -o addopts= --tb=short \
  lcnc-gateway/test_r858.py \
  lcnc-gateway/test_rfl_spindle_gateway.py::TestAPageEndsThePauseWithoutOne \
  lcnc-gateway/test_calc_lifetime_gateway.py::TheObserverOwnsTheAction::test_the_handler_return_is_no_end_and_the_proof_is
```

Ergebnis `5 passed, 2 subtests passed in 2.30s`. Die Gegenprobe aus R858 sah keine zusätzliche Pause. Die dortige Beobachtung zum alten ersten Bild bleibt gültig.

## MT-I376 und MT-I377

Die Probe führt den Abschnitt ab `const stood =` samt originalem Testkörper in Node aus. Uhr, DOM-Benachrichtigungen, Mock-Befehle und Maus sind kontrollierte Eingaben. Pro Runde ändern sich die Werte alle 20 ms, wahlweise mit zusätzlichen 900 ms beim ersten Schritt. Die Befehlsliste wird wie bei `open` zurückgesetzt. Die Probe testet die Entscheidung über diese Verläufe. Sie simuliert keine Maschinenbewegung und sagt nichts über die Häufigkeit solcher Verläufe aus.

Die Kontrollfassung prüft beim Verwerfen nach dem Loslassen noch `ended()` und scheitert bei einer dritten Lücke. Die Zahl hinter dem Ergebnis gibt die letzte ausgeführte Runde an.

| Verlauf | Kopf | Kontrolle |
|---|---|---|
| Durchgehend lebendig, Ende beim Loslassen | PASS 1 | PASS 1 |
| Frühes Ende bei lebendiger Anzeige | FAIL 1 | FAIL 1 |
| Eine Lücke mit Ende, danach sauber | PASS 2 | PASS 2 |
| Drei Lücken, je ein frühes Ende | FAIL 3 | FAIL 3 |
| Drei Lücken, Ende jeweils erst beim Loslassen | **PASS 3** | FAIL 3 |
| Lücke und zweiter Start in Runde 1, danach sauber | **PASS 2** | FAIL 1 |
| Lücke und doppeltes Ende in Runde 1, danach sauber | **PASS 2** | FAIL 1 |

Reproduktion im Stamm des Kandidaten als `NODE_PATH="$PWD/lcnc-webui/node_modules" node /tmp/r859.cjs` mit folgendem Inhalt.

```js
const fs = require('node:fs'), assert = require('node:assert/strict');
const ts = require('typescript');
const file = fs.readFileSync('lcnc-webui/e2e/status-truth.spec.ts','utf8');
const src = file.slice(file.indexOf('const stood ='), file.indexOf('// Codex R808 MT-I291'));
const check = src.replace(
  'if (still > 350 && round < 3) continue;',
  'if (still > 350) { await ended(); if (round === 3) throw new Error("no live round"); continue; }'
);
let code;
async function run(rounds) {
  let callback, time=0, n=-1, cmds, mutation;
  function test(_,body) { callback = body; }
  test.setTimeout = () => {};
  const win = {}, clock = {now: () => time};
  class Observer { constructor(f){mutation=f} observe(){} }
  const page = {locator: () => ({evaluate: fn=>fn({})}), evaluate:fn=>fn(),
    mouse: {up:()=>{if (!cmds.includes('jog_lease_end')) cmds.push('jog_lease_end')}}};
  const actions = {
    test, Date:clock, performance:clock, window:win, MutationObserver:Observer,
    open:()=>{n++;cmds=[]}, press:()=>cmds.push('jog_cont'),
    started:()=>assert.deepEqual(cmds,['jog_cont']),
    move: x=>{ if (x===0) {time+=rounds[n][0]; cmds.push(...rounds[n].slice(1));}
               time+=20; mutation(); },
    names:()=>cmds.slice(), expect:got=>({toEqual:want=>assert.deepEqual(got,want)}),
    ended:()=>assert.deepEqual(cmds,['jog_cont','jog_lease_end'])
  };
  Function(...Object.keys(actions),code)(...Object.values(actions));
  try {await callback({page}); return 'PASS '+(n+1);}
  catch(e) {if (e.code !== 'ERR_ASSERTION' && e.message !== 'no live round') throw e; return 'FAIL '+(n+1);}
}
(async()=>{
 const normal=[0], early=[0,'jog_lease_end'], delayed=[900,'jog_lease_end'];
 for(const [variant, source] of Object.entries({head:src, control:check})) {
 code = ts.transpile(source, {target: ts.ScriptTarget.ES2022});
 for(const [key,rounds] of Object.entries({
   clean:[normal], stop:[early], retry:[delayed,normal],
   stopped3:[delayed,delayed,delayed], noValidRound:[[900],[900],[900]],
   secondStart:[[900,'jog_lease_end','jog_cont'],normal], extraEnd:[[900,'jog_lease_end','jog_lease_end'],normal]
 })) console.log(variant,key,await run(rounds));
 }
})();
```

## CI und native Messung

Im [CI-Lauf 52203071598](https://github.com/bildobodo/lcnc-suite/actions/runs/52203071598) sind Backend und Frontend rot. Das GitHub-Artefakt `frontend-test-evidence` (18020811421) enthält den Trace unter `lcnc-webui/test-results/status-truth-a-moving-axis-522f3-six-seconds-nothing-ends-it-e2e/trace.zip`. Die Fehlermeldung nennt genau `jog_cont` und `jog_lease_end`.

- `0-trace.trace` hat 113 `screencast-frame`-Einträge. Größter Abstand 7059829,991 bis 7063539,012 ms, also 3709,021 ms.
- `test.trace` hat zwischen dem Ende von `expect@57` und dem Beginn von `expect@62` 7689,531 ms. Der Abstand umfasst Bewegungsschleife und Befehlsabfrage. Einzelne Zugriffe auf `/ctl` sind in diesem Browser-Trace nicht aufgeschlüsselt. `e2e/ctl.ts:16–22` verwendet dafür WebSockets im Testprozess.
- `0-trace.network` enthält während der Bildlücke einen Eintrag für `/telemetry` ab 7062319,086 ms mit 1204,769 ms Dauer. Eine Störung ist plausibel. Welcher Prozess wann nicht mehr lief, bleibt offen.

Für die verschränkte Serie habe ich unter `~/claude-work/status-truth/native/runs/28T045012` bis `28T050223` je `report.json` und `logs/trace.ndjson` ausgewertet. Jeweils den ersten `write.slow` mit `op=state reset`, das erste `estop.reset_outcome` und den Abstand der ersten `ws.connect.accept` und `kins_mode.commands` nach `t_mono_ms` genommen.

| Stand | bestätigte Resets | Aufruf in ms | Abstand in ms |
|---|---:|---:|---:|
| `18459237` | 15/15 | 71,8–126,0 | 62,4–84,0 |
| `fb3b0406` | 6/6 | 50,8–128,6 | 63,2–530,8 |

`~/claude-work/live-tier/r712b-last-screen-20261228T043429` dokumentiert den 522,1-ms-Aufruf an `a0c8b9e6`. Der Bericht in `r712b-last-screen-20261228T050301` nennt ausdrücklich `18459237`, PASS und `last-screen-back` mit 103,967 ms. Die 88 älteren Starts habe ich nicht nachgezählt. Kein eigener Browser-, VM- oder Gate-Lauf.
