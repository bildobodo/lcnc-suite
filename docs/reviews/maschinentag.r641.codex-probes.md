# R641 · Belege je Halt beim Touch-Test und beim P3-Tipp

[Ergebnisse und Messwerte](maschinentag.r641.codex-evidence.json) für `db3ac2eb`. Der Build und die unveränderte Spec liefen im separaten Export. Die Varianten verwenden denselben Build und denselben lokalen Mock. Pro Lauf ein Chromium-Worker ohne Playwright-Retries. Die internen Wiederholungen der Spec stehen in den Annotationen.

## Proben

- Die sieben [R640-Varianten](maschinentag.r640.codex-probes.md) behalten die Namen und den 100-ms-Block vor dem ersten Bild der zweiten Geste. In der neuen Struktur wird die erste einzeln beendete Geste mit erfasst.
- `first-unproven` entzieht diesem einzelnen Abschluss die Lücke. `other-page` ändert die Seitenkennung der Ablehnung, `gap-string` wandelt die Lücke in Text um. `bad-fit` setzt bei der abgebrochenen zweiten Geste `reused` auf wahr.
- `mid-1` und `mid-2` blockieren im ersten Versuch den Hauptthread für 300 ms direkt nach der ersten bzw. zweiten Lesung. `zero` lässt den anfänglichen 100-ms-Block weg. `async` startet den zusätzlichen Block per Timer mit 2 ms Abstand. Die Messungen und Meldungen bleiben unverändert.
- Alle `tap`-Fälle blockieren im ersten Tipp 300 ms zwischen Drücken und Loslassen und warten auf den Wegfall von `holding`. `tap-real` belässt die Telemetrie unverändert. `tap-type` und `tap-page` verändern allein den Typ bzw. die Seite der ersten Stillstandsablehnung. `tap-gap` entfernt deren Lücke. `tap-missing` lässt die erste Füllungszeile mit Ende `stalled` vor der Testauswertung weg. Die spätere absichtlich ausgelöste Ablehnung bleibt jeweils unverändert.

`WIRE` zeigt empfangene Zeilen sowie die Fassung nach der Feldänderung. Bei `tap-missing` liegt die Filterung unmittelbar **nach** dem Mitschrieb von `WIRE`. `SAMPLE` enthält bei zwei Kontakten das beim Urteil verfügbare Paar mit den Bildlesungen. Die Erwartung bei einer beschädigten Meldung ist ein roter Test. Die Auswertung der Spec selbst ist in beiden Kopien unverändert.

## Wiederholen

Im temporären Export unter `lcnc-webui` mit installierten Abhängigkeiten und gemeinsamer Testsperre. Die Konfiguration als `playwright.codex.config.ts` und die Diffs als `../r641.diff` und `../extra.diff` speichern.

```ts
import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,workers:1,retries:0,webServer:undefined,reporter:[['list'],['json',{outputFile:process.env.REPORT}]]});
```

```sh
npm run build
REPORT=../baseline.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --no-deps --workers=1 --retries=0 e2e/telemetry-metrics.spec.ts
patch -o e2e/r641.spec.ts e2e/telemetry-metrics.spec.ts < ../r641.diff
patch -o e2e/r641-extra.spec.ts e2e/r641.spec.ts < ../extra.diff
REPORT=../probes.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --no-deps --workers=1 --retries=0 e2e/r641.spec.ts --grep 'R641 '
REPORT=../extra.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --no-deps --workers=1 --retries=0 e2e/r641-extra.spec.ts --grep 'R641 '
```

### r641.diff

```diff
--- e2e/telemetry-metrics.spec.ts
+++ e2e/r641.spec.ts
@@ -30 +30 @@
-async function capture(page: Page, fail = 0): Promise<{ events: Ev[]; failed: Ev[][] }> {
+async function capture(page: Page, fail = 0, variant = ""): Promise<{ events: Ev[]; failed: Ev[][] }> {
@@ -42,0 +43,12 @@
+    }
+    for (const e of batch.filter(x => x.kind === "hold.fill" || x.kind === "hold.refused")) {
+      const raw = {...e};
+      if(e.kind === "hold.refused" && e.why === "stalled") {
+        const prior = events.concat(batch.slice(0,batch.indexOf(e))).some(x => x.kind === "hold.refused" && x.why === "stalled");
+        if (variant === "other-type" || (variant === "tap-type" && !prior)) e.type = "other";
+        if (variant === "other-page") e.page = "other";
+        if (variant === "gap-string") e.gap_ms = String(e.gap_ms);
+        if (variant.endsWith("-unproven") || (variant === "two-one-gap" && prior) || (variant === "tap-gap" && !prior)) delete e.gap_ms;
+      }
+      if (e.kind === "hold.fill" && e.end === "stalled" && variant === "bad-fit") e.reused = true;
+      console.log("WIRE", JSON.stringify({raw,seen:e}));
@@ -80,2 +92,2 @@
-test("a refused hold reports its own gap for a stall, none for an early release", async ({ page }) => {
-  const { events } = await capture(page);
+for (const variant of ["tap-real","tap-type","tap-gap"]) test("R641 " + variant + " P3", async ({ page }) => {
+  const { events } = await capture(page, 0, variant);
@@ -96,0 +109,4 @@
+    if (attempt === 1) {
+      await block(page, 300);
+      await expect(btn).not.toHaveClass(/holding/);
+    }
@@ -194,2 +210,3 @@
-  const cases = [{ early: false, delay: 0 }, { early: false, delay: 100 }, { early: true, delay: 100 }];
-  for (const { early, delay } of cases) {
+  for (const variant of ["mid-1","mid-2","real","other-type","two-one-gap","late-unproven","normal-unproven","first-stall","limit","first-unproven","other-page","gap-string","bad-fit"]) {
+    const early = variant === "late-unproven" || variant === "two-one-gap";
+    const delay = 100;
@@ -197,2 +214,2 @@
-    test(`a second contact ${when} starts the fill again from empty${delay ? `, its first frame ${delay} ms late` : ""}; each hold reports once (F13, R635–R640)`, async ({ page }) => {
-      const { events } = await capture(page);
+    test(`R641 ${variant} a second contact ${when} starts the fill again from empty${delay ? `, its first frame ${delay} ms late` : ""}; each hold reports once (F13, R635–R640)`, async ({ page }) => {
+      const { events } = await capture(page, 0, variant);
@@ -262 +279 @@
-        await page.evaluate((delay) => {
+        await page.evaluate(({delay, stopAt}) => {
@@ -297,0 +315,4 @@
+              if (4 - k === stopAt) {
+                const t0 = performance.now();
+                while (performance.now() - t0 < 300) {}
+              }
@@ -301 +322 @@
-        }, delay);
+        }, {delay, stopAt: attempt === 1 && variant.startsWith("mid-") ? Number(variant.slice(4)) : 0});
@@ -303 +324,5 @@
-        if (!early) {
+        if (attempt === 1 && ["first-stall","two-one-gap","first-unproven"].includes(variant)) {
+          await block(page, 300);
+          await expect(btn).not.toHaveClass(/holding/);
+        }
+        if (!early || (attempt === 1 && variant === "late-unproven")) {
@@ -331,0 +357,4 @@
+        if ((attempt === 1 && !variant.startsWith("first-") && !variant.startsWith("mid-")) || variant === "limit") {
+          await block(page, 300);
+          await expect(btn).not.toHaveClass(/holding/);
+        }
@@ -337,0 +367 @@
+        console.log("SAMPLE",ctx);
```

### extra.diff

```diff
--- e2e/r641.spec.ts
+++ e2e/r641-extra.spec.ts
@@ -49 +49 @@
-        if (variant === "other-page") e.page = "other";
+        if (variant === "other-page" || (variant==="tap-page" && !prior)) e.page = "other";
@@ -56 +56,2 @@
-    events.push(...batch);
+    const priorStall = events.some(e => e.kind === "hold.refused" && e.why === "stalled");
+    events.push(...batch.filter(e => !(variant === "tap-missing" && !priorStall && e.kind === "hold.fill" && e.end === "stalled")));
@@ -92 +93 @@
-for (const variant of ["tap-real","tap-type","tap-gap"]) test("R641 " + variant + " P3", async ({ page }) => {
+for (const variant of ["tap-page","tap-missing"]) test("R641 " + variant + " P3", async ({ page }) => {
@@ -210,3 +211,3 @@
-  for (const variant of ["mid-1","mid-2","real","other-type","two-one-gap","late-unproven","normal-unproven","first-stall","limit","first-unproven","other-page","gap-string","bad-fit"]) {
-    const early = variant === "late-unproven" || variant === "two-one-gap";
-    const delay = 100;
+  for (const variant of ["mid-zero-1","mid-zero-2","mid-async-1","mid-async-2","mid-zero-async-2"]) {
+    const early = false;
+    const delay = variant.includes("zero") ? 0 : 100;
@@ -279 +280 @@
-        await page.evaluate(({delay, stopAt}) => {
+        await page.evaluate(({delay, stopAt, later}) => {
@@ -316,2 +317,3 @@
-                const t0 = performance.now();
-                while (performance.now() - t0 < 300) {}
+                const stall = () => { const t0 = performance.now(); while (performance.now() - t0 < 300) {} };
+                if (later) setTimeout(stall, 2);
+                else stall();
@@ -322 +324 @@
-        }, {delay, stopAt: attempt === 1 && variant.startsWith("mid-") ? Number(variant.slice(4)) : 0});
+        }, {delay, stopAt: attempt === 1 && variant.startsWith("mid-") ? Number(variant.slice(-1)) : 0, later: variant.includes("async")});
```
