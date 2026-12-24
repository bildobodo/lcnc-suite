# R803 · Eingefrorene Anzeige · Nachprüfung von MT-I286

24. Dezember 2026 · `6404b5b4..83c6197576424105831b24b594b05b2b83b2e30f`.
Ein Commit seit `b547c2f1`. Tests in einer temporären Kopie aus
`git archive`, vorhandener Build aus dem sauberen Kandidaten-Worktree.
Chromium unter der Projektsperre mit einem Worker am lokalen Mock.
Gemessen wurden die ankommenden Befehle. Keine Verbindung zur Maschine.

## Zeiger und gesperrter Reset

Die [vier Abläufe B1–B4 aus R802](maschinentag.r802.codex-probes.md)
mit angehaltenen Bildcallbacks. In jedem Fall belegt die im ON-Delta
mitgeführte Meldung dessen Empfang. Beim Klick in die Mitte des
sichtbaren Knopfs war das Ziel weiterhin `span.btnTip`, der innere
Knopf weiterhin `:disabled`.

| Fall | Klick vor Bild an `b547c2f1` | Klick vor Bild an `83c61975` | Danach zusätzlich Escape | Klick nach Bild, neues Protokoll |
| --- | --- | --- | --- | --- |
| B1 · Freigabe durchgehend aus | keiner | `estop` | zweiter `estop` | `estop` |
| B2 · Freigabe entfällt mit ON | keiner | `estop` | zweiter `estop` | `estop` |
| B3 · Freigabe aus, Reset explizit gesperrt | keiner | `estop` | zweiter `estop` | `estop` |
| B4 · Freigabe an, Quittung fehlt | keiner | `estop` | zweiter `estop` | `estop` |

Die Paketfälle bestätigen auch die Gegenrichtung. Beim bestätigten
E-Stop mit gesperrtem Reset kommt die Erklärung und kein Befehl.
Nach Empfang von ON kommt der Stopp ohne Erklärung. Die regulären
Klicks in B1/B2 verwenden die unveränderte Berechtigungstabelle.

## Weitere Kontrollen

Die [R801-Proben](maschinentag.r801.codex-probes.md) mit freiem Reset
ergeben vor und nach der Übernahme von ON jeweils `estop, estop,
machine_off` für Escape, Mausklick und Power. Der Verlust der schon
geprüften Viewermarke löst genau einen Alarm aus.
Im Versuch mit laufendem Bildtakt stand bei allen vier Aktivierungen
noch „Reset E-Stop“ an der Taste. Alle vier sendeten `estop`.

## Druck und Loslassen getrennt geprüft

- Am fokussierten Rahmen je dreimal `keyboard.down` und einmal
  `keyboard.up` für Leertaste und Enter. Dazu einmal `HTMLElement.click()`
  mit `detail === 0`. Zusammen drei `estop`. Beim folgenden Mauskontakt
  traf das vierte `estop` schon bei gedrückter Taste ein. Vor dem
  Loslassen meldete der Mock wieder ESTOP. Nach dem Loslassen und
  Freigeben der Bildcallbacks blieb es bei vier Befehlen, ohne Hinweis.
- Zwei Touch-Durchläufe mit CDP in Chromium, beide ohne Bedienfreigabe.
  Bei noch gesperrtem Reset und eingegangenem ON je ein `estop`
  bereits vor `touchEnd`. Sofortiges Loslassen nach dem Nachweis und
  Loslassen nach weiteren 850 ms ergaben auch nach 480 ms Wartezeit
  je denselben Einzelbefehl und keine Erklärung.
- Umgekehrter Wechsel bei freiem Reset. Maustaste bei bestätigtem ESTOP
  drücken, ON empfangen, vor der Bildübernahme loslassen und Escape
  drücken. Insgesamt nur das eine `estop`, kein `estop_reset`.

## Laufbelege

| Chromium-Lauf | Fälle | Replay | Befunde im Replay |
| --- | --- | --- | --- |
| `1319340-1798118210631` | 13 Paketfälle, 4 aus R802, 4 aus R801 und die Tastatur-/Mausprobe, 22/22 grün | 219 Frames | 0 |
| `1320487-1798118418570` | 2 Touchfälle und Wechsel bei freiem Reset, 3/3 grün | 21 Frames | 0 |

Vitest mit `--configLoader runner --no-cache --no-file-parallelism`.
147/147 in `machineState`, `contained`, `viewer/contactPublisher`,
`ws/statusStore`, `permissions` und `releaseClick` sowie 25/25 in
`inventory/webAtoms`. Kein vollständiges Merge-Gate.

### Zusatzfälle in der temporären Kopie von `display-live.viewer.spec.ts`

```ts
test("R803 held keys, keyboard activation, and a press across the status change", async({page,context})=>{
 test.setTimeout(50_000);
 await open(page,context);
 await ctl({op:"quiet",on:true});
 await ctl({op:"status_delta",armed:false,data:ESTOP});
 const key=estopKey(page);
 await expect(key).toBeDisabled();
 const tip=page.locator('.strip .btnTip:has([data-control="estop"])');
 await tip.focus();
 await ctl({op:"clearCmds"});
 const draw=await receivedNotShown(page,{armed:false,data:ON});
 await expect(key).toBeDisabled();
 for(const k of ["Space","Enter"]){
   await page.keyboard.down(k);await page.keyboard.down(k);await page.keyboard.down(k);await page.keyboard.up(k);
 }
 await tip.evaluate(el=>(el as HTMLElement).click());
 await expect.poll(safetyCmds).toEqual(["estop","estop","estop"]);
 const b=(await key.boundingBox())!;
 await page.mouse.move(b.x+b.width/2,b.y+b.height/2);await page.mouse.down();
 await expect.poll(safetyCmds).toEqual(["estop","estop","estop","estop"]);
 await ctl({op:"raw",frame:{type:"status_delta",armed:false,data:ESTOP,errors:[[6,"R803 returned"]]}});
 await expect.poll(()=>page.evaluate(()=>Object.values(localStorage).some(x=>x.includes("R803 returned")))).toBe(true);
 await page.mouse.up();
 await draw();
 await page.waitForTimeout(300);
 expect(await safetyCmds()).toEqual(["estop","estop","estop","estop"]);
 await expect(page.locator(".btnHint")).toHaveCount(0);
 await expect(key).toBeDisabled();
});
test.describe("R803 two touch cases",()=>{
 test.use({hasTouch:true});
 for(const long of [false,true]) test("R803 touch held="+long, async({page, context})=>{
   test.setTimeout(45000);
   await open(page,context);
   await ctl({op:"quiet",on:true});
   await ctl({op:"status_delta",armed:false,data:ESTOP});
   const key=estopKey(page);
   await expect(key).toBeDisabled();
   await page.waitForTimeout(180);
   await ctl({op:"clearCmds"});
   const draw=await receivedNotShown(page,{armed:false,data:ON});
   const b=(await key.boundingBox())!;
   const p={x:b.x+b.width/2,y:b.y+b.height/2,id:1};
   const cdp=await context.newCDPSession(page);
   await cdp.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[p]});
   await expect.poll(safetyCmds).toEqual(["estop"]);
   if(long) await page.waitForTimeout(850);
   await cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
   await page.waitForTimeout(480);
   await expect(page.locator('.btnHint')).toHaveCount(0);
   expect(await safetyCmds()).toEqual(["estop"]);
   await draw();
   await expect(key).toBeEnabled();
   await cdp.detach();
 });
});
test("R803 veto on release after genuine Reset press", async({page,context})=>{
  await open(page,context);
  await ctl({op:"quiet",on:true});
  const key=estopKey(page);
  await expect(key).toHaveAccessibleName("Reset E-Stop");
  await expect(key).toBeEnabled();
  await page.waitForTimeout(200);
  await ctl({op:"clearCmds"});
  const b=(await key.boundingBox())!;
  await page.mouse.move(b.x+b.width/2,b.y+b.height/2);
  await page.mouse.down();
  const draw=await receivedNotShown(page,{armed:true,data:ON});
  await page.mouse.up();
  await page.keyboard.press('Escape');
  await expect.poll(safetyCmds).toEqual(["estop"]);
  await draw();
  await expect(key).not.toHaveAccessibleName("Reset E-Stop");
  expect(await safetyCmds()).toEqual(["estop"]);
});
```
