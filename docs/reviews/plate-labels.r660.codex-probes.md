# R660 · Offline-Nachprüfung der Schilder

Stand `39e6afaf`, Node 22.23.2, Vitest 4.1.8. [Ergebnisse](plate-labels.r660.codex-evidence.json).
Kein Browser, keine GPU, kein Gateway.

## Schrift und Nachbartests

Aus dem archivierten Stand in `lcnc-webui` mit den installierten Abhängigkeiten und einem Worker.

```sh
node node_modules/vitest/vitest.mjs run --no-cache --maxWorkers=1 \
  src/viewer/labelPlate.test.ts src/viewer/toolsetterMarker.test.ts \
  src/viewer/renderBound.test.ts src/viewer/labelFont.test.ts
```

- Basis `bb6259ae`, nur `labelFont.test.ts` · 1/1 grün.
- Kopf `39e6afaf` · 54/55 grün. Fehler in `labelFont.test.ts:29` mit `expected [ './labelPlate.ts:164' ] to deeply equal []`.
- Vergleich in einer separaten Kopie · 55/55 grün. In `viewer/labelPlate.ts` die Konstante
  `LABEL_FONT_URL` aus `./labelFont` importieren, das Argument `font: string` streichen und
  `t.font = LABEL_FONT_URL;` setzen. In `ThreeViewer.vue` das Argument und den Import entfernen,
  im Aufruf der Test-Fixture in `labelPlate.test.ts` das Argument entfernen. Der Schrifttest bleibt unverändert.

## Wiederholung der R658-Gegenproben

Der Adapter liest den [R658-Aufbau](plate-labels.r658.codex-probes.md) und die Ausschnitte
aus dem aktuellen Viewer und der Spec. Die Zeilennummern gelten für `39e6afaf`.
In `lcnc-webui` ausführen. Der zweite Lauf entfernt nur im Speicher den Aufruf von
`ensurePlate` in der Platzierung.

```sh
plate_review_source() {
  sed -n '/^```js$/,/^```$/p' ../docs/reviews/plate-labels.r660.codex-probes.md | sed '1d;$d'
}
plate_review_source | node -
plate_review_source | node - --omit
```

`states` enthält je Zeile den Schritt, `shown`, die Annahme durch die Geometrieprüfung
und die Annahme durch die exakte Prüfung. Die Probe führt `_drawFrame` mit einem
Renderer-Ersatz aus. Bei Kontextverlust zählt der Ersatz keinen Render, entsprechend
`three/src/renderers/WebGLRenderer.js:1603`. Das prüft die Diagnose, keine GPU-Ausgabe.
`rebuild` liest dieselbe Szene einmal mit gleichem und einmal mit neuerem Zeitstempel.
Die Ersatzfunktion wertet die Poll-Bedingungen einzeln aus, ohne zu warten.
Die Messdatei enthält die geänderten Gruppen und die Kontrolle ohne `ensurePlate`.
Die übrigen Gruppen wurden mit R658 auf Gleichheit geprüft.

```js
// R660, run from lcnc-webui at 39e6afaf, using the R658 harness in the repository.
const fs = require("node:fs");
const original = fs.readFileSync("../docs/reviews/plate-labels.r658.codex-probes.md","utf8")
  .split("\x60\x60\x60js\n")[1].split("\n\x60\x60\x60")[0];
const spec = fs.readFileSync("e2e/labels.viewer.spec.ts","utf8").split("\n");
const probe = original
  .replace("const lines = (a,b) => vue.slice(a-1,b)", "const lines = (a,b) => vue.slice(a+2,b+3)")
  .replace("lines(2498,2551)", "lines(2498,2554)")
  .replace("lines(6097,6101)", "lines(6102,6107)")
  .replace("lines(5984,5984)", "lines(5988,5988)")
  .replace("const _needsRender", "let _needsRender")
  .replace("_drawnPrepSerial=0;", "_drawnPrepSerial=0,_skippedPrepSerial=0;")
  .replace("const f16={decision,drawn:diag.getLabelBoxes().drawn,", "const f16={decision,shown:diag.getLabelBoxes().shown,")
  .replace("// Exercise all eight", [
    'const accept=(r,exact)=>{'+spec[91]+'};',
    'const states=[];',
    'function measure(name){const r=diag.getLabelBoxes(); states.push([name,r.shown,accept(r,false),accept(r,true)]);}',
    'measure("skip"); _poseDirty=true; measure("dirty"); _poseDirty=false;',
    '_needsRender=true; measure("request"); _needsRender=false;',
    '_prepSerial++; measure("prepared");',
    'let lost=false, rendered=0, _glCalls=0, _glLines=0; const _lagProbe=null,_frameProbe=null,_drawn=ref,_clipChainNow=[],recordRender=()=>{};',
    'el.width=1200; el.height=800; _drawStats.draws=0;',
    'Object.assign(renderer,{getContext:()=>({isContextLost:()=>lost}),render:()=>{if(!lost)rendered++;},info:{render:{}}});',
    fs.readFileSync("src/ThreeViewer.vue","utf8").split("\n").slice(6096,6133).join("\n"),
    '_drawFrame();',
    'measure("draw"); _prepSerial++; skip("none"); measure("second skip");',
    'lost=true; _onViewerContextLost(); measure("lost after skip"); _prepSerial++; _drawFrame(); measure("lost after render call");',
    'const context={reported:_drawStats.draws,rendered};',
    '// Exercise all eight'].join("\n"))
  .replace("async function unchangedScene()", "async function unchangedScene(stamp)")
  .replace("expect.poll=fn=>({", "const init=async()=>{window.__viewerDiag.timestamp=stamp;};expect.poll=fn=>({toBeGreaterThan:async n=>values.push((await fn())>n),")
  .replace(".slice(301,313)", ".slice(304,320)")
  .replace("parts:values[0],program:values[1],g54LaidOut:values[2],g54Absent:values[3]", "newer:values[0],parts:values[1],program:values[2],g54LaidOut:values[3],g54Absent:values[4]")
  .replace("unchangedScene().then", "Promise.all([unchangedScene(1),unchangedScene(2)]).then")
  .replace("edges,f16,every", "edges,f16,states,context,every")
  .replace("const out=ts.transpileModule(src,", "const out=ts.transpileModule(process.argv.includes('--omit') ? src.replace('ensurePlate(t); t.visible', 't.visible') : src,");
new Function("require", probe)(require);

```
