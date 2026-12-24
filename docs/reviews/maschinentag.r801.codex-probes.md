# R801 · Eingefrorene Anzeige · Gegenproben

24. Dezember 2026 · `6404b5b4..1ffef6b71f766568a1595c81b4f46d671bc83eb1`

Temporäre Kopie aus `git archive`, vorhandener Build aus dem sauberen
Worktree `fix/frozen-strip`, Chromium mit einem Worker unter der
gemeinsamen Sperre. Nur lokales Mock-Gateway. Gemessen wurden die am
Mock eintreffenden Befehlsnamen. Keine Aussage über deren Ausführung
an einer Steuerung, kein Maschinenzugriff und kein vollständiges Gate.

## A · MT-I284 · Status empfangen, Bild steht noch aus

`open` aus `e2e/display-live.viewer.spec.ts` liefert zunächst ESTOP.
Die Taste zeigt „Reset E-Stop“ und ist bedienbar. Der nächste Status
derselben Verbindung meldet `is_estop: false` und `is_enabled: true`.
Eine Meldung im selben Delta belegt dessen Empfang auf dem Hauptthread.
`handleStatusMessage` schreibt sie vor der Bildübernahme in den lokalen
Speicher (`ws/statusStore.ts:697–706,911–923`).

### A1 · Kontrolliertes Zeitfenster, echte Zeigerereignisse

Nur die Ausführung der Bildcallbacks zurückgestellt. Nach dem Empfang
je einmal Escape, Mausklick auf die E-Stop-Taste und Mausklick auf
Power. Dann die Bildcallbacks freigegeben und dieselbe Folge wiederholt.

| Zeitpunkt | Escape | E-Stop-Taste | Power |
| --- | --- | --- | --- |
| Nach Empfang, vor Übernahme | kein Befehl | `estop_reset` | `machine_on` |
| Nach Übernahme | `estop` | `estop` | `machine_off` |

### A2 · Laufender Bildtakt

In einem zweiten Lauf blieb `requestAnimationFrame` unverändert.
Die Speicherung der jeweiligen Meldung stellt per `MessageChannel`
eine eigene Aufgabe für eine Aktivierung per `HTMLElement.click()`
ein. Damit geht die Probe durch den Zweig für `detail === 0`. Bei
allen vier Wechseln lief diese Aufgabe noch vor der Bildübernahme.
Der Mock protokollierte viermal `estop_reset`. Die Reihenfolge ist
gezielt herbeigeführt. Vier Treffer sind keine Häufigkeitsschätzung.
Für einen dauerhaften Regressionstest eignet sich die steuerbare
Reihenfolge aus A1.

## B · MT-I285 · Viewer verschwindet nach dem ersten Takt

Die Viewermarke war vorhanden. Nach einem Takt mit Marke wurde
`ThreeViewer.render` mit dem vorhandenen `breakPart` zum Werfen
gebracht. Die Marke verschwand. Nach weiteren 3,1 Sekunden trugen
Safety, Setup und App jeweils den Takt 6. Der Viewer fehlte und
`#display-stopped` blieb auch während der folgenden 700 ms aus.
Als Gegenkontrolle bestehen die Paketfälle mit demselben Renderfehler
in Safety und Setup.

## C · Läufe und weitere Kontrollen

- Chromium `1279774-1798115866589` mit A1 und B rot. Positivkontrolle
  mit gesperrtem Reset und Fehler in `ContainedThreeViewer.update`
  grün. Nach Übernahme von ON war die Taste bedienbar und sandte
  `estop`. Replay mit 30 Frames und 0 Befunden.
- Chromium `1280243-1798115919045` mit den acht vorhandenen Fällen
  grün, darunter beide Programmwechsel mit langsamem Publizieren.
  A2 rot. Replay mit 82 Frames und 0 Befunden. Das Replay prüft den
  Mitschnitt unabhängig von den Befehls- und DOM-Erwartungen.
- Vitest `contained.test.ts` und `viewer/contactPublisher.test.ts`
  40/40, mit zwei folgenden Zusatzfällen 42/42 grün.
- Publisher mit `harness()`, Generation 0 mit Position 10 als gehaltene
  Generation und Generation 1 mit Position 20. Nach `owners.clear()`
  und `release()` ein verspätetes Paket der Generation 0 einreihen.
  In Phase 2 null Anfragen, `byOwner.shown` gleich der vorherigen
  Summe aus `pub` und `held`, alte Ansicht liest noch [10, 20].
  Nach der Veröffentlichung null belegte Tabellenbytes in `stats()`,
  kein weiteres Ack und alter Zugriff wirft. Das ist die Zählung des
  Publishers, keine Messung des gesamten Browser-Heaps.
- Vue-Testrenderer mit `contained(defineAsyncComponent(...))`. Vor
  Auflösung kein Aufrufziel, Prop von 1 auf 3 gewechselt, nach Auflösung
  Anzeige 3, nach weiterem Update 4. Das exponierte Ref wechselt
  false → true → false. Die jeweils aktuelle Ereignisfunktion erhält
  den richtigen Wert, die Elternreferenz wird beim Abbau null.

## Zusatzfälle für Chromium

In der Kopie ans Ende von `display-live.viewer.spec.ts` gesetzt.
Die vier neuen Titel enthalten „R801“. A1 und A2 erwarten, dass ein
bereits empfangener Gegenbefund einen Reset ausschließt.

```ts
const sent801 = async () => ((await ctl({op:'lastCmds'})).cmds as any[]).map(c=>c.cmd).filter(c=>/^(estop|machine_)/.test(c));
test('R801 pending ON after adopted ESTOP',async({page,context})=>{
 test.setTimeout(60_000);
 await open(page,context);
 await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
 await expect(estopKey(page)).toBeEnabled();
 await ctl({op:'quiet',on:true});
 await page.waitForTimeout(200);
 await ctl({op:'clearCmds'});
 await page.evaluate(()=>{
    const w=window as any;
    const q: FrameRequestCallback[]=[];
    const raf=window.requestAnimationFrame.bind(window);
    window.requestAnimationFrame=(cb)=> { q.push(cb); return -q.length; };
    w.resume801=()=>{ window.requestAnimationFrame=raf; q.forEach(f=>raf(f)) };
 });
 await ctl({op:'status_delta',data:ON});
 await ctl({op:'raw',frame:{type:"status_delta", armed:true, data:ON,errors:[[6,"R801 received"]]}});
 await expect.poll(()=>page.evaluate(()=>Object.values(localStorage).some(x=>x.includes("R801 received")))).toBe(true);
 await page.keyboard.press('Escape');
 await page.waitForTimeout(70);
 console.log('pending Escape',await sent801());
 for (const key of [estopKey(page), page.locator('.strip [data-control="machineOn"]')]) {
    const r=await key.evaluate(el=>{const b=el.getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+b.height/2}});
    await page.mouse.click(r.x,r.y);
 }
 await page.waitForTimeout(100);
 const before=await sent801(); console.log('pending click',before);
 await page.evaluate(()=>(window as any).resume801());
 await expect(estopKey(page)).not.toHaveAccessibleName("Reset E-Stop");
 await ctl({op:'clearCmds'});await page.keyboard.press('Escape');await estopKey(page).click();await page.locator('.strip [data-control="machineOn"]').click();
 await page.waitForTimeout(100);
 console.log('after adoption',await sent801());
 expect(before).not.toContain("estop_reset");
});
test('R801 viewer render throws after first mark',async({page,context})=>{
 await open(page,context);
 const mark=page.locator('[data-display-part=viewer]');
 await expect(mark).toHaveCount(1);
 await page.waitForTimeout(1300);
 expect(await breakPart(page,"ThreeViewer","render")).toBe(true);
 await ctl({op:"status_delta",data:ON});
 await expect(mark).toHaveCount(0);
 await page.waitForTimeout(3100);
 console.log('marks',await page.locator('[data-display-part]').evaluateAll(ms=>ms.map(m=>[(m as HTMLElement).dataset.displayPart,(m as HTMLElement).dataset.displayBeat])), 'alarms',await alarm(page).count());
 await expect(alarm(page)).toHaveCount(1,{timeout:700});
});
test('R801 disabled Reset + failed App patch',async({page,context})=>{
 await open(page,context);
 const permissions=Object.fromEntries(["always","estopReset","safety"].map(k=>[k,k!=="estopReset"]));
 await ctl({op:"status_delta",data:{...ESTOP,permissions,permission_reasons:{estopReset:"no reset"}}});
 await expect(estopKey(page)).toBeDisabled();
 expect(await breakPart(page,"ContainedThreeViewer")).toBe(true);
 await ctl({op:"status_delta",data:{...ESTOP,g5x_index:3}});
 await expect(alarm(page)).toContainText("Display stopped");
 await ctl({op:"status_delta",data:ON});
 await ctl({op:"clearCmds"});
 await page.waitForTimeout(300);
 console.log("after ON",await estopKey(page).isEnabled(),await estopKey(page).getAttribute("aria-label"));
 await estopKey(page).click({timeout:1800});
 await expect.poll(sent801).toEqual(["estop"]);
});
test("R801 local task between message and image",async({page,context})=>{
 test.setTimeout(65_000);
 await open(page,context);
 await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
 await expect(estopKey(page)).toBeEnabled();
 await ctl({op:'quiet',on:true});
 await page.waitForTimeout(200);
 await page.evaluate(()=>{
   const w=window as any, store=Storage.prototype.setItem, ch=new MessageChannel();
   w.hits801=[];
   ch.port1.onmessage=({data})=>{
      const el=document.querySelector<HTMLButtonElement>('.strip [data-control="estop"]')!;
      w.hits801.push([data, el.getAttribute('aria-label'), el.disabled]);
      el.click();
   };
   Storage.prototype.setItem=function(key,v) {
      store.call(this,key,v);
      const p=v.match(/R801marker[0-9]+/g)?.at(-1);
      if(p && p!==w.last801) {w.last801=p; ch.port2.postMessage(p);}
   };
 });
 await ctl({op:"clearCmds"});
 for (let i=0;i<4;i++) {
   await ctl({op:"status_delta", data:ESTOP});
   await expect(estopKey(page)).toHaveAccessibleName("Reset E-Stop");
   await ctl({op:"raw",frame:{type:"status_delta",armed:true,data:ON,errors:[[6,"R801marker"+i]]}});
   await expect.poll(()=>page.evaluate(()=>(window as any).hits801.length)).toBe(i+1);
   await expect(estopKey(page)).not.toHaveAccessibleName("Reset E-Stop");
 }
 const sent=await sent801();
 console.log("task hits",JSON.stringify(await page.evaluate(()=>(window as any).hits801)),"sent", JSON.stringify(sent));
 expect(sent).toEqual(["estop","estop","estop","estop"]);
});
```
