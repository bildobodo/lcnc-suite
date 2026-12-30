// The collision check runs THROUGH (operator 2026-11-26; plans checks v1–v3,
// Codex R514–R516): a check once admitted computes while the 3D view is
// dragged, a dialog is open or the tab is hidden — proven per phase by the
// ONE evaluator (e2e/phaseProof.ts) over the page's witness log: driver
// ticks every 200 ms on the page clock, the shards' words and compute ends
// by their receipt, a shard still computing at the exit PROVEN by a word for
// a tick issued after it (G1 camera, G2 hidden — synthetic: the application's
// wiring; the browser's own scheduling is the VM measurement's — G3 dialog).
// G6/G7(a): a tap at the page↔worker boundary sees NO pause or resume in any
// product path; the seam's own hold shows there (the tap's positive control).
// The start admission (v3 §2): after a show a NEW check starts only once a
// status of this connection and epoch is adopted (S4a, S4c, S4d); a repair of
// the OWNED job passes a closed admission and finishes hidden (S7); a late
// needBodies after a cancel or the simulation off re-posts nothing (S8).
import { test, expect, type Page, type BrowserContext } from "./test";
import { encode } from "@msgpack/msgpack";
import { readFileSync } from "node:fs";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { announcement, fulfillPreview, loadOf, publishFile, routeText } from "./programFixture";
import { evaluatePhase, type PhaseVerdict, type ShardId } from "./phaseProof";
import { ASK, PERMS_ALL, dialog as startDialog } from "./startAskFixture";

const MODEL = new URL("../../examples/sim_config/machine-5axis-xyzac/", import.meta.url);
const machine = JSON.parse(readFileSync(new URL("machine.json", MODEL), "utf8"));

/** A LONG check: the spindle nose sweeps back and forth through the A yoke's
 *  wall at Z −380 (collisions.viewer.spec's L7) — in contact, every sample
 *  queried — `passes` times. Long enough to stay open across a phase. */
function longFeed(passes: number) {
  const feed: number[][] = [[0, 0, -100], [0, 0, -380]], lines = [1, 6];
  for (let k = 0; k < passes; k++) { feed.push([k % 2 ? 0 : 240, 0, -380]); lines.push(7); }
  feed.push([0, 0, -100]); lines.push(8);
  return { feed, lines };
}
const PASSES = 1200;
const TEXT = Array.from({ length: 10 }, (_, i) => `G1 X${i} F100`).join("\n");

// (tolerant: gate 2 met a __viewerDiag without the viewer's own seams for a moment)
const activity = (page: Page) => page.evaluate(() => window.__viewerDiag?.getCollisionActivity?.()
  ?? { starts: -1, busy: false, resumable: false, result: false, progress: 0 });
const gate = (page: Page) => page.evaluate(() => window.__viewerDiag!.getStartGate!());
const work = (page: Page) => page.evaluate(() => window.__viewerDiag!.getSimulationWork!());

async function prepare(page: Page, context: BrowserContext, o: { file: string; version: number; passes?: number;
                                                                  before?: () => Promise<unknown> }) {
  const { feed, lines } = longFeed(o.passes ?? PASSES);
  const preview = Buffer.from(encode({ file: o.file, preview_schema: 11, feed, feed_lines: lines,
    feed_seq: lines.map((_, i) => i + 1), feed_outside: new Uint8Array(feed.length), rapid: [],
    violations: [], violations_total: 0 }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: preview }));
  await routeText(context, TEXT);
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!, () =>
    ctl({ op: "raw", frame: { type: "settings_init", settings: { simulation: { enabled: true } } } }));
  await ctl({ op: "setViewerInit", data: { units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"],
    parts: machine.parts, groups: machine.groups, kinematics: machine.kinematics,
    workGroup: machine.workGroup, toolGroup: machine.toolGroup } });
  await ctl({ op: "status_delta", data: { active_file: o.file, joint_pos: [-100, 0, 0, 0, 0], actual_position: [-100, 0, 0, 0, 0],
    g5x_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], g92_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0], tool_offset: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    rotation_xy: 0, rotary_abc: [0, 0, 0], is_enabled: false, enabled: false, interp_state: 1, task_mode: 1 } });
  // every main check carries the witness from its post (plan checks v3 §3.4);
  // ONE worker: these long checks run beside the other browser workers' tests
  // (the 6-core runner: four shards each starved their pages — a 1.2 s gap in
  // G1 and a preview that never loaded next door, e2e-1 2026-11-28); the pool's
  // own paths are the unit's (collisionWorker.test.ts) and the VM measurement's
  await expect.poll(() => page.evaluate(() => {
    window.__viewerDiag?.setCollisionWitness?.(true);
    window.__viewerDiag?.setCollisionShards?.(1);
    return !!window.__viewerDiag?.setCollisionWitness;
  })).toBe(true);
  if (o.before) await o.before();
  await publishFile(o.file, o.version);
}

/** The check computes: its shards have said their model word and a first progress. */
async function computing(page: Page) {
  await expect.poll(async () => { const a = await activity(page); return a.busy && a.progress > 0; },
                    { timeout: 90_000, message: "the long check computes" }).toBe(true);
}

/** A point where the viewer's CANVAS itself takes the press — never an
 *  overlay above it (the HUD, the findings card, the scrub bar): a drag that
 *  starts on an overlay moves no camera, and a phase "through a drag" would
 *  prove nothing (G1 passed under M1 at 3d5891b8 — why is not proven; this
 *  rules the press out, the camera assertion proves the drag). */
async function canvasPoint(page: Page): Promise<{ x: number; y: number }> {
  const p = await page.evaluate(() => {
    const c = document.querySelector(".viewerHost canvas") as HTMLCanvasElement | null;
    if (!c) return null;
    const r = c.getBoundingClientRect();
    for (const fy of [0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65])
      for (const fx of [0.35, 0.45, 0.25, 0.55, 0.65]) {
        const x = r.left + r.width * fx, y = r.top + r.height * fy;
        if (document.elementFromPoint(x, y) === c) return { x, y };
      }
    return null;
  });
  expect(p, "a point on the viewer canvas no overlay covers").not.toBeNull();
  return p!;
}

/** The page's visibility, synthetic (`document.hidden` AND `visibilityState`
 *  — the page reads both; plan checks v1 G2's fix of the old seam). */
async function setHidden(page: Page, hidden: boolean) {
  await page.evaluate(h => {
    if (h) {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
      Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    } else {
      Reflect.deleteProperty(document, "hidden");
      Reflect.deleteProperty(document, "visibilityState");
    }
    document.dispatchEvent(new Event("visibilitychange"));
  }, hidden);
}

const tick = (page: Page) => page.evaluate(() => window.__viewerDiag!.collisionTick!());
const pageNow = (page: Page) => page.evaluate(() => performance.now());

/** One phase on the driver's ticks (every 200 ms, before, during and after
 *  it), judged by the evaluator. `during` runs between ticks (the drag). */
async function phase(page: Page, name: string, enter: () => Promise<void>, exit: () => Promise<void>,
                     during?: () => Promise<void>, ms = 3_000): Promise<PhaseVerdict> {
  for (let k = 0; k < 3; k++) { await tick(page); await page.waitForTimeout(200); }   // the shards are known
  await enter();
  const entry = await pageNow(page);
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    await tick(page);
    if (during) await during();
    await page.waitForTimeout(200);
  }
  const exitAt = await pageNow(page);
  await exit();
  // the follow-up (R516 B), apart from the phase: ticks after the exit until a
  // word for one of them came — a slice that STARTED after the exit
  const after = Date.now();
  while (Date.now() - after < 4_000) {
    await tick(page);
    await page.waitForTimeout(200);
    const done = await page.evaluate(x => {
      const l = window.__viewerDiag!.getWitnessLog!();
      const issued = new Map(l.ticks.map(t => [t.tick, t.at]));
      return l.words.some(w => (issued.get(w.tick) ?? -1) > x);
    }, exitAt);
    if (done) break;
  }
  const log = await page.evaluate(() => window.__viewerDiag!.getWitnessLog!());
  const request = log.words.at(-1)?.request ?? log.models.at(-1)?.request ?? -1;
  const gen = log.words.find(w => w.request === request)?.gen ?? 0;
  const shards: ShardId[] = log.models.filter(m => m.request === request)
    .map(m => ({ request, shard: m.shard, gen, instance: m.instance }));
  const v = evaluatePhase({ phase: { name, entry, exit: exitAt }, ticks: log.ticks,
    words: log.words.filter(w => w.request === request), ends: log.ends.filter(e => e.request === request), shards });
  test.info().annotations.push({ type: `phase ${name}`, description: JSON.stringify({ ok: v.ok, why: v.why, issueGapMs: v.issueGapMs,
    shards: v.shards.map(s => ({ key: s.key, ok: s.ok, n: s.confirmed.length, leftAt: s.leftAt, atExit: s.computingAtExit })) }) });
  return v;
}

test.afterEach(async ({ page }) => {
  await page.evaluate(() => window.__viewerDiag?.setSweepHold?.(false)).catch(() => { /* the page is gone */ });
  await ctl({ op: "reset" });
});

// ── G1 / G2 / G3: the check computes through each phase ─────────────────────

test("G1: the check computes through a camera drag (phase proof)", async ({ page, context }) => {
  test.setTimeout(180_000);
  await prepare(page, context, { file: "/g1.ngc", version: 9101 });
  // a small canvas: the drag re-renders the machine at every move, and on the
  // loaded runner's software GL a full-size frame held the page's main
  // thread up to 0.9 s — the driver's own ticks late (gate 1, 2026-11-28:
  // issueGapMs 896) — what the phase proves is the WORKER computing through
  await page.setViewportSize({ width: 800, height: 600 });
  await computing(page);
  const start = await canvasPoint(page);
  let x = start.x;
  const y = start.y;
  const cam = () => page.evaluate(() => window.__viewerDiag!.getCamera!()!.position);
  const cam0 = await cam();
  const v = await phase(page, "camera",
    async () => { await page.mouse.move(x, y); await page.mouse.down(); },
    async () => { await page.mouse.up(); },
    async () => { x += 4; await page.mouse.move(x, y); });
  // the drag was one: it reached the canvas and moved the camera
  expect(await cam(), "the drag moved the camera").not.toEqual(cam0);
  expect(v.why, `the check computed through the drag (largest gap between issued ticks: ${v.issueGapMs} ms)`).toEqual([]);
  expect(await page.evaluate(() => window.__viewerDiag!.getCollisionHoldLog!()), "no hold at all").toEqual([]);
});

test("G2: the check computes through a hidden tab (synthetic; phase proof)", async ({ page, context }) => {
  test.setTimeout(180_000);
  await prepare(page, context, { file: "/g2.ngc", version: 9201 });
  await computing(page);
  const v = await phase(page, "hidden", () => setHidden(page, true), () => setHidden(page, false));
  expect(v.why, `the check computed through the hidden phase (largest issue gap ${v.issueGapMs} ms)`).toEqual([]);
  expect(await page.evaluate(() => window.__viewerDiag!.getCollisionHoldLog!())).toEqual([]);
});

test("G3: the check computes through an open dialog (phase proof)", async ({ page, context }) => {
  test.setTimeout(180_000);
  await prepare(page, context, { file: "/g3.ngc", version: 9301 });
  await computing(page);
  const v = await phase(page, "dialog",
    async () => { await page.getByTitle("Settings", { exact: true }).click(); await expect(page.getByRole("dialog", { name: "Settings" })).toBeVisible(); },
    async () => { await page.getByRole("button", { name: "Close settings" }).click(); });
  expect(v.why, `the check computed with the dialog open (largest issue gap ${v.issueGapMs} ms)`).toEqual([]);
});

// plan checks v1 §5.5: once start-ask and this package share a head, the
// start question's dialog is G3's case too — the dialog a start opens WHILE
// the check computes ("check not finished — confirm the start") must not
// pause, cancel or re-post it (its lines update live, start-ask plan v2 §4.6)
test("G3: the check computes through the start question's dialog (phase proof)", async ({ page, context }) => {
  test.setTimeout(180_000);
  await prepare(page, context, { file: "/g3s.ngc", version: 9302 });
  await ctl({ op: "status_delta", data: { homed: [1, 1, 1, 1, 1], permissions: PERMS_ALL } });
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await computing(page);
  const before = await activity(page);
  const v = await phase(page, "start dialog",
    async () => {
      // Space is Cycle Start on an unfocused document (instant, no hold)
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      await page.keyboard.press("Space");
      await expect(startDialog(page), "the start question is open").toBeVisible();
    },
    async () => {
      await startDialog(page).getByRole("button", { name: "Cancel", exact: true }).click();
      await expect(startDialog(page)).toHaveCount(0);
    });
  expect(v.why, `the check computed with the start question open (largest issue gap ${v.issueGapMs} ms)`).toEqual([]);
  expect(await page.evaluate(() => window.__viewerDiag!.getCollisionHoldLog!())).toEqual([]);
  expect((await activity(page)).starts, "the dialog started no new check").toBe(before.starts);
});

// ── G6 / G7(a): no product path posts a pause — whoever would post it ───────

test("G6: the worker boundary sees no pause or resume through a drag, a dialog, a hidden tab, a re-parse and a rotary park; the seam's hold does", async ({ page, context }) => {
  test.setTimeout(180_000);
  await page.addInitScript(() => {
    const log: unknown[] = [];
    (window as any).__holdTap = log;
    const real = Worker.prototype.postMessage;
    Worker.prototype.postMessage = function (this: Worker, m: any, t?: any) {
      try {
        if (m && typeof m === "object" && ("pause" in m || "resume" in m)) log.push(JSON.parse(JSON.stringify(m)));
      } catch { /* an uncloneable message is the worker's to refuse */ }
      return t === undefined ? real.call(this, m) : real.call(this, m, t);
    } as typeof Worker.prototype.postMessage;
  });
  const tap = () => page.evaluate(() => (window as any).__holdTap as unknown[]);
  await prepare(page, context, { file: "/g6.ngc", version: 9601 });
  await computing(page);
  // a camera drag
  const box = (await page.locator(".viewerHost canvas").first().boundingBox())!;
  await page.mouse.move(box.x + box.width * 0.35, box.y + box.height * 0.6);
  await page.mouse.down();
  for (let k = 0; k < 5; k++) await page.mouse.move(box.x + box.width * 0.35 + 10 * k, box.y + box.height * 0.6, { steps: 2 });
  await page.mouse.up();
  // a dialog
  await page.getByTitle("Settings", { exact: true }).click();
  await page.getByRole("button", { name: "Close settings" }).click();
  // a hidden tab
  await setHidden(page, true);
  await setHidden(page, false);
  expect(await tap(), "a drag, a dialog, a hidden tab: no pause").toEqual([]);
  // the gateway re-parses the displayed program — a check COMPUTING at the
  // parse signal (where the re-parse pause sat: a pause of a check not busy
  // posts nothing, and the guard would be green for the wrong reason)
  await computing(page);
  // (the parse names the displayed program by its BASE name — the hold's own
  // admission; a full path was "another program's parse": nothing held)
  await ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: { reason: "file_changed", file: "g6.ngc",
    expected_ms: 9000, started_ms: 1, job: 1, queued: false, superseded: 0, phase: "running" } } });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag!.getPathBasis!().hold)).toBe("parsing");
  expect((await activity(page)).busy, "a check computing in the re-parse").toBe(true);
  expect(await tap(), "the re-parse paused nothing").toEqual([]);
  await ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: null } });
  // a publication: its payload decodes while the earlier check still
  // computes (where the decode pause sat)
  expect((await activity(page)).busy, "a check computing through the decode").toBe(true);
  const s6 = (await activity(page)).starts;
  await publishFile("/g6.ngc", 9602);
  // the publication's OWN check (the earlier one is cancelled by it): parked below
  await expect.poll(async () => (await activity(page)).starts, { timeout: 30_000 }).toBeGreaterThan(s6);
  expect(await tap(), "the decode paused nothing").toEqual([]);
  await computing(page);
  // a rotary jog parks the check, a settled pose continues it (the park: a stop, never a pause)
  await ctl({ op: "status_delta", data: { rotary_abc: [5, 0, 0] } });
  await expect.poll(async () => (await activity(page)).resumable, { timeout: 15_000 }).toBe(true);
  await expect.poll(async () => (await activity(page)).busy, { timeout: 15_000, message: "continued after the settle" }).toBe(true);
  expect(await tap(), "no product path posted a pause or a resume").toEqual([]);
  // the positive control: the seam's hold crosses the same boundary
  await page.evaluate(() => window.__viewerDiag!.setSweepHold!(true));
  await page.evaluate(() => window.__viewerDiag!.setSweepHold!(false));
  const seen = await tap() as Array<Record<string, unknown>>;
  expect(seen.map(m => ("pause" in m ? "pause" : "resume") + ":" + m.why)).toEqual(["pause:diag", "resume:diag"]);
});

// ── The start admission after a show (S4a, S4c, S4d) ────────────────────────

/** A re-check timer armed while visible (an offset change), then the tab
 *  hidden before it fires: its body runs while hidden and is refused. */
async function recheckRefusedWhileHidden(page: Page, z: number) {
  const fired = await page.evaluate(() => window.__viewerDiag!.getDebounceFired!().check);
  await ctl({ op: "status_delta", data: { g5x_offset: [0, 0, z, 0, 0, 0, 0, 0, 0] } });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag!.checkTimerPending!())).toBe(true);
  await setHidden(page, true);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag!.getDebounceFired!().check), { timeout: 10_000 }).toBe(fired + 1);
}

test("S4c: a re-check refused while hidden starts ONCE at the first fresh status after the show — never on the show itself", async ({ page, context }) => {
  test.setTimeout(150_000);
  await prepare(page, context, { file: "/s4c.ngc", version: 9401, passes: 4 });
  await expect.poll(async () => (await activity(page)).result, { timeout: 60_000 }).toBe(true);
  expect((await gate(page)).admitted).toBe(true);
  const s0 = (await activity(page)).starts;
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "cadence", on: false });   // the first fresh status is this test's
  await recheckRefusedWhileHidden(page, -5);
  let g = await gate(page);
  expect([g.admitted, g.owed, (g.refused.auto ?? 0) > 0], "closed, owed, refused").toEqual([false, true, true]);
  expect((await activity(page)).starts).toBe(s0);
  // shown — quiet: no status yet; document.hidden is false but nothing starts
  await setHidden(page, false);
  await page.waitForTimeout(1_000);
  g = await gate(page);
  expect([g.admitted, (await activity(page)).starts], "no start on the show alone").toEqual([false, s0]);
  // the first fresh status: the admission opens, the refused re-check replays once
  await ctl({ op: "status_delta", data: {} });
  await expect.poll(async () => (await gate(page)).admitted).toBe(true);
  await expect.poll(async () => (await activity(page)).starts, { timeout: 10_000 }).toBe(s0 + 1);
  await page.waitForTimeout(1_500);
  expect((await activity(page)).starts, "exactly once").toBe(s0 + 1);
});

test("S4a: hidden idle, the machine starts a run, the tab shows: a due re-check, a payload and a settings adoption start nothing until the fresh status — which shows the run", async ({ page, context }) => {
  test.setTimeout(180_000);
  await prepare(page, context, { file: "/s4a.ngc", version: 9411, passes: 4 });
  await expect.poll(async () => (await activity(page)).result, { timeout: 60_000 }).toBe(true);
  const s0 = (await activity(page)).starts;
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "cadence", on: false });   // the first fresh status is this test's
  await recheckRefusedWhileHidden(page, -6);
  // the machine starts while the tab is hidden: the mock sends it no status
  await ctl({ op: "status_delta", data: { interp_state: 2, task_mode: 2, is_enabled: true, enabled: true, motion_line: 7 } });
  await setHidden(page, false);
  // before the fresh status: a payload announced and adopted (no status with
  // it), the simulation re-adopted — nothing starts
  const refusedAuto = async () => (await gate(page)).refused.auto ?? 0;
  const r0 = await refusedAuto();
  await ctl({ op: "raw", frame: announcement(loadOf("/s4a.ngc", TEXT), 9412) });
  await expect.poll(refusedAuto, { timeout: 15_000, message: "the adoption's re-check was refused" }).toBeGreaterThan(r0);
  const r1 = await refusedAuto();
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { simulation: { enabled: false } } } });
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { simulation: { enabled: true } } } });
  await expect.poll(refusedAuto, { timeout: 15_000, message: "the settings adoption's check was refused" }).toBeGreaterThan(r1);
  expect((await gate(page)).admitted, "still closed").toBe(false);
  expect((await activity(page)).starts, "nothing started on the old idle state").toBe(s0);
  // the fresh status shows the run: the run's own rules decide — no idle check
  await ctl({ op: "status_delta", data: {} });
  await expect.poll(async () => (await gate(page)).admitted).toBe(true);
  await page.waitForTimeout(1_500);
  expect((await activity(page)).starts, "no idle check in a run").toBe(s0);
  // the run ends: the idle check follows
  await ctl({ op: "quiet", on: false });
  await ctl({ op: "cadence" });
  await ctl({ op: "status_delta", data: { interp_state: 1, task_mode: 1 } });
  await expect.poll(async () => (await activity(page)).starts, { timeout: 15_000 }).toBe(s0 + 1);
});

test("S4d: hidden again before the fresh status drops the release; a frame of an older epoch opens nothing", async ({ page, context }) => {
  test.setTimeout(150_000);
  await prepare(page, context, { file: "/s4d.ngc", version: 9421, passes: 4 });
  await expect.poll(async () => (await activity(page)).result, { timeout: 60_000 }).toBe(true);
  const s0 = (await activity(page)).starts;
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "cadence", on: false });   // the first fresh status is this test's
  await recheckRefusedWhileHidden(page, -7);
  await setHidden(page, false);
  await setHidden(page, true);              // hidden again before any status
  await ctl({ op: "status_delta", data: {} });   // (the mock sends a hidden tab none)
  await setHidden(page, false);
  // a recording from before this show (the connection's epoch − 1)
  await ctl({ op: "status_delta", data: {}, visEpoch: "stale" });
  await page.waitForTimeout(1_000);
  expect([(await gate(page)).admitted, (await activity(page)).starts], "the older epoch's frame opens nothing").toEqual([false, s0]);
  await ctl({ op: "status_delta", data: {} });
  await expect.poll(async () => (await activity(page)).starts, { timeout: 10_000 }).toBe(s0 + 1);
});

// ── S7 / S8: the owned job's repair, and nothing for a job let go ───────────

/** The collision worker's messages to the page can be handed a word as if
 *  the worker had sent it (a reply already on its way). */
async function installDeliverTap(page: Page) {
  await page.addInitScript(() => {
    const tap: any = { mains: [] as number[], deliver: null };
    (window as any).__dtap = tap;
    const Real = window.Worker;
    const Tapped = function (url: string | URL, opts?: WorkerOptions) {
      const w = new Real(url, opts);
      if (!/collisionWorker/.test(String(url)) || opts?.name === "collision-shard") return w;
      const post = w.postMessage.bind(w) as (m: unknown, t?: Transferable[]) => void;
      w.postMessage = ((m: any, t?: Transferable[]) => {
        if (m && typeof m === "object" && "track" in m && !m.side) tap.mains.push(m.id);
        post(m, t ?? []);
      }) as any;
      let handler: any = null;
      Object.defineProperty(w, "onmessage", { configurable: true, get: () => handler, set: f => { handler = f; } });
      tap.deliver = (d: any) => handler?.(new MessageEvent("message", { data: d }));
      w.addEventListener("message", e => handler?.(e));
      return w;
    } as any;
    Tapped.prototype = Real.prototype;
    window.Worker = Tapped;
  });
}

test("S7: the model lost while hidden — the OWNED check re-posts through the closed admission and finishes hidden", async ({ page, context }) => {
  test.setTimeout(180_000);
  await installDeliverTap(page);
  await prepare(page, context, { file: "/s7.ngc", version: 9701, passes: 200 });
  await computing(page);
  await setHidden(page, true);
  const g = await gate(page);
  expect(g.admitted, "hidden: closed").toBe(false);
  const s0 = (await activity(page)).starts;
  const main = await page.evaluate(() => (window as any).__dtap.mains.at(-1) as number);
  // the worker's answer: it holds no model (as after a lost worker)
  await page.evaluate(id => (window as any).__dtap.deliver({ id, needBodies: true }), main);
  await expect.poll(async () => (await activity(page)).starts, { message: "the repair re-posted" }).toBe(s0 + 1);
  expect((await gate(page)).job, "the same logical job").toBe(g.job);
  await expect.poll(async () => { const a = await activity(page); return a.result && !a.busy; },
                    { timeout: 120_000, message: "the repaired check finished while hidden" }).toBe(true);
  expect((await gate(page)).admitted, "still hidden").toBe(false);
});

test("S8: a late needBodies after a cancel or with the simulation off re-posts nothing", async ({ page, context }) => {
  test.setTimeout(150_000);
  await installDeliverTap(page);
  await prepare(page, context, { file: "/s8.ngc", version: 9801, passes: 200 });
  await computing(page);
  const main = await page.evaluate(() => (window as any).__dtap.mains.at(-1) as number);
  // an offset change cancels it (a new check takes over): the old reply is no one's
  await ctl({ op: "status_delta", data: { g5x_offset: [0, 0, -3, 0, 0, 0, 0, 0, 0] } });
  await expect.poll(async () => (await page.evaluate(() => (window as any).__dtap.mains.at(-1) as number)), { timeout: 10_000 }).not.toBe(main);
  const s1 = (await activity(page)).starts;
  await page.evaluate(id => (window as any).__dtap.deliver({ id, needBodies: true }), main);
  await page.waitForTimeout(800);
  expect((await activity(page)).starts, "a cancelled job's reply re-posts nothing").toBe(s1);
  // the simulation off: the worker ends; a late reply of its job is no one's
  const cur = await page.evaluate(() => (window as any).__dtap.mains.at(-1) as number);
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { simulation: { enabled: false } } } });
  await expect.poll(async () => (await work(page)).worker).toBe(false);
  await page.evaluate(id => (window as any).__dtap.deliver({ id, needBodies: true }), cur);
  await page.waitForTimeout(800);
  expect(await work(page)).toEqual({ worker: false, busy: false, result: false, run: false, scheduled: false });
});

// ── S9: the measurement's lifted backstop (decisions deviation 15) ─────────

test("S9: the measurement's maxSamples seam is off by default, rides only the main requests built while it is set, and a reload clears it", async ({ page, context }) => {
  test.setTimeout(180_000);
  await page.addInitScript(() => {
    const log: Array<{ side: boolean; maxSamples: number | null }> = [];
    (window as any).__reqTap = log;
    const real = Worker.prototype.postMessage;
    Worker.prototype.postMessage = function (this: Worker, m: any, t?: any) {
      if (m && typeof m === "object" && "track" in m) log.push({ side: !!m.side, maxSamples: m.options?.maxSamples ?? null });
      return t === undefined ? real.call(this, m) : real.call(this, m, t);
    } as typeof Worker.prototype.postMessage;
  });
  const reqs = () => page.evaluate(() => (window as any).__reqTap as Array<{ side: boolean; maxSamples: number | null }>);
  // "absent" only while the viewer has no seam yet — the seam's own null stays null
  const seam = () => page.evaluate(() => {
    const d = window.__viewerDiag;
    return d?.getCollisionMaxSamples ? d.getCollisionMaxSamples() : "absent";
  });
  await prepare(page, context, { file: "/s9.ngc", version: 9901 });
  await computing(page);
  // off by default: unset, and the first check went out with the sweep's own limit
  expect(await seam(), "unset at load").toBe(null);
  expect((await reqs()).filter(r => r.maxSamples !== null), "no request carried a limit").toEqual([]);
  // a bad value is refused, nothing set
  await expect(page.evaluate(() => window.__viewerDiag!.setCollisionMaxSamples!(0))).rejects.toThrow(/positive integer/);
  expect(await seam()).toBe(null);
  // set: the next MAIN request carries it (a side request never)
  await page.evaluate(() => window.__viewerDiag!.setCollisionMaxSamples!(32_000_000));
  expect(await seam()).toBe(32_000_000);
  const n0 = (await reqs()).length;
  await publishFile("/s9.ngc", 9902);
  await expect.poll(async () => (await reqs()).slice(n0).filter(r => !r.side).map(r => r.maxSamples).at(-1) ?? "none",
                    { timeout: 60_000, message: "the next main request" }).toBe(32_000_000);
  expect((await reqs()).slice(n0).filter(r => r.side && r.maxSamples !== null), "no side request carries it").toEqual([]);
  // cleared by null...
  await page.evaluate(() => window.__viewerDiag!.setCollisionMaxSamples!(null));
  expect(await seam()).toBe(null);
  // ...and by a reload: it lives in memory only
  await page.evaluate(() => window.__viewerDiag!.setCollisionMaxSamples!(32_000_000));
  await page.reload();
  await expect.poll(seam, { timeout: 60_000, message: "the viewer after the reload, the seam unset" }).toBe(null);
});
