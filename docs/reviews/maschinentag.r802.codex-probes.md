# R802 · Eingefrorene Anzeige · Nachprüfung

24. Dezember 2026 · `6404b5b4..b547c2f1c43c1075dbdf2f07e01a5a5c17d075f0`.
Ein Commit seit `1ffef6b7`. Temporäre Kopie aus `git archive`, vorhandener
Build des sauberen Kandidaten-Worktrees, ein Chromium-Worker unter der
Projektsperre. Lokales Mock-Gateway. Geprüft wurde der Versand an den
Mock. Kein Maschinenzugriff und kein vollständiges Merge-Gate.

## A · MT-I284 und MT-I285 aus R801

- Alle zehn Fälle von `display-live.viewer.spec.ts` grün, ebenso die vier
  [Zusatzfälle von R801](maschinentag.r801.codex-probes.md). Für A1 wurde
  die Erwartung auf die vollständige Befehlsfolge verschärft.
- Bei bedienbarem Reset mit bereits empfangenem ON senden Escape,
  Mausklick auf die E-Stop-Taste und Power vor und nach der Übernahme
  jeweils `estop, estop, machine_off`. Im zweiten Versuch mit laufendem
  Bildtakt viermal `estop`. Bei drei der vier Aktivierungen stand noch
  „Reset E-Stop“ an der Taste.
- Nach Verlust der zuvor geprüften Viewermarke bei Takt 6 genau ein
  Alarm. Der Test mit gestörtem App-Patch und bereits übernommenem
  ON ist ebenfalls grün.
- 147/147 Vitest-Fälle aus `machineState`, `contained`,
  `viewer/contactPublisher`, `ws/statusStore`, `permissions` und
  `releaseClick`.

## B · MT-I286 · Mausklick bei noch gesperrtem Reset

Wie A1, diesmal mit gesperrtem Reset. Das ON-Delta enthält eine
Meldung als Empfangsbeleg. Nach deren Speicherung wird mit
`page.mouse.click` die Mitte der angezeigten Taste getroffen. Das
Hit-Testing erfolgt im Browser. Ein direkt auf dem Knopf ausgelöstes
synthetisches Ereignis würde die Ursache umgehen.

| Fall | Bedienfreigabe vorher → bei ON | Reset-Berechtigung im Mock | Mausklick vor Bild | Escape vor Bild | Mausklick nach Bild |
| --- | --- | --- | --- | --- | --- |
| B1 | aus → aus | unverändert | kein Befehl | `estop` | `estop` |
| B2 | ein → aus | unverändert | kein Befehl | `estop` | `estop` |
| B3 | aus → aus | explizit gesperrt | kein Befehl | `estop` | `estop` |
| B4 | ein → ein | explizit gesperrt, Quittung ausstehend | kein Befehl | `estop` | `estop` |

In allen vier Fällen war der innere Knopf `:disabled`.
`document.elementFromPoint` lieferte `SPAN.btnTip.safetyBtn.btnTip--block`.
Bis zur Bildübernahme kam einschließlich Escape nur ein `estop` an.
Nach Übernahme kam der einzelne Mausklick an. Im Zustand ESTOP mit
gesperrtem Reset vor Empfang von ON blieb der Kontrollklick wie
vorgesehen ohne Befehl.

- Chromium `1304812-1798117433035` mit 14 grünen Fällen aus A und
  B3/B4 rot. Replay 150 Frames, 0 Befunde.
- Chromium `1305960-1798117534570` mit B1/B2 rot. Replay 18 Frames,
  0 Befunde. Das Replay prüft den Mitschnitt separat.

### B1 und B2 in der Kopie von `display-live.viewer.spec.ts`

```ts
const sentDisarmed802 = async () => ((await ctl({op:'lastCmds'})).cmds as any[]).map(c=>c.cmd).filter(c=>/^(estop|machine_)/.test(c));
for (const wasArmed of [false,true]) test("R802 strictly disarmed, pending ON, originally armed="+wasArmed, async({page,context})=>{
  test.setTimeout(45_000);
  await open(page,context);
  await ctl({op:"quiet",on:true});
  const armed=false;
  await ctl({op:"status_delta",armed:wasArmed,data:ESTOP});
  const key=estopKey(page);
  if(wasArmed) await expect(key).toBeEnabled(); else await expect(key).toBeDisabled();
  await page.waitForTimeout(180);
  const press = async()=>{
    const b=(await key.boundingBox())!;
    await page.mouse.click(b.x+b.width/2,b.y+b.height/2);
    await page.waitForTimeout(130);
  };
  if(!wasArmed) {await ctl({op:"clearCmds"}); await press(); expect(await sentDisarmed802()).toEqual([]);}
  await page.evaluate(()=>{
    const w=window as any, raf=window.requestAnimationFrame.bind(window), q:FrameRequestCallback[]=[];
    window.requestAnimationFrame=f=>-q.push(f); w.draw802=()=>{window.requestAnimationFrame=raf; q.forEach(f=>raf(f));};
  });
  await ctl({op:"raw",frame:{type:"status_delta",armed,data:ON,errors:[[6,"R802 disarmed"]]}});
  await expect.poll(()=>page.evaluate(()=>Object.values(localStorage).some(x=>x.includes("R802 disarmed")))).toBe(true);
  await page.waitForTimeout(100);const target=await key.evaluate(k=>{const b=k.getBoundingClientRect(), el=document.elementFromPoint(b.x+b.width/2,b.y+b.height/2);return [el?.tagName, el?.className, k.matches(':disabled')]});
  await ctl({op:"clearCmds"});await press();const before=await sentDisarmed802();
  await page.keyboard.press('Escape');await page.waitForTimeout(160); const withEsc=await sentDisarmed802();
  await page.evaluate(()=>(window as any).draw802());
  await expect(key).toBeEnabled();
  await ctl({op:"clearCmds"}); await press();
  const later=await sentDisarmed802();
  console.log("R802",JSON.stringify({wasArmed,armed,target,before,withEsc,later}));
  expect(later).toEqual(["estop"]);expect(before).toEqual(["estop"]);
});
```
