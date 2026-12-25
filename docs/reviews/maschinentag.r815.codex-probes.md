# R815 · Abbruch und späte Kameraantwort · 25. Dezember 2026

`15c5462737675ee9d72556127ba2e243d89d401b` im temporären Git-Auszug, vorhandenes `dist` des zugehörigen Worktrees, lokaler Mock, ein Worker unter der gemeinsamen Testsperre. Chromium und Firefox 160 ohne WebGL im Firefox-Kern. Im Produktbaum blieb alles unverändert.

## Gegenprobe zum vereinbarten Verhalten

[CAM v2 §5.3–5.4](maschinentag.r548.plan-cam-v2.md) verlangt sowohl den Abbruch der Abfrage als auch das Verwerfen einer verspäteten Antwort. Für die Gegenprobe blieben der Abbruch, die Anfrage und die Zeitgrenzen des Produkts erhalten. Nur in einer zweiten Kopie des gebauten Viewers entfielen **zusammen** die beiden Vergleiche in `src/CameraPip.vue:238–242`. Das entspricht dieser Änderung in `runPoll`.

```diff
-  if (s !== session) return;
-  if (!cur || cur.id !== id) {
+  if (!cur) {
     schedulePoll(0);
     return;
   }
```

| Fall | Chromium | Firefox |
|---|---|---|
| Kandidat, Test ab `camera.spec.ts:212` | grün | grün |
| Beide Vergleiche entfernt, derselbe Test | **grün** | **grün** |
| Kandidat, bereits gelesene Antwort verspätet | grün | grün |
| Beide Vergleiche entfernt, bereits gelesene Antwort verspätet | **rot**, alte Störmeldung | **rot**, alte Störmeldung |

Im ersten Fall endet die erste Statusabfrage im HTTP-Protokoll mit `net::ERR_ABORTED` (Chromium, 0.16) bzw. `NS_BINDING_ABORTED` (Firefox, 0.17). Das Mock-Replay verzeichnet für die abgebrochene Abfrage keinen Antwortstatus. Im zweiten Fall passiert dasselbe. `camHeld` verliert den Eintrag beim Schließen der Antwort. Bei der anschließenden Freigabe kehrt `answer()` wegen `res.destroyed` zurück.

In der Zusatzprobe kommt auf beiden Browsern zum ersten Viewer ein echter HTTP-Erfolg mit `stuck`. Die Seite hat den Körper vollständig gelesen, nur die Rückgabe aus `json()` ist noch offen. Beide Läufe am Kandidaten zeigten nur `Camera status unknown` und `Camera connecting`. Mit dem Mutanten erschien jeweils zusätzlich **Camera source stuck — restart LinuxCNC** beim zweiten Viewer. Der Test scheiterte an der verbotenen Zeile.

## Aufbau im temporären Test

Die Probe nutzt die vorhandenen Helfer aus `camera.spec.ts`. Der folgende Ausschnitt zeigt die zusätzliche Synchronisation in JavaScript. Die drei Eigenschaften auf `window` leben nur in der eigenen Testseite. Das ursprüngliche `json()` wird vor der Sperre vollständig abgewartet. Der Abbruch kann den Körper dann nicht mehr verwerfen. Keine globale Zeitfunktion wird verändert.

```js
await page.addInitScript(() => {
  const json = Response.prototype.json;
  Response.prototype.json = async function () {
    const body = await json.call(this);
    const url = new URL(this.url, location.href);
    if (url.pathname === "/camera/status" && body?.state === "stuck" && !window.__first) {
      window.__first = url.searchParams.get("viewer");
      await new Promise(resolve => { window.__resume = resolve; });
      window.__delivered = true;
    }
    return body;
  };
});
await openApp(page);
await cam({ statusNext: [{ body: {
  configured: true, state: "stuck", viewers: 1, frame_age_s: null,
  reader: "mjpeg", fps_cap: 10, viewer: { state: "active", send_age_s: 0 }
} }] });
await showCamera(page);
await recordLines(page);
await expect.poll(() => page.evaluate(() => !!window.__resume)).toBe(true);
const first = await page.evaluate(() => window.__first);
expect(first).toBe(open(await ledger())[0].viewer);
await page.getByRole("button", { name: "Close camera" }).click();
await page.getByRole("button", { name: "Show camera", exact: true }).click();
await showing(page);
const second = open(await ledger())[0].viewer;
expect(second).not.toBe(first);
await page.evaluate(() => window.__resume());
await expect.poll(() => page.evaluate(() => window.__delivered)).toBe(true);
await expect.poll(async () => (await cam()).statusLog.filter(e => e.viewer === second).length)
  .toBeGreaterThan(1);
expect(await linesSeen(page)).not.toContain(LINES.stuck);
expect(open(await ledger()).map(e => e.viewer)).toEqual([second]);
```

Für die Übernahme kann die späte Antwort unter dem bisherigen Titel bleiben. Den Abbruch als eigenen Fall führen und dessen Titel ebenfalls in `e2e/firefox-core.json` aufnehmen. Dort lässt sich `held === 0` bereits zwischen Schließen und Wiederöffnen prüfen. Die Probe verlangt keinen getrennten Nachweis der beiden redundanten Vergleiche.
