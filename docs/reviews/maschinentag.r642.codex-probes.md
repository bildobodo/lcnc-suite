# R642 · Gegenproben zur Zuordnung der Stillstandsmeldung

[Ergebnisse](maschinentag.r642.codex-evidence.json) an `4d7a9599`. Chromium am lokalen Mock, ein Worker, keine Wiederholung durch Playwright. Ein interner Neuversuch der Spec steht in den Annotationen der jeweiligen Variante. Der unveränderte Build lief vor dem Erstellen der Testkopie.

## Was die Varianten ändern

- Beim ersten P3-Tipp lässt die Sonde die Seite zwischen Drücken und Loslassen 300 ms stillstehen. `tap-real` belässt beide Zeilen. `tap-type` und `tap-page` ändern das jeweilige Feld der Ablehnung. `tap-gap` entfernt die Lücke und `tap-string` gibt sie als Text wieder. `tap-missing` entfernt die Füllungszeile und `tap-no-refusal` die Ablehnung. `tap-no-pages` entfernt die Seitenkennung auf beiden Zeilen.
- Die [sieben Touch-Varianten aus R640](maschinentag.r640.codex-probes.md) und die Zusatzfälle `first-unproven`, `other-page`, `gap-string` und `bad-fit` aus [R641](maschinentag.r641.codex-probes.md) behalten ihre Bedeutung.
- `mid-1`, `mid-2` und `mid-zero-2` blockieren nach der ersten bzw. zweiten Lesung. Bei `zero` entfällt die erste Verzögerung von 100 ms.
- Für `past-end` hat die zweite Geste einen nachgewiesenen Stillstand. Die letzte Lesung erhält künstlich den Zustand nach dem Ende des Halts. `bad-final` setzt dieselbe Lesung in einem regulären Abschlussversuch ein. `bad-held` setzt die erste Lesung während des Haltens auf 75 % und erzeugt anschließend einen belegten Stillstand. Diese drei Varianten ändern nur die erfassten Messdaten bzw. den Zeitpunkt der Blockade. Die Urteilslogik in der Spec bleibt unverändert.

`WIRE` enthält die empfangenen Zeilen und die an die Auswertung übergebenen Werte. Eine entfernte Zeile erscheint als `seen: null`. `SAMPLE` zeigt die Ablesungen und Abschlüsse je Versuch mit zwei Kontakten.

## Wiederholen

In einem temporären Export unter `lcnc-webui` mit installierten Abhängigkeiten unter der gemeinsamen Testsperre ausführen. Die folgende Konfiguration als `playwright.codex.config.ts` und den Diff als `../r642.diff` speichern.

```ts
import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,workers:1,retries:0,webServer:undefined,reporter:[['list'],['json',{outputFile:process.env.REPORT}]]});
```

```sh
npm run build
REPORT=../baseline.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --no-deps --workers=1 --retries=0 e2e/telemetry-metrics.spec.ts
patch -o e2e/r642.spec.ts e2e/telemetry-metrics.spec.ts < ../r642.diff
REPORT=../probes.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --no-deps --workers=1 --retries=0 e2e/r642.spec.ts --grep 'R642 '
```

Der zweite Playwright-Aufruf enthält absichtlich rote Fälle. Die unabhängige Kontrolle lief in einer separaten Kopie mit `npm test -- src/ws/telemetry.test.ts`. Der zweite Unit-Lauf entfernt ausschließlich die Zeile `page: _PAGE_ID,` aus dem Ereignis in `emitTelemetry` (`src/ws/telemetry.ts:49`).

```diff
--- e2e/telemetry-metrics.spec.ts
+++ e2e/r642.spec.ts
@@ -30 +30 @@
-async function capture(page: Page, fail = 0): Promise<{ events: Ev[]; failed: Ev[][] }> {
+async function capture(page: Page, fail = 0, variant = ""): Promise<{ events: Ev[]; failed: Ev[][] }> {
@@ -44 +44,16 @@
-    events.push(...batch);
+    const priorStall = events.some(e => e.kind === "hold.refused" && e.why === "stalled");
+    const omit = (e: Ev) => !priorStall && ((variant === "tap-missing" && e.kind === "hold.fill" && e.end === "stalled") || (variant === "tap-no-refusal" && e.kind === "hold.refused" && e.why === "stalled"));
+    for (const e of batch.filter(x => x.kind === "hold.fill" || x.kind === "hold.refused")) {
+      const raw = {...e};
+      if(e.kind === "hold.refused" && e.why === "stalled") {
+        const prior = events.concat(batch.slice(0,batch.indexOf(e))).some(x => x.kind === "hold.refused" && x.why === "stalled");
+        if (variant === "other-type" || (variant === "tap-type" && !prior)) e.type = "other";
+        if (variant === "other-page" || (variant==="tap-page" && !prior)) e.page = "other";
+        if (variant === "gap-string" || (variant==="tap-string" && !prior)) e.gap_ms = String(e.gap_ms);
+        if (variant.endsWith("-unproven") || (variant === "two-one-gap" && prior) || (variant === "tap-gap" && !prior)) delete e.gap_ms;
+      }
+      if (e.kind === "hold.fill" && e.end === "stalled" && variant === "bad-fit") e.reused = true;
+      if (variant === "tap-no-pages" && !priorStall) delete e.page;
+      console.log("WIRE", JSON.stringify({raw,seen:omit(e) ? null : e}));
+    }
+    events.push(...batch.filter(e=>!omit(e)));
@@ -102,2 +117,2 @@
-test("a refused hold reports its own gap for a stall, none for an early release", async ({ page }) => {
-  const { events } = await capture(page);
+for (const variant of ["tap-real","tap-type","tap-gap","tap-page","tap-missing","tap-no-refusal","tap-string","tap-no-pages"]) test("R642 " + variant + " P3", async ({ page }) => {
+  const { events } = await capture(page, 0, variant);
@@ -118,0 +134,4 @@
+    if (attempt === 1) {
+      await block(page, 300);
+      await expect(btn).not.toHaveClass(/holding/);
+    }
@@ -218,2 +237,3 @@
-  const cases = [{ early: false, delay: 0 }, { early: false, delay: 100 }, { early: true, delay: 100 }];
-  for (const { early, delay } of cases) {
+  for (const variant of ["mid-1","mid-2","mid-zero-2","past-end","bad-held","bad-final","real","other-type","two-one-gap","late-unproven","normal-unproven","first-stall","limit","first-unproven","other-page","gap-string","bad-fit"]) {
+    const early = variant === "late-unproven" || variant === "two-one-gap";
+    const delay = variant.includes("zero") ? 0 : 100;
@@ -221,2 +241,2 @@
-    test(`a second contact ${when} starts the fill again from empty${delay ? `, its first frame ${delay} ms late` : ""}; each hold reports once (F13, R635–R640)`, async ({ page }) => {
-      const { events } = await capture(page);
+    test(`R642 ${variant} a second contact ${when} starts the fill again from empty${delay ? `, its first frame ${delay} ms late` : ""}; each hold reports once (F13, R635–R640)`, async ({ page }) => {
+      const { events } = await capture(page, 0, variant);
@@ -274 +294 @@
-        await page.evaluate((delay) => {
+        await page.evaluate(({delay, stopAt}) => {
@@ -309,0 +330,4 @@
+              if (4 - k === stopAt) {
+                const t0 = performance.now();
+                while (performance.now() - t0 < 300) {}
+              }
@@ -313 +337 @@
-        }, delay);
+        }, {delay, stopAt: attempt === 1 && variant.startsWith("mid-") ? Number(variant.slice(-1)) : 0});
@@ -315 +339,5 @@
-        if (!early) {
+        if (attempt === 1 && ["first-stall","two-one-gap","first-unproven"].includes(variant)) {
+          await block(page, 300);
+          await expect(btn).not.toHaveClass(/holding/);
+        }
+        if (!early || (attempt === 1 && variant === "late-unproven")) {
@@ -343,0 +372,4 @@
+        if ((attempt === 1 && !variant.startsWith("first-") && !variant.startsWith("mid-") && variant !== "bad-final") || variant === "limit") {
+          await block(page, 300);
+          await expect(btn).not.toHaveClass(/holding/);
+        }
@@ -348,0 +381,2 @@
+        if (attempt===1 && (variant==="past-end" || variant==="bad-final")) Object.assign(r.reads[2]!, {held:false, tf:"none", scale:NaN});
+        if (attempt===1 && variant==="bad-held") r.reads[0]!.scale = 0.75;
@@ -349,0 +384 @@
+        console.log("SAMPLE",ctx);
```
