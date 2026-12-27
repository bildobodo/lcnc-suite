# R839 · Codex · Jog-Seiten · 27. Dezember 2026

Stand `416ff644c0a6af029609973dfac64771e06f38ad` im temporären Git-Archiv, geprüft gegen `f31db96e`. `git diff --check f31db96e..416ff644` ist sauber. Eigene Läufe unter der gemeinsamen Lastsperre mit Chromium und dem lokalen WebSocket-Mock. Die Beobachtungen betreffen den Fokus und die Befehle der Seite. Keine VM, kein LinuxCNC, kein eigener Gate-Lauf.

## Wiederholung

Unter `lcnc-webui/` zuerst `npm run build` am unveränderten Stand. Für Playwright danach die zwei Dateien `e2e/r838.spec.ts` und `e2e/r838-rec.spec.ts` aus [R838](maschinentag.r838.codex-probes.md) anlegen, einschließlich der Zwischenmessung während der Unterbrechung. Der letzte Block unten ergibt `e2e/r839.spec.ts`.

```sh
npm run test:e2e -- --project=e2e --workers=2 r838.spec.ts r838-rec.spec.ts jog-pages.spec.ts jog-buttons.spec.ts nine-axis.spec.ts
npm run test:e2e -- --project=e2e --workers=1 r839.spec.ts
```

## Was die alte Probe jetzt misst

| Vorheriger Fokus auf der Seite U V W | Ziel | Ohne Unterbrechung | In der Verbindungslücke | Nach Neuverbindung |
| --- | --- | --- | --- | --- |
| W+ oder Seitenwahl U V W | XYZAC | X Y Z | U V W | X Y Z |
| W+ oder Seitenwahl U V W | XYZ | DIV | U V W | DIV |

In allen acht Fällen blieb die Liste der Jog-Befehle nach Pfeil rechts leer. Die neuen Fälle im Paket prüfen zusätzlich die Schrittweite (`jog-pages.spec.ts:153–162`). Bei gehaltener Pfeiltaste hatten Klick und automatischer Wechsel jeweils Lease 1, vor dem Loslassen `[1]`, danach insgesamt `[1]` als Liste der beendeten Leases. Unter R838 war die Liste beim automatischen Wechsel vor dem Loslassen leer.

## Sieben zusätzliche Fälle

Build bestanden. Der erste Aufruf bestand 53 Fälle (43 im Paket und zehn aus R838), der zweite alle sieben Zusatzfälle. Die folgende Tabelle nennt den Fokus vor der Pfeiltaste. In den sechs Fällen mit Pfeil blieb die Befehlsliste leer, die Schrittweite unverändert.

| Fall | Veränderung | Ergebnis |
| --- | --- | --- |
| `limit` | X− am unteren Softlimit gesperrt, X+ weiter frei | Schrittblock, Cont → Cont |
| `help` | Fokussierte Erklärung von X− beim Öffnen der Taste entfernt | Schrittblock, Cont → Cont |
| `joint` | Beim Übergang zum Joint-Jog ist Y+ als Gantry-Richtung gesperrt, X+ frei | Schrittblock, Cont → Cont |
| `keep-xyz` | X Y Z bleibt angezeigt, nur die Wahl verschwindet | Schrittblock, Cont → Cont |
| `keep-uvw` | Nur W entfällt in der angezeigten Gruppe | U V, Cont → Cont |
| `other` | X− wird gesperrt, fokussiert ist X+ | X+ behält den Fokus, hier kein Pfeiltest |
| `step-select` | Wie `limit` mit langer Schrittliste | Schrittblock, Select-Wert 0 → 0 |

```ts
import { test, expect, type Page } from "./test";
import { ctl } from "./ctl";
import { openLayout, settleLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";

const [xyz, ac] = PROFILES;
const nine = { name:"nine", axes:[..."XYZABCUVW"], kins:null };
const strip = (p:Page) => p.locator('[data-strip="jog"]');
const key = (p:Page,name:string) => strip(p).getByRole("button",{name,exact:true});
const choice = (p:Page,name:string) => strip(p).getByRole("radio",{name,exact:true});
async function jogs() {
  return ((await ctl({op:"lastCmds"})) as {cmds:{cmd:string,lease?:number}[]}).cmds.filter(c=>c.cmd.startsWith("jog_"));
}
async function focus(p:Page) {
  return p.evaluate(() => {
    const el=document.activeElement!;
    return el.matches(".stepBlock") ? "block" : el.getAttribute("data-label") || el.tagName;
  });
}
for (const kind of ["limit","help","joint","keep-xyz","keep-uvw","other","step-select"]) {
  test("R839 "+kind, async ({page:p})=>{
    await openLayout(p, kind==="keep-xyz" ? ac : kind==="keep-uvw" ? nine : xyz, VIEWPORTS[0]);
    await ctl({op:"raw",frame:{type:"settings_init",settings:{keyboard:{jogEnabled:true,buttonsEnabled:true}}}});
    const xPast={axis:0,letter:"X",joint:0,kind:"past",side:"min",away:1,overshoot:0.4,reason:"Move X+"};
    const limit=async(on:boolean)=>ctl({op:"status_delta",data:{limit_state:on?[xPast]:[]}});
    if (kind==="step-select") {
      await ctl({op:"setIncrements",increments:[0.001,0.002,0.005,0.01,0.05,0.1,0.2,0.5,1,2]});
      await expect(strip(p).locator(".stepBlock select")).toBeVisible();
    }
    if (kind==="help") {
      await limit(true);
      const help=strip(p).locator(".btnTip").filter({has:p.getByRole("button",{name:"X-",exact:true})});
      await help.focus();
      await expect(help).toBeFocused();
      await limit(false);
      await expect(key(p,"X-")).toBeEnabled();
    } else if (kind==="joint") {
      await ctl({op:"setJointJog",jointJog:{enabled:true,fraction:0.1,reason:null,
        axes:[{letter:"X",joint:0},{letter:"Y",joint:null,reason:"Gantry"},{letter:"Z",joint:3}]}});
      await settleLayout(p);
      await key(p,"Y+").focus();
      await expect(key(p,"Y+")).toBeFocused();
      await ctl({op:"status_delta",data:{homed:false,homed_joints:[false,false,false]}});
      await expect(key(p,"Y+")).toBeDisabled();
    } else if (kind==="keep-xyz") {
      await choice(p,"X Y Z").focus();
      await expect(choice(p,"X Y Z")).toBeFocused();
      await ctl({op:"setAxes",axes:xyz.axes});
      await expect(strip(p).locator(".pageChoice")).toHaveCount(0);
    } else if (kind==="keep-uvw") {
      await choice(p,"U V W").click();
      await key(p,"W+").focus();
      await expect(key(p,"W+")).toBeFocused();
      await ctl({op:"setAxes",axes:[..."XYZABCUV"]});
      await expect(choice(p,"U V")).toBeChecked();
    } else {
      const was=key(p,kind==="other"?"X+":"X-");
      await was.focus();
      await expect(was).toBeFocused();
      await limit(true);
      await expect(key(p,"X-")).toBeDisabled();
      if (kind==="other") {
        await settleLayout(p);
        await expect(was).toBeFocused();
        return;
      }
    }
    await settleLayout(p);
    if(kind!=="keep-uvw") await expect(key(p,"X+")).toBeEnabled();
    const holder=await focus(p);
    const value=()=>strip(p).locator(".stepBlock").evaluate(e=>
       e.querySelector("select")?.value ?? e.querySelector('[aria-checked="true"]')?.getAttribute("data-label"));
    const before=await value();
    await ctl({op:"clearCmds"});
    await p.keyboard.press("ArrowRight",{delay:240});
    await settleLayout(p);
    const after=await value(), log=await jogs();
    console.log("R839",kind,JSON.stringify({holder,before,after,log}));
    expect(log).toEqual([]);
    expect(holder).toEqual(kind==="keep-uvw"?"U V":"block");
    expect(after).toEqual(before);
  });
}
```
