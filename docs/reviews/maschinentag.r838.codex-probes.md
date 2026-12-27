# R838 · Codex · Befehlslock und Jog-Seiten · 27. Dezember 2026

Zwei temporäre Git-Archive, Fake-Bindung für das Gateway und lokaler WebSocket-Mock für Chromium. Kein Maschinenzugriff, keine VM, kein eigener Gate-Lauf. `git diff --check abc49c91..f31db96e` ist sauber.

## A · 0f6dfabf7cf89d6ee247fd93b18d95f08b469960

Unter `lcnc-gateway/` mit der Python-Umgebung des Gateways. Für `test_r835.py` bis `test_r837.py` jeweils den Python-Block aus [R835](maschinentag.r835.codex-probes.md), [R836](maschinentag.r836.codex-probes.md) und [R837](maschinentag.r837.codex-probes.md) nehmen. Der folgende Python-Block ist `test_r838.py`. Die Diagnoseausgaben behalten das Präfix der Vorlage R837.

```sh
python3 -m pytest -q -o addopts= test_no_stop_waits.py test_command_lock.py test_status_one_link.py test_stop_order.py test_link_ownership.py test_command_dispatch.py test_cal_gateway.py test_program_identity.py test_calc_lifetime_wiring.py test_status_runtime.py test_feature_switches.py test_status_cycle.py test_bulk_pipeline.py test_button_gates.py test_button_gates_d.py test_button_gates_r208.py test_console_guard.py test_coord_gateway.py test_start_coord.py test_toolsetter_basis.py test_var_file_cache.py test_rest_gateway.py test_rfl_guard.py test_rfl_spindle_gateway.py
python3 -m pytest -q -s -o addopts= test_r835.py
python3 -m pytest -q -s -o addopts= test_r836.py
python3 -m pytest -q -s -o addopts= test_r837.py
python3 -m pytest -q -s -o addopts= test_r838.py
```

| Lauf | Beobachtung |
| --- | --- |
| Vorhandene Tests | 1.249 bestanden, 2.267 Untertests bestanden |
| R835 bis R837 | 8 + 10 + 10 bestanden. Bei Wechsel im Zulassungspoll erreichte weder mit gültiger noch mit unlesbarer erster Einheit ein gemischter Auftrag den Worker. Bei Wechsel während der Lesung ging G55 mit Zoll an den Worker. |
| R838 | 4 bestanden. Die fehlende Einheit beendet den XY-Auftrag so früh, dass die alten XY-Proben die späteren INI-Lesungen nicht mehr erzwingen. Daher je ein eigener Fall ohne XY für Rückzug und Start. |

`unit` las auf `asyncio_0` ohne gehaltenes Befehlslock. Bei `retract` und `start` lief die INI-Abfrage über `_write_prework` auf `asyncio_0` bzw. `asyncio_1` bei `locked() == _open == True`. In diesen drei Fällen erreichte der Abort des zweiten Clients die Fake-Bindung vor Freigabe der Lesung (Wartegrenze 400 ms). `no_unit` endete bereits mit `positioning_failed`, der Kontroll-Abort kam erst danach. Durchgängig `c.writes() == []` und `_command_inis` leer.

```python
import asyncio
import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import msgspec
import pytest
import test_no_stop_waits as t
import link_fixture as lf
import test_status_runtime as sr

g, lc = t.gateway, t.linuxcnc
COLD_FACTS = CONTROLLER_RESTS = True


@pytest.mark.parametrize("stop_at", ["unit", "retract", "start", "no_unit"])
def test_rfl(tmp_path, monkeypatch, stop_at):
    import traceback
    with t.made(t._Ask) as c:
        st = t.current().stat
        st.task_state = lc.STATE_ON
        ini = st.ini_filename = str(tmp_path / "machine.ini")
        st.position, st.g5x_offset, st.g92_offset = (10., 0., -2. if stop_at == "retract" else 0.), (0.,)*9, (0.,)*9
        with g._link_lock:
            g._clear_session_caches()
        g._cmd_lock = None
        g._shared_status = t.starts._payload(inpos=True, current_vel=0.)
        other = g.ClientState(ip="b", ws=None, armed=True)
        c.writer.armed_link = other.armed_link = g.link()
        seen, pending, early, done = [], [], [], threading.Event()
        loop = None

        def abort():
            c.cmd.serial += 1
            done.set()

        async def stop():
            g._write_right.set(g._receipt_right(other, "abort"))
            return await g.handle_command({"cmd":"abort"}, True, other.conn_key)

        def schedule():
            pending.append(asyncio.create_task(stop()))

        def file(path):
            if path == ini:
                names = [frame.name for frame in traceback.extract_stack()]
                who = threading.current_thread().name
                seen.append((who, names[-7:-1]))
                if not early and running[0] and (
                    (stop_at == "unit" and "_declared_linear_unit" in names)
                    or (stop_at in ("start","retract") and "_command_facts" in names)
                ):
                    early.append(None)
                    lock = g._get_cmd_lock()
                    print("R837 lock", stop_at, lock.locked(), lock._open)
                    loop.call_soon_threadsafe(schedule, context=contextvars.Context())
                    early[0] = done.wait(0.4)
                    print("R837 blocked", stop_at, who, names[-7:-1], early)
                raise OSError("INI not readable")
            return t.TestTheInstallationsFacts.Ini(path)

        monkeypatch.setattr(g, "_ini_file", file)
        monkeypatch.setattr(g, "_linear_units_cache", None)
        monkeypatch.setattr(g, "_ts_basis", {3009:{"value":2., "origin":"read"}})
        running = [False]
        original = g._rfl_sequence
        async def start(*a, **kw):
            running[0] = True
            await original(*a, **kw)
        monkeypatch.setattr(g, "_rfl_sequence", start)
        msg = {"cmd":"auto_run", "line":2, "entry_x":11., "entry_units":"G21", "attempt":1,
               "check":{"calc":"none"}, **t.program(c)}

        if stop_at in ("start","retract"):
            del msg["entry_x"], msg["entry_units"]
            msg["safe_z"] = True
        async def run():
            nonlocal loop
            loop = asyncio.get_running_loop()
            g._write_right.set(g._receipt_right(c.writer, "auto_run"))
            one = await g.handle_command(msg, True, c.key)
            g._write_right.set(g._receipt_right(c.writer, "auto_run"))
            two = await g.handle_command({**msg, "consent":{"ask_id":one["ask"]["ask_id"], "kind":"unchecked"}}, True, c.key)
            assert two.get("rfl") == "accepted", two
            task = g._rfl_task
            if task:
                await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
            await asyncio.sleep(0)
            if not early:
                schedule()
            reply = await asyncio.wait_for(pending[0], 2)
            print("R837 stop", stop_at, two.get("rfl", two.get("error")), early, reply, c.writes(), done.is_set())
            assert reply["ok"] and done.is_set()
        with patch.dict(g._clients, {812:other}), patch.object(c.cmd, "abort", abort, create=True):
            asyncio.run(run())
        assert not g._command_inis
        assert not c.writes()
        if stop_at == "no_unit":
            assert g._rfl_status["phase"] == "positioning_failed"
        else:
            assert early == [True]
        assert all(name != "MainThread" for name, _ in seen)
```

## B · f31db96e2e971ddc27859ab96dd4e81b5715b8b5

Unter `lcnc-webui/` mit Lastsperre, zunächst `npm run build` am unveränderten Stand, dann die beiden vorhandenen Specs (31 bestanden). Für die Zusatzläufe die untenstehenden Proben erst nach dem Build in `e2e/` anlegen. Der Gateway-Mock sendet mit `setAxes` ein `viewer_init` und den angepassten Status (`e2e/mock-gateway.mjs:991–1012`). Die Ausgangslage ist das referenzierte, freigegebene Neunachsprofil mit aktivem Tastatur-Jog. Gemessen sind Fokus und gesendete Befehle.

```sh
npm run test:e2e -- --project=e2e --workers=1 jog-pages.spec.ts jog-buttons.spec.ts
npm run test:e2e -- --project=e2e --workers=1 r838.spec.ts
npm run test:e2e -- --project=e2e --workers=1 r838-rec.spec.ts
```

### MT-I343 · Wer bekommt die nächste Pfeiltaste?

| Fokus auf U V W | Ziel | Direkt nach Achswechsel | Während WS-Ausfall vor Achswechsel | Nach Neuverbindung |
| --- | --- | --- | --- | --- |
| W+ | XYZ | BODY | BODY | BODY |
| Seitenwahl U V W | XYZ | BODY | U V W | BODY |
| W+ | XYZAC | X Y Z | BODY | BODY |
| Seitenwahl U V W | XYZAC | BODY | U V W | BODY |

Nach dem Wechsel und beim wieder verbundenen, freigegebenen Mock folgte bei jedem `BODY` auf Pfeil rechts `jog_cont` für Achse 0 und beim Loslassen `jog_lease_end`. Bei Fokus auf X Y Z blieb die Befehlsliste leer. Während der Unterbrechung wurde keine Pfeiltaste gedrückt. Die Zwischenmessung trennt den früheren Fokusverlust bei W+ vom Entfernen der Seitenwahl.

### MT-I344 · Derselbe Wechsel mit gehaltener Pfeiltaste

Die X-Fahrt beginnt auf U V W. Erst nach beobachtetem `jog_cont` wird geblättert. Bei sichtbarem X Y Z wird das Ende der ursprünglichen Lease vor und nach `keyup` erfasst. Hier bleibt die Verbindung bestehen.

| Auslöser | Lease | `jog_lease_end` vor Loslassen, bis 900 ms | nach Loslassen, insgesamt |
| --- | --- | --- | --- |
| Klick auf X Y Z | 1 | [1] | [1] |
| U V W entfällt mit `setAxes(XYZAC)` | 1 | [] | [1] |

### Zusatzproben

`e2e/r838.spec.ts` ergab 4 rote und 2 grüne Fälle.

```ts
import { test, expect, type Page } from "./test";
import { ctl } from "./ctl";
import { openLayout, settleLayout, PROFILES, VIEWPORTS, type Profile } from "./layout-fixtures";

const [XYZ, XYZAC] = PROFILES;
const NINE: Profile = { name: "9axis", axes: [..."XYZABCUVW"], kins: null };
const buttons = (p: Page) => p.locator('[data-strip="jog"]');
const radio = (p: Page, name: string) => buttons(p).getByRole("radio", { name, exact: true });
const uvw = (p: Page) => radio(p, "U V W");
async function sent() {
  return ((await ctl({op:"lastCmds"})) as {cmds:{cmd:string,axis?:number,lease?:number}[]}).cmds.filter(c => c.cmd.startsWith("jog_"));
}
async function start(page: Page) {
  await openLayout(page, NINE, VIEWPORTS[0]);
  await ctl({ op: "raw", frame: { type:"settings_init", settings:{keyboard:{jogEnabled:true,buttonsEnabled:true}} } });
  await uvw(page).click();
  await expect(uvw(page)).toBeChecked();
}
async function change(page: Page, to: Profile) {
  await ctl({op:"setAxes", axes:to.axes});
  await expect(page.locator("input.setupInput")).toHaveCount(to.axes.length);
  await expect(buttons(page).locator(".jogLabel").filter({visible:true, hasText:"X+"})).toHaveCount(1);
  await settleLayout(page);
}
for (const to of [XYZ, XYZAC]) for (const source of ["button","radio"]) {
  test("focus " + source + " to " + to.name, async ({page}) => {
    await start(page);
    const was = source === "button" ? buttons(page).getByRole("button",{name:"W+",exact:true}) : uvw(page);
    await was.focus();
    await expect(was).toBeFocused();
    await change(page, to);
    const focused = await page.evaluate(() => [document.activeElement?.tagName,document.activeElement?.getAttribute("data-label")]);
    await ctl({op:"clearCmds"});
    await page.keyboard.down("ArrowRight");
    if (focused[0] === "BODY") await expect.poll(async () => (await sent()).some(c=>c.cmd==="jog_cont"),{timeout:1600}).toBe(true);
    await page.keyboard.up("ArrowRight");
    await settleLayout(page);
    const log = (await sent()).map(c=>[c.cmd,c.axis]);
    console.log("R838 focus",source,to.name, JSON.stringify({focused,log}));
    expect(log.filter(c=>c[0]==="jog_cont")).toHaveLength(0);
    expect(focused[0]).not.toBe("BODY");
  });
}
for (const manual of [true,false]) {
  test("running jog, manual turn " + manual, async ({page}) => {
    await start(page);
    await page.evaluate(()=> (document.activeElement as HTMLElement)?.blur());
    await ctl({op:"clearCmds"});
    await page.keyboard.down("ArrowRight");
    await expect.poll(async()=> (await sent()).find(c=>c.cmd==="jog_cont")?.lease).toEqual(expect.any(Number));
    const lease=(await sent()).find(c=>c.cmd==="jog_cont")!.lease;
    if (manual) await radio(page, "X Y Z").click();
    else await change(page,XYZAC);
    await expect(radio(page, "X Y Z")).toBeChecked();
    const ended=async()=> (await sent()).filter(c=>c.cmd==="jog_lease_end").map(c=>c.lease);
    try {
      await expect.poll(ended,{timeout:900}).toEqual([lease]);
    } finally {
      const before=await ended();
      await page.keyboard.up("ArrowRight");
      await expect.poll(ended).toEqual([lease]);
      console.log("R838 stop",JSON.stringify({manual,lease,before,after:await ended()}));
    }
  });
}
```

Für `e2e/r838-rec.spec.ts` den ersten Teil bis ausschließlich `for (const manual` übernehmen. Dort `await change(page, to);` durch diesen Block ersetzen. Vier Fälle rot, auch bei der Wiederholung mit zusätzlicher Zwischenmessung (`R838 gap`).

```ts
    await ctl({op:"refuseWs", on:true});
    try {
      await ctl({op:"shutdownClose"});
      await expect(page.locator(".pill.armed")).toHaveCount(0);
      console.log("R838 gap",source,to.name, await page.evaluate(() => JSON.stringify([document.activeElement?.tagName,document.activeElement?.getAttribute("data-label")])));
      await ctl({op:"setAxes",axes:to.axes});
    } finally { await ctl({op:"refuseWs",on:false}); }
    await expect(page.locator(".pill.armed")).toHaveCount(1,{timeout:20000});
    await expect(page.locator("input.setupInput")).toHaveCount(to.axes.length);
    await ctl({op:"raw",frame:{type:"settings_init",settings:{keyboard:{jogEnabled:true,buttonsEnabled:true}}}});
    await settleLayout(page);
```

### Gegenkontrolle in einer temporären Kopie

Nur dort `emit("navigate")` samt Bedingung aus `turnPage` entfernt und den bisherigen `watch(page, …)` in `JogStrip.vue` wie unten ersetzt. Nach `node_modules/.bin/vite build` liefen beide Zusatzdateien zusammen. Die erste Variante ohne `() => can.value.jog` und ohne Prüfung auf `:disabled` erreichte 8/10. Beide Wechsel von W+ mit Verbindungsunterbrechung blieben rot. Mit der zusätzlichen Beobachtung bestanden 10/10. In der Lücke stand der Fokus auf U V W, danach bei XYZ auf Cont und bei XYZAC auf X Y Z. Beide Wechsel beendeten die Lease vor dem Loslassen genau einmal. Die Kopie dient der Ursachenprüfung. Der Produktstand blieb unverändert.

```ts
watch([page, pageOptions, () => can.value.jog], ([now], [before]) => {
  if (now !== before) emit("navigate");
  if (chosenPage.value !== now) chosenPage.value = now;
  const strip = pagesRef.value?.closest(".stripSection");
  const active = document.activeElement;
  if (!strip || !active || !(pagesRef.value?.contains(active) || strip.querySelector(".pageChoice")?.contains(active))) return;
  void nextTick(() => {
    if (!active.matches(":disabled") && active.isConnected && !active.closest(".pageOff")) return;
    if (document.activeElement !== document.body && document.activeElement !== active) return;
    const choice = strip.querySelector<HTMLElement>('.pageChoice [role="radio"][tabindex="0"]');
    if (choice) choice.focus();
    else focusStep();
  });
}, { flush: "pre" });
```
