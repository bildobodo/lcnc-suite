# R738 · Gegenproben zum Startschutz B · 20. Dezember 2026

Untersucht wurde `42db60ed` auf `2ff44538`. Die Proben liefen in einem
temporären Auszug. Chromium nutzte unter der Projektsperre ausschließlich
den lokalen Test-Gateway. Es gab keinen Zugriff auf die Maschine.

## MT-I195 und MT-I196 · Anzeige in Chromium

Die Spur aus `timed(6960)` umfasst 29 Abschnitte von je 240 Sekunden.
Zeile 10 beginnt nach sechs Abschnitten. Der erste Punkt nach dem
Anfang liegt bei `[3,20,0]` auf Zeile 4. Die Zeit ist der direkte
Messwert, der HTML-Regler rundet auf sein eigenes Raster.

| Fall | Anzeige am Kopf | Gegenprobe in der Kopie |
|---|---|---|
| Alter Lauf am Ende, nächste Kante mit derselben ID im letzten Idle | leer, Klasse `noPos` | gleich |
| Alter Lauf am Ende, neue ID ab Zeile 0 | `~0:00:00/1:56:00` | gleich |
| Neue ID ab Zeile 10, dann Simulation des Geräts aus und ein, weiterhin Stillstand | `~0:24:00` → `~0:00:00`, Regler 1440,72 → 0 | `~0:24:00` bleibt |
| ID 7 ab Zeile 10 → ID 8 ab 0, durchgehend als laufend beobachtet | `~0:24:00` bleibt, Regler 1440,72 | `~0:04:00`, L4 |
| Wie zuvor, das Idle nur während der Trennung | `~0:00:00`, `···` | `~0:04:00`, L4 |

Der Feed-Wert 65 % im neuen Status belegt bei den beiden letzten
Fällen die Übernahme. Für die Wiederverbindung habe ich zunächst nur
auf Verschwinden der 24 Minuten geprüft. Diese schwache Prüfung
besteht auch mit der falschen Null. Erst die erwartete Projektion auf
L4 prüft den Einstieg in einen bereits laufenden Prozess.

Die Gegenprobe setzte bei einem Wechsel der Verbindung oder einer
geänderten bekannten Laufnummer zwischen zwei laufenden Bildern
`idleRef` auf null, `wasRunning` auf false und rief `noClaim(null)`
vor der vorhandenen Kantenbehandlung auf. Damit läuft die normale
Erstprojektion ohne erneutes Scharfschalten. Außerdem bekam der
`runStartPos`-Watcher in `ScrubBar.vue` die Option `immediate: true`.
Mit diesen beiden Versuchsänderungen bestehen alle fünf zusätzlichen
Fälle und der bestehende Test „a start without a proven place“.
Für den Bau auch Lücken ohne verwertbare erste Projektion abdecken.
Die alte Zeit darf bei so einer Lücke nicht sichtbar bleiben.

### Testzusatz für eine Kopie von `e2e/sim-panel.viewer.spec.ts`

Mit dem gebauten Frontend unter `playwright.gate.config.ts`, Projekt
`e2e`, einem Worker und `-g 'R738|a start without a proven place'`.

```ts
const snap738 = (page:Page) => page.locator('.scrubBar').evaluate(bar=>{
  const s=bar.querySelector<HTMLInputElement>('.sliderInput')!;
  return {text:bar.querySelector<HTMLElement>('.posSlot')!.innerText, val:s.value, max:s.max, hidden:s.classList.contains('noPos'), line:document.querySelector<HTMLElement>('.simLine')?.innerText};
});
const pose738=[120,20,0,0,0];
async function frame738(page:Page,run:number,ml:number,rid:number,start:number,jp:number[]=pose738){
  await ctl({op:"status_delta",data:{enabled:true,is_enabled:true,interp_state:run,task_mode:2,joint_pos:jp,motion_line:ml, tool_offset:Array(9).fill(0)},
    envelope:{run_basis:{run_id:rid,state:"sent",start_line:start,file:"/sim.ngc",verified:false,tool_basis_rev:1}}});
  await settleLayout(page);
}
async function switch738(page:Page,on:boolean){
  await ctl({ op:"raw",frame:{type:"settings_changed",settings:{simulation:{enabled:on}}}});
  await expect(page.locator('.scrubBar')).toHaveCount(on?1:0);
  await settleLayout(page);
}
for(const [id,line] of [[7,0],[8,0],[8,10]]){
  test('R738 start after actual end '+id+' line '+line,async({page,context})=>{
    await prepare(page,context,"desktop",timed(6960),false);
    await frame738(page,1,3,6,0,[0,0,0,0,0]);
    await frame738(page,2,32,7,0);
    await expect.poll(async()=>Number((await snap738(page)).val)).toBeGreaterThan(6800);
    console.log('END',await snap738(page));
    await frame738(page,1,32,7,0);
    await expect.poll(async()=>(await snap738(page)).text).not.toMatch(/^~/);
    await frame738(page,2,32,id,line);
    const edge=await snap738(page); console.log('EDGE',edge);
    if(id===7)expect(edge.text).toBe('');
    else if(line===0)expect(Number(edge.val)).toBe(0);
    else expect(Number(edge.val)).toBeGreaterThan(1000);
    await switch738(page,false);
    await switch738(page,true);
    await frame738(page,2,32,id,line);
    const again=await snap738(page); console.log('REMOUNT',again);
    expect(again.text,"RFL start kept while standing").toBe(edge.text);
    expect(again.val).toBe(edge.val);
  });
}
test("R738 different run behind a reconnect cannot inherit the previous proven start",async({page,context})=>{
  await prepare(page,context,"desktop",timed(6960),false);
  const pos=[3,20,0,0,0];
  await frame738(page,1,4,6,0,pos);
  await frame738(page,2,4,7,10,pos);
  await expect.poll(async()=>(await snap738(page)).text).toMatch(/^~0:24:/);
  console.log('FIRST',await snap738(page));
  const hellos = ((await ctl({ op: "lastHellos" })).hellos as unknown[]).length;
  await ctl({ op: "refuseWs", on: true });
  await ctl({ op: "shutdownClose" });
  await expect(page.getByText("Server shutting down")).toBeVisible();
  await frame738(page,1,4,7,10,pos);
  await frame738(page,2,4,8,0,pos);
  await ctl({op:"status_delta",data:{feed_override:0.65,feed_override_enabled:true}});
  await ctl({ op: "refuseWs", on: false });
  await expect.poll(async () => ((await ctl({ op: "lastHellos" })).hellos as unknown[]).length, { timeout: 18000 }).toBeGreaterThan(hellos);
  await expect(page.getByText("Server shutting down")).toHaveCount(0);
  await expect(page.locator(".rateRow").filter({hasText:"Feed"}).locator(".rateValue")).toHaveText("65 %");
  await frame738(page,2,4,8,0,pos);
  console.log('SECOND',await snap738(page));
  await expect.poll(async()=>(await snap738(page)).text,{timeout:1600}).toMatch(/^~0:04:/);
});
test("R738 another observed run id without intermediate idle",async({page,context})=>{
  await prepare(page,context,"desktop",timed(6960),false);
  const pos=[3,20,0,0,0];
  await frame738(page,1,4,6,0,pos);
  await frame738(page,2,4,7,10,pos);
  await expect.poll(async()=>(await snap738(page)).text).toMatch(/^~0:24:/);
  console.log("FIRST",await snap738(page));
  await ctl({op:"status_delta",data:{enabled:true,is_enabled:true,interp_state:2,task_mode:2,joint_pos:pos,motion_line:4,tool_offset:Array(9).fill(0),feed_override:0.65,feed_override_enabled:true},
    envelope:{run_basis:{run_id:8,state:"sent",start_line:0,file:"/sim.ngc",verified:false,tool_basis_rev:1}}});
  await expect(page.locator(".rateRow").filter({hasText:"Feed"}).locator(".rateValue")).toHaveText("65 %");
  await frame738(page,2,4,8,0,pos);
  console.log("SECOND",await snap738(page));
  await expect.poll(async()=>(await snap738(page)).text,{timeout:1400}).not.toMatch(/^~0:24:/);
});
```

### Zustandsprobe für `src/viewer/runDisplay.test.ts`

Bei neuer Verbindung und bereits laufendem Programm blieb in dieser
isolierten Probe `runStartPos.value` gleich `{cum: 50}`. Damit ist
der verbliebene Zustand unabhängig von der Einblendung der Leiste
nachweisbar.

```ts
it("R738 later connection already running at the same pose", async () => {
  await freshRun(outAndBack());
  const record = (conn: number, interp: number, id: number, line: number) =>
    adopt({ interp_state: interp, task_mode: AUTO, ...pose(5, 0, 0), motion_line: 24 },
          { conn, runBasis: rb(id, "sent", line) });
  record(1, IDLE, 6, 0); await nextTick();
  record(1, RUNNING, 7, 20); await nextTick();
  expect(runStartPos.value).toEqual({ cum: 50 });
  record(2, RUNNING, 8, 0); await nextTick();
  expect(runStartPos.value).toBeNull();
});
```

## MT-I197 · Anzahl und Typen der Gelenke

Python-Probe im Gateway-Verzeichnis mit der Testbindung.

```python
import fake_linuxcnc
fake_linuxcnc.install()
import status_runtime, ws_fanout

for count, types in [(4, [1]*3), (0, [1]*3), (None, [1]*3), (4, [1]*4)]:
    jl = status_runtime.joint_linear_of([dict(jointType=t) for t in types], count)
    print(count, ws_fanout.viewer_init_joints(jl))
```

Die ersten drei Ausgaben melden jeweils `joints: 3` und drei lineare
Gelenke. Nur die Kontrolle liefert vier. Die Tests mit der UI bekamen
diese vier Ausgaben zusammen mit `GUARD_INIT` als `viewerInit`.
Mit `freshRun(outAndBack())`, AUTO, Zeilenhinweis 229, Offset null
als Vektor und Posen `[0,0,50,z]` wurden nacheinander Idle (ID 2,
z = 0), Lauf (ID 3, z = 0) und Lauf (ID 3, z = 0,02) übernommen.
Jeweils `await nextTick()` nach `adopt`. Bei den drei fehlerhaften
Eingaben bleibt `runStartPos = {cum: 0}` und `runCum = null`.
Mit vier Typen endet der Schutz korrekt. Das ist ein Ausfalltest für
unvollständige Eingangsdaten. Eine solche Meldung der realen Bindung
wurde hier nicht beobachtet.

## Alte Aufzeichnungen · A und B

Grundlage sind `~/claude-work/runbar/acc-{a5,b3,b5,c5}-obs.json`
und die Spurrekonstruktion aus `zzReplay.test.ts.txt`. Ab den letzten
zwei Idle-Beobachtungen lief derselbe `useRunDisplay` einmal ohne
Übernahmebeleg (A) und einmal mit folgenden Annahmen (B). Empfang und
Übernahme liegen bei `row.at`, Verbindung 1, Epoche 0, sichtbar und
qualifiziert. Idle-Hinweis 229, XYZ linear in mm, Laufdaten aus
`row.rb`. Gezählt wird die zugeordnete Bahnzeile 229 vor der ersten
Abweichung über 0,01 mm. Das Textmerkmal `atEnd` allein würde b3
verfehlen. Ab der Bewegung wurde die Bahnzeile jedes Bilds einschließlich
fehlender Zuordnungen verglichen.

| Lauf | Laufbilder | Alter Idle, ms | Treffer A → B | Spätere Abweichungen |
|---|---:|---:|---:|---:|
| a5 | 889 | 21 | 0 → 0 | 0 |
| b3 | 884 | 19 | 7 → 0 | 0 |
| b5 | 895 | 41 | 6 → 0 | 0 |
| c5 | 889 | 20 | 0 → 0 | 0 |

In c5 trägt das letzte Idle bereits die ID der Kante. B unterdrückt
die alte Position und zeigt keinen belegten Start. Die Annahmen
erlauben keine Aussage über die tatsächlichen Übernahmezeiten oder
die Reihenfolge der Laufnummern auf dem Draht. Die Live-Abnahme aus
Plan v8 bleibt offen.
