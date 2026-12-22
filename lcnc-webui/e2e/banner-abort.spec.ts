// The banner Abort (central Abort, plan v1 §3 + v2 §4/§5; Codex R505/R506,
// R514 Part 2; operator 2026-11-26): ALWAYS in its own slot at the banner's
// right end, always live, the size of the other banner buttons; it fires on
// RELEASE (a tap, the panel's long press, Enter / Space — once per key
// press), never moves under a held press, stays whole and reachable with a
// dialog or an input helper open, and answers AT the button for the request
// its own press sent: not sent / no reply / not taken / queued — nothing for
// a written abort. Without a status of this connection the banner reads
// WAITING FOR MACHINE STATUS and the Abort still answers.
//
// "Whole" = 13 hit points (3 × 3 at the quarters + the 4 edge midpoints 2 px
// in), each topmost on the button or a child. Every expectation about a
// command is on what the mock gateway RECEIVED.
import { test, expect, type Page, type Locator } from "./test";
import { ctl, MOCK } from "./ctl";
import { PROFILES, openLayout, setLayoutState, enterStripState, settleLayout, type LayoutViewport } from "./layout-fixtures";
import { clickMore } from "./more";

const P = PROFILES[0];
const ABORT = '.statusBanner [data-banner-abort]';
const HINT = "[data-btn-hint]";
const MESSAGE = "Banner probe message — a long operator message the banner must hold without moving its Abort";
const NOT_SENT = "Not sent — no connection to the gateway";
const NO_REPLY = "No reply from the gateway — press E-Stop if it moves";
const NOT_TAKEN = "Abort not taken — press E-Stop if it still moves";
const QUEUED = "Abort queued — outcome not reported";

type Sent = { cmd?: string; [k: string]: unknown };
async function aborts(): Promise<Sent[]> {
  return (((await ctl({ op: "lastCmds" })) as { cmds?: Sent[] }).cmds ?? []).filter(c => c.cmd === "abort");
}

type Whole = { ok: boolean; why: string; rect: number[] | null; disabled: boolean };
async function whole(page: Page, sel = ABORT): Promise<Whole> {
  return page.evaluate((s) => {
    const e = document.querySelector(s) as HTMLButtonElement | null;
    if (!e) return { ok: false, why: "missing", rect: null, disabled: true };
    const r = e.getBoundingClientRect();
    const r1 = (v: number) => Math.round(v * 10) / 10;
    const rect = [r1(r.left), r1(r.top), r1(r.width), r1(r.height)];
    if (r.width === 0 || r.height === 0) return { ok: false, why: "zero", rect, disabled: e.disabled };
    const mx = (r.left + r.right) / 2, my = (r.top + r.bottom) / 2, qw = r.width / 4, qh = r.height / 4;
    const pts: Array<[number, number]> = [[r.left + 2, my], [r.right - 2, my], [mx, r.top + 2], [mx, r.bottom - 2]];
    for (const x of [mx - qw, mx, mx + qw]) for (const y of [my - qh, my, my + qh]) pts.push([x, y]);
    const bad: string[] = [];
    for (const [x, y] of pts) {
      if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) { bad.push(`out@${Math.round(x)},${Math.round(y)}`); continue; }
      const h = document.elementFromPoint(x, y);
      if (!h || !(h === e || e.contains(h))) bad.push(`${h ? String(h.className || h.tagName).slice(0, 40) : "none"}@${Math.round(x)},${Math.round(y)}`);
    }
    return { ok: bad.length === 0, why: bad.slice(0, 3).join(" "), rect, disabled: e.disabled };
  }, sel);
}

async function bannerState(page: Page, state: string) {
  await ctl({ op: "status_delta", envelope: { safety_trip: null, safety_chain_incomplete: null, rfl_spindle_open: null }, data: { program_unconfirmed: null } });
  switch (state) {
    case "rest": await setLayoutState(page, P, "homed"); break;
    case "running": await setLayoutState(page, P, "running"); break;
    case "paused": await setLayoutState(page, P, "paused"); break;
    case "disarmed": await setLayoutState(page, P, "disarmed"); break;
    case "estop": await setLayoutState(page, P, "estop"); break;
    case "message-running":
      await setLayoutState(page, P, "running");
      await ctl({ op: "raw", frame: { type: "reply", cmd: "banner-probe", ok: false, error: MESSAGE } });
      break;
    case "trip":
      await setLayoutState(page, P, "estop");
      await ctl({ op: "status_delta", envelope: { safety_trip: { reason: "hal_heartbeat_timeout", id: "banner-abort-1" } }, data: {} });
      for (let i = 0; i < 3; i++) await ctl({ op: "raw", frame: { type: "reply", cmd: "banner-probe", ok: false, error: MESSAGE } });
      await expect(page.locator(".statusBanner")).toContainText("SAFETY TRIPPED");
      await expect(page.locator(".statusBanner").getByRole("button", { name: "Acknowledge", exact: true })).toBeVisible();
      break;
    case "chain-spindle":
      await setLayoutState(page, P, "running");
      await ctl({ op: "status_delta", envelope: { safety_chain_incomplete: MESSAGE, rfl_spindle_open: { direction: 1, speed: 1000 } }, data: {} });
      await expect(page.locator(".statusBanner .bannerBehind")).toBeVisible();
      break;
    case "all-actions":
      // the widest set that stands together: a line with its button (Load
      // program), Home All, the message count, Refresh
      await setLayoutState(page, P, "unhomed");
      await ctl({ op: "raw", frame: { type: "status_error", error: "probe: LinuxCNC gone" } });
      await ctl({ op: "status_delta", data: { program_unconfirmed: "/home/cnc/linuxcnc/nc_files/a-very-long-program-name-for-the-banner.ngc" } });
      for (let i = 0; i < 12; i++) await ctl({ op: "raw", frame: { type: "reply", cmd: "banner-probe", ok: false, error: MESSAGE } });
      await expect(page.locator(".statusBanner").getByRole("button", { name: "Refresh", exact: true })).toBeVisible();
      await expect(page.locator(".statusBanner").getByRole("button", { name: "Load program", exact: true })).toBeVisible();
      await expect(page.locator(".statusBanner").getByRole("button", { name: "Home All", exact: true })).toBeVisible();
      break;
  }
  await settleLayout(page);
}

const VPS: LayoutViewport[] = [
  { name: "fullhd-touch", width: 1920, height: 1080, touch: true },
  { name: "1280-touch", width: 1280, height: 800, touch: true },
  { name: "1000-desktop", width: 1000, height: 800, touch: false },
  { name: "portrait-touch", width: 900, height: 1200, touch: true },
  // 900 × 1200 under real 150 % zoom: 595 CSS px wide (measured with
  // Chromium's own zoom, bannerAbortZoom.mjs, desktop density): the narrow
  // header wraps there, and a pill that grew with a state moved the banner
  // 14.7 px
  { name: "portrait-150-css", width: 595, height: 795, touch: false },
];
const STATES = ["rest", "running", "message-running", "paused", "disarmed", "estop", "trip", "chain-spindle", "all-actions"];

for (const vp of VPS) {
  test(`always there, live, whole, the other buttons' size, one place in every state — ${vp.name}`, async ({ page }) => {
    test.setTimeout(90_000);
    await openLayout(page, P, vp);
    const rows: Array<{ state: string } & Whole & { banner: number; top: number; peers: number[]; hdr: string[] }> = [];
    for (const state of STATES) {
      await bannerState(page, state);
      const w = await whole(page);
      const geo = await page.evaluate(() => {
        const b = document.querySelector(".statusBanner")!.getBoundingClientRect();
        const peers = [...document.querySelectorAll(".statusBanner .bannerActions button")]
          .map(e => Math.round(e.getBoundingClientRect().height * 10) / 10);
        // every header item's width: the narrow header wraps by them, so
        // none may change with a state (the LinuxCNC pill's error label did)
        const hdr = [...document.querySelectorAll("header.hdr .title, header.hdr .hdrRight > *")]
          .map((e, i) => `${i}:${String((e as HTMLElement).className).split(" ")[0]}=${Math.round(e.getBoundingClientRect().width * 10) / 10}`);
        return { banner: Math.round(b.height * 10) / 10, top: Math.round(b.top * 10) / 10, peers, hdr };
      });
      rows.push({ state, ...w, ...geo });
    }
    const fail: string[] = [];
    const ref = rows[0]!;
    for (const r of rows) {
      if (!r.rect) { fail.push(`${r.state}: no Abort`); continue; }
      if (r.disabled) fail.push(`${r.state}: Abort disabled`);
      if (!r.ok) fail.push(`${r.state}: Abort not whole (${r.why})`);
      if (JSON.stringify(r.rect) !== JSON.stringify(ref.rect)) fail.push(`${r.state}: Abort moved ${JSON.stringify(ref.rect)} -> ${JSON.stringify(r.rect)}`);
      if (r.banner !== ref.banner) fail.push(`${r.state}: the banner's height changed ${ref.banner} -> ${r.banner}`);
      if (r.top !== ref.top) fail.push(`${r.state}: the banner's top moved ${ref.top} -> ${r.top} (something above it grew)`);
      const grew = r.hdr.filter((h, i) => h !== ref.hdr[i]);
      if (grew.length || r.hdr.length !== ref.hdr.length) fail.push(`${r.state}: a header item changed width ${JSON.stringify(grew)} (was ${JSON.stringify(ref.hdr)})`);
      for (const h of r.peers) if (h !== r.rect[3]) fail.push(`${r.state}: a banner button ${h} px high beside the Abort's ${r.rect[3]}`);
    }
    expect(rows.some(r => r.peers.length > 0), "a state with banner buttons beside the Abort").toBe(true);
    expect(fail).toEqual([]);
  });
}

// Codex R763 MT-I233 / MT-I234: the safety chain's line, the open spindle's
// mark and the widest row of buttons together, then both notes in the message
// center over a full list — each still readable, the list still in reach.
// 1024: the narrowest width class with both on one line.
for (const vp of [...VPS.filter(v => v.width <= 1280), { name: "1024-touch", width: 1024, height: 768, touch: true }]) {
  test(`the chain line, the spindle's mark and the message list all keep their room — ${vp.name}`, async ({ page }) => {
    test.setTimeout(60_000);
    const REASON = "watchdog (webui-safety) not connected — heartbeat safety inactive; trip latch (webui-hb-latch) not in HAL — stall would not trip ESTOP";
    await openLayout(page, P, vp);
    await setLayoutState(page, P, "unhomed");
    await ctl({ op: "raw", frame: { type: "status_error", error: "probe: LinuxCNC gone" } });
    const say = (chain: string | null, open: boolean) => ctl({ op: "status_delta",
      envelope: { safety_chain_incomplete: chain, rfl_spindle_open: open ? { direction: 1, speed: 1000 } : null }, data: { spindle_direction: 0 } });
    const banner = page.locator(".statusBanner"), line = banner.locator(".bannerContent > .bannerError");
    const mark = banner.locator(".bannerBehind");
    await say(REASON, false);
    for (let i = 0; i < 12; i++) await ctl({ op: "raw", frame: { type: "reply", cmd: "banner-probe", ok: false, error: `probe ${i}` } });
    for (const name of ["Home All", "Refresh", "12 messages", "Abort"])
      await expect(banner.getByRole("button", { name, exact: true })).toBeVisible();
    await expect(line).toContainText("SAFETY CHAIN INCOMPLETE");
    const at = () => page.evaluate(() => {
      const box = (sel: string) => { const r = document.querySelector(sel)?.getBoundingClientRect(); return r && [r.x, r.y, r.width, r.height]; };
      const m = document.querySelector(".bannerBehind"), c = document.querySelector(".bannerContent")!.getBoundingClientRect();
      const r = m?.getBoundingClientRect();
      return { abort: box("[data-banner-abort]"), banner: box(".statusBanner"), line: box(".bannerContent > .bannerError")![2]!,
               cut: m ? m.scrollWidth - m.clientWidth : 0, over: r ? Math.max(r.right - c.right, c.left - r.left, r.bottom - c.bottom, c.top - r.top) : 0 };
    });
    await settleLayout(page);
    const alone = await at();
    await say(REASON, true);
    await expect(mark).toBeVisible();
    await settleLayout(page);
    const both = await at();
    expect({ abort: both.abort, banner: both.banner }, "nothing moves").toEqual({ abort: alone.abort, banner: alone.banner });
    expect(both.line, "the safety line stays readable").toBeGreaterThan(150);
    expect(both.cut).toBeLessThanOrEqual(0);
    expect(both.over).toBeLessThanOrEqual(0.5);

    await mark.click();
    const notes = page.locator(".msgContent .statusNote.error");
    const reach = (sel: string) => page.locator(sel).evaluate(el => {
      el.scrollIntoView({ block: "center", behavior: "instant" });
      const r = el.getBoundingClientRect(), x = r.x + r.width / 2;
      let hit = 0;
      for (let y = Math.ceil(r.top); y < r.bottom; y++) if (el.contains(document.elementFromPoint(x, y))) hit++;
      return hit / r.height;
    });
    for (const [chain, open] of [[REASON, true], [REASON, false], [null, true]] as const) {
      await say(chain, open);
      await expect(notes).toHaveCount(chain && open ? 2 : 1);
      await settleLayout(page);
      for (const sel of [".msgTable tbody tr:first-child", ".msgTable tbody tr:last-child", ".msgSearchRow",
                         ...(chain && open ? ["nth=0", "nth=1"] : ["nth=0"]).map(n => `.msgContent .statusNote.error >> ${n}`)])
        expect(await reach(sel), `${sel} in reach (chain ${!!chain}, spindle ${open})`).toBeGreaterThan(0.9);
    }
  });
}

test("no LinuxCNC state changes the header's height — a width sweep where the narrow header wraps", async ({ page }) => {
  // The real risk: the header's right group wraps by its content, so a label
  // that grows with a state adds a row at SOME width and the banner and its
  // Abort move (measured 14.7 px at 595 CSS px under real 150 % zoom). Where
  // the row breaks depends on fonts and density, so the sweep crosses the
  // narrow portrait in 4 px steps, each width at rest and with a LinuxCNC
  // error (the pill showed "LCNC error" instead of "LCNC: -").
  test.setTimeout(120_000);
  await openLayout(page, P, { name: "sweep", width: 640, height: 800, touch: false });
  // quiet: no status answers the page's heartbeats, so a LinuxCNC error
  // stays until the next scripted status (every status frame clears it)
  await ctl({ op: "quiet", on: true });
  const read = () => page.evaluate(() => {
    const h = document.querySelector("header.hdr")!.getBoundingClientRect().height;
    const tops = new Set([...document.querySelectorAll("header.hdr .hdrRight > *")]
      .map(e => Math.round(e.getBoundingClientRect().top)));
    return { h: Math.round(h * 10) / 10, rows: tops.size, top: Math.round(document.querySelector(".statusBanner")!.getBoundingClientRect().top * 10) / 10 };
  });
  const moved: string[] = [];
  let wraps = 0;
  for (let w = 548; w <= 700; w += 4) {
    await page.setViewportSize({ width: w, height: 800 });
    await bannerState(page, "rest");
    const at = await read();
    if (at.rows > 1) wraps++;
    await ctl({ op: "raw", frame: { type: "status_error", error: "probe: LinuxCNC gone" } });
    await expect(page.locator("header.hdr .pill.bad")).toHaveCount(1);
    await settleLayout(page);
    const err = await read();
    if (err.h !== at.h || err.top !== at.top || err.rows !== at.rows)
      moved.push(`${w}px: header ${at.h} -> ${err.h} (rows ${at.rows} -> ${err.rows}), banner top ${at.top} -> ${err.top}`);
  }
  expect(wraps, "the sweep crosses widths where the header's right group wraps").toBeGreaterThan(0);
  expect(moved, "a LinuxCNC state changed the header's height").toEqual([]);
});

// Codex R525 MT-I65: the configuration's name arrives at ANY time — the
// first viewer_init, a reconnect to another configuration — and the narrow
// header wraps by its content, so the name may add a row while the Abort,
// operable before the first status, is held (16 px at 556 px). Its words
// wait until every press has had its click. Each check names the receipt
// (the page handled the viewer_init: a counter on the worker's relay), the
// Abort's place under the held press, the old words, then the new words
// after the click and exactly one Abort.
const INIT_BASE = { units: "mm", stl_base_url: "/machine/", parts: [], kinematics: [], axes: ["X", "Y", "Z"],
  machine_bounds: { origin: [0, 0, 0], size: [100, 100, 100] } };
const named = (n: string) => ({ ...INIT_BASE, ini_config: { ini_filename: `/home/cnc/linuxcnc/configs/${n}/sim.ini` } });

/** The worker's relay counted on the page; with `e2eHoldInit` in the
 *  session the worker holds every viewer_init until `__releaseInit()`. */
async function watchInits(page: Page) {
  await page.addInitScript(() => {
    const W = window as unknown as { Worker: typeof Worker; __initSeen: number; __initTexts: string[]; __releaseInit?: () => void };
    const Original = W.Worker;
    W.__initSeen = 0;
    W.__initTexts = [];
    W.Worker = class extends Original {
      constructor(url: string | URL, opts?: WorkerOptions) {
        if (String(url).includes("wsWorker") && sessionStorage.getItem("e2eHoldInit") === "1") {
          const abs = new URL(String(url), location.href).href;
          // The page's first messages (its "connect") may arrive before the
          // imported worker has set its onmessage: they wait here and are
          // dispatched again once it has (else the worker never connects —
          // the gate's run lost that race under load). The import starts
          // 200 ms late: every run takes that path, never by luck.
          const src = `const send=self.postMessage.bind(self);let held=[];let holding=true;let ready=false;const early=[];`
            + `self.postMessage=(m,...r)=>{if(holding&&m&&m.type==='message'&&typeof m.data==='string'&&m.data.includes('"viewer_init"')){held.push([m,r]);return;}send(m,...r)};`
            + `self.addEventListener('message',e=>{if(e.data&&e.data.e2eRelease){e.stopImmediatePropagation();holding=false;for(const [m,r] of held)send(m,...r);held=[];return;}`
            + `if(!ready){e.stopImmediatePropagation();early.push(e.data);}});`
            + `setTimeout(()=>import(${JSON.stringify(abs)}).then(()=>{ready=true;for(const d of early)self.dispatchEvent(new MessageEvent('message',{data:d}));early.length=0;}),200);`;
          super(URL.createObjectURL(new Blob([src], { type: "text/javascript" })), { ...opts, type: "module" });
          W.__releaseInit = () => this.postMessage({ e2eRelease: true });
        } else {
          super(url, opts);
        }
        // counted AFTER the page's own handler: a task after the dispatch
        // (and its microtasks — Vue's render) has run
        this.addEventListener("message", (ev: MessageEvent) => {
          const d = ev.data;
          if (d && d.type === "message" && typeof d.data === "string" && d.data.includes('"viewer_init"'))
            setTimeout(() => { W.__initSeen++; W.__initTexts.push(d.data); }, 0);
        });
      }
    } as typeof Worker;
  });
}
const initsSeen = (page: Page) => page.evaluate(() => (window as unknown as { __initSeen: number }).__initSeen);
/** Handled viewer_inits that name this configuration. */
const initsNamed = (page: Page, name: string) => page.evaluate((n) =>
  (window as unknown as { __initTexts: string[] }).__initTexts.filter(t => t.includes(`/configs/${n}/`)).length, name);
const frames2 = (page: Page) => page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
const abortRect = async (page: Page) => (await whole(page)).rect!;

test("the configuration's name lands between presses — first receipt, a width sweep, a reconnect (R525 MT-I65)", async ({ page }) => {
  test.setTimeout(240_000);
  await watchInits(page);
  await ctl({ op: "reset" });
  await ctl({ op: "withholdStatus", on: true });
  await ctl({ op: "setViewerInit", data: INIT_BASE });
  await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
  await page.setViewportSize({ width: 640, height: 795 });
  await page.goto(MOCK);
  const pill = page.locator("header.hdr .hdrRight > .pill").nth(2);
  await expect(page.locator(".statusBanner .bannerContent")).toHaveText("WAITING FOR MACHINE STATUS");
  await expect(pill).toHaveText("LCNC: -");
  await page.evaluate(() => document.fonts.ready);

  // The sweep: at each width the name arrives once without a press (where
  // it moves the Abort: the precondition that this guard can fail) and once
  // under a held press (the Abort stays, the words wait for the click).
  const moves: number[] = [];
  const held: string[] = [];
  for (let w = 548; w <= 700; w += 4) {
    await page.setViewportSize({ width: w, height: 795 });
    await ctl({ op: "setViewerInit", data: INIT_BASE });
    await expect(pill).toHaveText("LCNC: -");
    await frames2(page);
    const r0 = await abortRect(page);
    await ctl({ op: "setViewerInit", data: named("3axis_xyz") });
    await expect(pill).toHaveText("3axis_xyz");
    await frames2(page);
    const r1 = await abortRect(page);
    if (Math.abs(r1[1]! - r0[1]!) > 0.5) moves.push(w);
    await ctl({ op: "setViewerInit", data: INIT_BASE });
    await expect(pill).toHaveText("LCNC: -");
    await frames2(page);
    const before = await abortRect(page);
    await page.mouse.move(before[0]! + before[2]! / 2, before[1]! + before[3]! / 2);
    await page.mouse.down();
    const n = await initsSeen(page);
    await ctl({ op: "setViewerInit", data: named("3axis_xyz") });
    await expect.poll(() => initsSeen(page)).toBeGreaterThan(n);
    await frames2(page);
    const after = await abortRect(page);
    const words = await pill.textContent();
    if (JSON.stringify(after) !== JSON.stringify(before) || words !== "LCNC: -")
      held.push(`${w}px: ${JSON.stringify(before)} -> ${JSON.stringify(after)}, pill "${words}"`);
    await page.mouse.up();
    await expect(pill).toHaveText("3axis_xyz");
  }
  expect(moves.length, "the sweep crosses a width where the name moves the Abort").toBeGreaterThan(0);
  expect(held, "the name moved the held Abort").toEqual([]);

  // The REAL first receipt: the reloaded page's first viewer_init is held
  // in the worker and let go while the mouse is down on the Abort.
  const at = moves[0]!;
  await page.setViewportSize({ width: at, height: 795 });
  await ctl({ op: "setViewerInit", data: named("3axis_xyz") });
  await page.evaluate(() => sessionStorage.setItem("e2eHoldInit", "1"));
  await page.reload();
  await expect(page.locator(".statusBanner .bannerContent")).toHaveText("WAITING FOR MACHINE STATUS");
  await expect(pill).toHaveText("LCNC: -");
  await page.evaluate(() => document.fonts.ready);
  await frames2(page);
  expect(await initsSeen(page), "the first viewer_init is held").toBe(0);
  await ctl({ op: "clearCmds" });
  const b0 = await abortRect(page);
  await page.mouse.move(b0[0]! + b0[2]! / 2, b0[1]! + b0[3]! / 2);
  await page.mouse.down();
  await page.evaluate(() => (window as unknown as { __releaseInit: () => void }).__releaseInit());
  await expect.poll(() => initsSeen(page)).toBeGreaterThan(0);
  await frames2(page);
  expect(await abortRect(page), "the first configuration moved the held Abort").toEqual(b0);
  await expect(pill).toHaveText("LCNC: -");
  await page.mouse.up();
  await expect(pill).toHaveText("3axis_xyz");
  await expect.poll(async () => (await aborts()).length).toBe(1);
  await page.evaluate(() => sessionStorage.removeItem("e2eHoldInit"));

  // A reconnect to ANOTHER configuration under a held press. The press comes
  // FIRST and the other configuration only after it: the page reconnects in
  // a loop meanwhile, and the mock sends every attempt its connect frames —
  // the current viewer_init included — before it refuses the attempt's hello
  // (refuseWs). Set before the press, the new name could land before the
  // press began (merge gate mg-integ2: the pill changed 1 s before the
  // pointerdown, no press in progress). The receipt is the page's handling
  // of a viewer_init that NAMES the new configuration, not any viewer_init
  // (each refused attempt delivers the old one too).
  await ctl({ op: "refuseWs", on: true });
  await ctl({ op: "shutdownClose" });
  await expect(page.locator(".statusBanner")).toContainText(/DISCONNECTED|shutting down/i);
  await frames2(page);
  const c0 = await abortRect(page);
  await page.mouse.move(c0[0]! + c0[2]! / 2, c0[1]! + c0[3]! / 2);
  await page.mouse.down();
  expect(await initsNamed(page, "another_machine_configuration"), "no receipt of the other configuration before the press").toBe(0);
  await ctl({ op: "setViewerInit", data: named("another_machine_configuration") });
  await ctl({ op: "refuseWs", on: false });
  await expect.poll(() => initsNamed(page, "another_machine_configuration"), { timeout: 30_000 }).toBeGreaterThan(0);
  await expect(page.locator(".statusBanner .bannerContent")).toHaveText("WAITING FOR MACHINE STATUS");
  await frames2(page);
  expect(await abortRect(page), "the reconnect's configuration moved the held Abort").toEqual(c0);
  await expect(pill).toHaveText("3axis_xyz");
  await page.mouse.up();
  await expect(pill).toHaveText("another_machine_configuration");
});

test("the slot holds its place when the actions need more than their box", async ({ page }) => {
  // a constructed overflow: the actions are forced wider than the banner
  // minus the slot (no measured state did that) — the Abort stays whole
  await openLayout(page, P, { name: "narrow", width: 700, height: 900, touch: false });
  await bannerState(page, "all-actions");
  await page.evaluate(() => {
    const a = document.querySelector(".statusBanner .bannerActions") as HTMLElement;
    for (const b of a.querySelectorAll("button")) (b as HTMLElement).style.minWidth = "260px";
  });
  await settleLayout(page);
  const w = await whole(page);
  expect(w.ok, w.why).toBe(true);
  const box = await page.locator(".statusBanner").boundingBox();
  expect(w.rect![0] + w.rect![2]).toBeLessThanOrEqual(box!.x + box!.width);
});

// the presses below are touches: a context with touch input
test.describe("touch presses", () => {
test.use({ hasTouch: true });

async function openTouch(page: Page) {
  await openLayout(page, P, { name: "1280-touch", width: 1280, height: 800, touch: true });
  await ctl({ op: "clearCmds" });
}

/** The panel's long press as the flight recorder captured it: pointerdown,
 *  the long-press contextmenu, the release — NO click (releaseClick.ts
 *  gives the click). `moveBy` slides off first. */
async function panelLongPress(target: Locator, ms: number, moveBy = 0) {
  await target.evaluate(async (el, o) => {
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const ev = (type: string, cx: number, cy: number) => new PointerEvent(type, {
      bubbles: true, cancelable: true, composed: true, pointerId: 51, pointerType: "touch", isPrimary: true,
      clientX: cx, clientY: cy, button: type === "pointermove" ? -1 : 0, buttons: type === "pointerup" ? 0 : 1,
    });
    el.dispatchEvent(ev("pointerdown", x, y));
    await new Promise(res => setTimeout(res, 650));
    if (o.moveBy) el.dispatchEvent(ev("pointermove", x + o.moveBy, y));
    el.dispatchEvent(ev("contextmenu", x, y));
    await new Promise(res => setTimeout(res, Math.max(0, o.ms - 650)));
    const ux = x + o.moveBy;
    (document.elementFromPoint(ux, y) ?? el).dispatchEvent(ev("pointerup", ux, y));
  }, { ms, moveBy });
}

test("fires on release, once: a tap, a 2 s hold, a long touch the browser clicks, Enter, Space", async ({ page }) => {
  await openTouch(page);
  const abort = page.locator(ABORT);
  await abort.tap();
  await expect.poll(async () => (await aborts()).length).toBe(1);
  await ctl({ op: "clearCmds" });
  // the operator's 2 s hold on the panel (machine 2026-11-27: today's Abort
  // fires on tap and on a 2 s hold — the release click, P1a)
  await panelLongPress(abort, 2000);
  await expect.poll(async () => (await aborts()).length).toBe(1);
  await ctl({ op: "clearCmds" });
  const b = (await abort.boundingBox())!;
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: b.x + b.width / 2, y: b.y + b.height / 2, id: 1 }] });
  await page.waitForTimeout(900);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await expect.poll(async () => (await aborts()).length).toBe(1);
  await page.waitForTimeout(300);
  expect(await aborts()).toHaveLength(1);
  await ctl({ op: "clearCmds" });
  await abort.focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press(" ");
  await expect.poll(async () => (await aborts()).length).toBe(2);
  // a held key's repeats send nothing more
  await ctl({ op: "clearCmds" });
  await abort.focus();
  // a held key: Playwright's keydowns after the first carry `repeat` (trusted)
  for (let i = 0; i < 6; i++) await page.keyboard.down("Enter");
  await page.keyboard.up("Enter");
  await page.waitForTimeout(300);
  expect(await aborts()).toHaveLength(1);
});

test("a press that slides off acts nowhere", async ({ page }) => {
  await openTouch(page);
  await panelLongPress(page.locator(ABORT), 900, 60);
  await page.waitForTimeout(400);
  expect(await aborts()).toHaveLength(0);
});

test("nothing moves under a held press: the banner changes state, one abort at the release", async ({ page }) => {
  await openLayout(page, P, { name: "1280", width: 1280, height: 800, touch: false });
  await bannerState(page, "running");
  await ctl({ op: "clearCmds" });
  const at = (await whole(page)).rect!;
  await page.mouse.move(at[0] + at[2] / 2, at[1] + at[3] / 2);
  await page.mouse.down();
  for (const state of ["paused", "trip", "all-actions", "rest", "disarmed", "running"]) {
    await bannerState(page, state);
    expect((await whole(page)).rect, `held through ${state}`).toEqual(at);
  }
  expect(await aborts()).toHaveLength(0);
  await page.mouse.up();
  await expect.poll(async () => (await aborts()).length).toBe(1);
});

test("whole and in Tab reach with a dialog open; whole with the number keypad and the text keyboard", async ({ page }) => {
  await openTouch(page);
  // the text keyboard (MDI line)
  await enterStripState(page, P, "gcode-keypad");
  let w = await whole(page);
  expect(w.ok, `text keyboard: ${w.why}`).toBe(true);
  await openTouch(page);
  await enterStripState(page, P, "keypad-setup");
  w = await whole(page);
  expect(w.ok, `number keypad: ${w.why}`).toBe(true);
  await openTouch(page);
  // a dialog with its number keypad (Tools › New)
  await enterStripState(page, P, "keypad-panel");
  w = await whole(page);
  expect(w.ok, `dialog + keypad: ${w.why}`).toBe(true);
  await page.locator(ABORT).tap();
  await expect.poll(async () => (await aborts()).length, "pressable over an open dialog").toBe(1);
  // Tab from inside the dialog reaches the banner Abort (the dialog focus scope)
  await openLayout(page, P, { name: "1280", width: 1280, height: 800, touch: false });
  await page.getByRole("tab", { name: "Tools", exact: true }).click();
  await clickMore(page.locator(".toolsHead"), "New");
  await expect(page.locator(".editDialog")).toBeVisible();
  let reached = false;
  for (let i = 0; i < 60 && !reached; i++) {
    await page.keyboard.press("Tab");
    reached = await page.evaluate((s) => document.activeElement === document.querySelector(s), ABORT);
  }
  expect(reached, "Tab from the dialog reaches the banner Abort").toBe(true);
  await ctl({ op: "clearCmds" });
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await aborts()).length).toBe(1);
});

test("in Tab reach at rest", async ({ page }) => {
  await openLayout(page, P, { name: "1280", width: 1280, height: 800, touch: false });
  let reached = false;
  for (let i = 0; i < 40 && !reached; i++) {
    await page.keyboard.press("Tab");
    reached = await page.evaluate((s) => document.activeElement === document.querySelector(s), ABORT);
  }
  expect(reached).toBe(true);
});

test("the answer at the button: not taken, queued, nothing for a written abort", async ({ page }) => {
  await openTouch(page);
  const abort = page.locator(ABORT);
  await abort.tap();
  await expect.poll(async () => (await aborts()).length).toBe(1);
  await page.waitForTimeout(500);
  await expect(page.locator(HINT), "a written abort says nothing at the button").toHaveCount(0);
  await ctl({ op: "replyFor", cmd: "abort", reply: { ok: false, error: NOT_TAKEN, why: "LinuxCNC not connected" } });
  await abort.tap();
  await expect(page.locator(HINT)).toHaveText(NOT_TAKEN);
  // joined past the origin bound: read BEFORE the generic refusal
  await ctl({ op: "replyFor", cmd: "abort", reply: { ok: false, joined: 7, error: QUEUED } });
  await abort.tap();
  await expect(page.locator(HINT)).toHaveText(QUEUED);
  await expect(page.locator(".statusBanner")).not.toContainText("Command:");
});

test("no reply in 3 s: said at the button — and an older press's late outcome never replaces the newest", async ({ page }) => {
  await openTouch(page);
  const abort = page.locator(ABORT);
  await ctl({ op: "replyFor", cmd: "abort", reply: "silent" });
  await abort.tap();
  const t0 = Date.now();
  await expect(page.locator(HINT)).toHaveText(NO_REPLY, { timeout: 5000 });
  expect(Date.now() - t0).toBeGreaterThanOrEqual(2500);
  // press 1 stays silent; press 2 is refused at once — press 1's "no reply"
  // at its 3 s must not replace press 2's answer
  await page.mouse.click(5, 300);   // closes the hint
  await abort.tap();
  const t1 = Date.now();
  await page.waitForTimeout(400);
  await ctl({ op: "replyFor", cmd: "abort", reply: { ok: false, error: NOT_TAKEN } });
  await abort.tap();
  await expect(page.locator(HINT)).toHaveText(NOT_TAKEN);
  while (Date.now() - t1 < 3400) {
    // a read that never waits: the hint hides itself after its own duration
    // (btnHint hintDuration, ~2.9 s for this text) — textContent() would wait
    // for a hint that no longer comes, until the test's timeout (merge gate
    // mg-sl1: a slow page ran this loop past the hide)
    const texts = await page.locator(HINT).allTextContents();
    expect(texts.every((t) => t === NOT_TAKEN), `the hint read ${JSON.stringify(texts)}`).toBe(true);
    await page.waitForTimeout(100);
  }
});

test("disconnected: the press answers Not sent at the button and nothing reaches the gateway", async ({ page }) => {
  await openTouch(page);
  await ctl({ op: "refuseWs", on: true });
  await ctl({ op: "shutdownClose" });
  await expect(page.locator(".statusBanner")).toContainText(/DISCONNECTED|shutting down/i);
  await ctl({ op: "clearCmds" });
  const w = await whole(page);
  expect(w.ok && !w.disabled, w.why).toBe(true);
  await page.locator(ABORT).tap();
  await expect(page.locator(HINT)).toHaveText(NOT_SENT);
  expect(await aborts()).toHaveLength(0);
  await ctl({ op: "refuseWs", on: false });
});

});

test("no status of this connection: WAITING FOR MACHINE STATUS, no machine words, the Abort pressable", async ({ page }) => {
  await ctl({ op: "reset" });
  await ctl({ op: "withholdStatus", on: true });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(MOCK);
  const banner = page.locator(".statusBanner .bannerContent");
  await expect(banner).toHaveText("WAITING FOR MACHINE STATUS");
  for (const word of ["MACHINE OFF", "E-STOP", "IDLE", "NOT HOMED"]) await expect(banner).not.toContainText(word);
  // the Safety strip's state words read "—"
  const word = (label: string) => page.locator(".safetyStrip .statusRow")
    .filter({ has: page.locator(".label-muted", { hasText: new RegExp(`^${label}$`) }) })
    .locator(".stable-width > span:not(.alt)");
  for (const label of ["E-Stop", "Power", "Axes", "Mode", "Interp"]) await expect(word(label)).toHaveText("—");
  await expect(page.locator('.safetyBtns [data-control="machineOn"]')).toBeDisabled();
  const w = await whole(page);
  expect(w.ok && !w.disabled, w.why).toBe(true);
  await ctl({ op: "clearCmds" });
  await page.locator(ABORT).click();
  await expect.poll(async () => (await aborts()).length).toBe(1);
  await page.waitForTimeout(400);
  await expect(page.locator(HINT), "answered (ok) — nothing at the button").toHaveCount(0);
  // the first status: the real state at once
  await ctl({ op: "withholdStatus", on: false });
  await expect(banner).not.toHaveText("WAITING FOR MACHINE STATUS");
  await expect(word("E-Stop")).not.toHaveText("—");
});

test("a reconnect never shows the old connection's words before its own first status", async ({ page }) => {
  test.setTimeout(120_000);   // the worker's reconnect goes through its /ready probe
  await openLayout(page, P, { name: "1280", width: 1280, height: 800, touch: false });
  const banner = page.locator(".statusBanner .bannerContent");
  // a program runs: Pause is open — a stop the backend alone judges (no arm
  // term), so only the machine classes can close it after the reconnect
  await setLayoutState(page, P, "running");
  const pause = page.locator('.sidePane [data-control="pause"]:visible').first();
  await expect(pause).toBeEnabled();
  await ctl({ op: "withholdStatus", on: true });
  await ctl({ op: "shutdownClose" });
  await expect(banner).toHaveText("WAITING FOR MACHINE STATUS", { timeout: 60_000 });
  await expect(banner).not.toContainText("RUNNING");
  await expect(pause, "the old connection's classes never open a gate").toBeDisabled();
  await expect(page.locator('.safetyBtns [data-control="machineOn"]')).toBeDisabled();
  await expect(page.locator(ABORT)).toBeEnabled();
  await ctl({ op: "withholdStatus", on: false });
  await expect(banner).toContainText("RUNNING");
  await expect(pause).toBeEnabled();
});
