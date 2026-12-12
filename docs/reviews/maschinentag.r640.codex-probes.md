# R640 · Stillstand im F13-Touch-Test

[Messwerte](maschinentag.r640.codex-evidence.json) für `fdfd0227`. Chromium mit einem Worker am lokalen Mock. Der Build und die drei Originalfälle liefen vor dem Erstellen der Testkopie. Playwright selbst wiederholt keinen der Fälle. Die internen Versuche des Tests sieht man unter `SAMPLE`. Die Einträge unter `WIRE` zeigen die empfangene Meldung (`raw`) und die dem Test übergebene Fassung (`seen`). Der Ausschnitt aus `mg-f13-1` stammt aus dem Fehlertext des Playwright-Berichts. Er enthält nur die Füllungsmeldungen.

## Prüfprinzip

Alle Varianten verwenden zwei CDP-Kontakte und den 100-ms-Block der Spec. Ein zusätzlicher 300-ms-Block während des Haltens löst den echten Stillstand der Geste aus. Anschließend wartet die Probe auf das Ende der Klasse `holding`, bevor sie den Kontakt löst. Damit kann das Loslassen dem Beobachter nicht zuvorkommen. Die Prüfung der Belege und die Entscheidung über die Wiederholung bleiben unverändert.

| Variante | Gezielte Abweichung |
| --- | --- |
| `real` | Erster Versuch mit Stillstand der zweiten Geste und vollständigem Beleg |
| `other-type` | Gleicher Stillstand, allein `hold.refused.type` auf `other` gesetzt |
| `two-one-gap` | Beide Gesten stehen still, allein der zweiten Ablehnung fehlt `gap_ms` |
| `late-unproven` | Im frühen Fall verfehlt der erste Versuch das Zeitfenster für `pending`. Der zweiten Ablehnung fehlt `gap_ms` |
| `normal-unproven` | Gleicher fehlender Wert bei der laufenden ersten Füllung im regulären Fall |
| `first-stall` | Stillstand bei der ersten Berührung vor dem Warten auf 120 ms Animationszeit. Die Telemetrie bleibt unverändert |
| `limit` | Gültiger Beleg in jedem Versuch, um die Obergrenze zu prüfen |

## Wiederholen

In einem temporären Export unter `lcnc-webui` mit installierten Abhängigkeiten unter der gemeinsamen Testsperre arbeiten. Der lokale Mock bedient den Build. Eine separate Vorschau ist dafür entbehrlich. Diese Datei als `playwright.codex.config.ts` speichern.

```ts
import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,workers:1,retries:0,webServer:undefined,reporter:[['list'],['json',{outputFile:process.env.REPORT}]]});
```

Den folgenden Diff als `../r640.diff` speichern. Die absichtlich roten Fälle führen beim zweiten Playwright-Aufruf zu einem Fehlerstatus.

```sh
npm run build
REPORT=../baseline.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --no-deps --workers=1 --retries=0 e2e/telemetry-metrics.spec.ts --grep 'second contact'
patch -o e2e/r640.spec.ts e2e/telemetry-metrics.spec.ts < ../r640.diff
REPORT=../probes.json node node_modules/@playwright/test/cli.js test -c playwright.codex.config.ts --project=e2e --no-deps --workers=1 --retries=0 e2e/r640.spec.ts --grep 'R640 '
```

```diff
--- e2e/telemetry-metrics.spec.ts
+++ e2e/r640.spec.ts
@@ -29,3 +29,3 @@
  *  first n POSTs with a 500 (the transport's loss). */
-async function capture(page: Page, fail = 0): Promise<{ events: Ev[]; failed: Ev[][] }> {
+async function capture(page: Page, fail = 0, variant = ""): Promise<{ events: Ev[]; failed: Ev[][] }> {
   const events: Ev[] = [];
@@ -42,2 +42,10 @@
       return;
+    }
+    for (const e of batch.filter(x => x.kind === "hold.fill" || x.kind === "hold.refused")) {
+      const raw = {...e};
+      if(e.kind === "hold.refused" && e.why === "stalled") {
+        if (variant === "other-type") e.type = "other";
+        if (variant.endsWith("-unproven") || (variant === "two-one-gap" && events.concat(batch.slice(0,batch.indexOf(e))).some(x => x.kind === "hold.refused" && x.why === "stalled"))) delete e.gap_ms;
+      }
+      console.log("WIRE", JSON.stringify({raw,seen:e}));
     }
@@ -178,7 +186,8 @@
   };
-  const cases = [{ early: false, delay: 0 }, { early: false, delay: 100 }, { early: true, delay: 100 }];
-  for (const { early, delay } of cases) {
+  for (const variant of ["real", "other-type", "two-one-gap", "late-unproven", "normal-unproven", "first-stall", "limit"]) {
+    const early = variant === "late-unproven" || variant === "two-one-gap";
+    const delay = 100;
     const when = early ? "before the first hold's fill has started" : "on a running hold";
-    test(`a second contact ${when} starts the fill again from empty${delay ? `, its first frame ${delay} ms late` : ""}; each hold reports once (F13, R635–R637)`, async ({ page }) => {
-      const { events } = await capture(page);
+    test(`R640 ${variant} a second contact ${when} starts the fill again from empty${delay ? `, its first frame ${delay} ms late` : ""}; each hold reports once (F13, R635–R637)`, async ({ page }) => {
+      const { events } = await capture(page, 0, variant);
       await open(page);
@@ -235,3 +244,7 @@
         await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: pts.slice(0, 1) });
-        if (!early) {
+        if (attempt === 1 && ["first-stall","two-one-gap"].includes(variant)) {
+          await block(page, 300);
+          await expect(btn).not.toHaveClass(/holding/);
+        }
+        if (!early || (attempt === 1 && variant === "late-unproven")) {
           // the first hold's fill well under way (its hold alive: before the fire)
@@ -247,2 +260,6 @@
         r = await page.evaluate(() => (window as unknown as { __f13: Probe }).__f13);
+        if ((attempt === 1 && variant !== "first-stall") || variant === "limit") {
+          await block(page, 300);
+          await expect(btn).not.toHaveClass(/holding/);
+        }
         await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
@@ -264,2 +281,3 @@
         const proven = !pageStalled && (!early || (r.pre?.pending === true && first.fit === "none"));
+        console.log("SAMPLE", JSON.stringify({variant, attempt, pre:r.pre, first:first.end, firstFit:first.fit, second:second.end, pageStalled, proven}));
         if (proven) {
```
