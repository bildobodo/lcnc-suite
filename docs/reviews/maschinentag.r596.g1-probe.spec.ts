// TEMPORARY G1 PROBE (never committed): where does the 1-1.5 s gap come from?
// The driver's issue (Node, before/after each tick call), the page's receipt
// (the witness log's `at`), the page's long tasks and long animation frames.
import { test, expect, type Page, type BrowserContext } from "./test";
import { encode } from "@msgpack/msgpack";
import { readFileSync, appendFileSync } from "node:fs";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { announcement, fulfillPreview, loadOf, publishFile, routeText } from "./programFixture";
import { evaluatePhase, type PhaseVerdict, type ShardId } from "./phaseProof";
import { ASK, PERMS_ALL, dialog as startDialog } from "./startAskFixture";
void announcement; void loadOf; void ASK; void PERMS_ALL; void startDialog;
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
  await page.evaluate(() => window.__viewerDiag?.setSweepHold?.(false)).catch(() => {});
  await ctl({ op: "reset" });
});

test("G1 probe", async ({ page, context }, info) => {
  test.setTimeout(180_000);
  await prepare(page, context, { file: "/g1.ngc", version: 9101 });
  await page.setViewportSize({ width: 800, height: 600 });
  await computing(page);
  const start = await canvasPoint(page);
  let x = start.x; const y = start.y;
  await page.evaluate(() => {
    const w = window as unknown as { __lt: Array<[string, number, number, number]> };
    w.__lt = [];
    for (const type of ["longtask", "long-animation-frame"]) {
      try {
        new PerformanceObserver(l => { for (const e of l.getEntries()) {
          const blocking = (e as unknown as { blockingDuration?: number }).blockingDuration ?? 0;
          w.__lt.push([type, e.startTime, e.duration, blocking]); } }).observe({ type, buffered: false });
      } catch { /* unsupported */ }
    }
  });
  const node: Array<{ k: number; before: number; after: number; pageAt: number }> = [];
  let k = 0;
  const tickT = async () => { const before = Date.now(); const pageAt = await page.evaluate(() => { window.__viewerDiag!.collisionTick!(); return performance.now(); }); node.push({ k: k++, before, after: Date.now(), pageAt }); };
  for (let i = 0; i < 3; i++) { await tickT(); await page.waitForTimeout(200); }
  await page.mouse.move(x, y); await page.mouse.down();
  const entry = await page.evaluate(() => performance.now());
  const t0 = Date.now();
  while (Date.now() - t0 < 3000) { await tickT(); x += 4; await page.mouse.move(x, y); await page.waitForTimeout(200); }
  const exitAt = await page.evaluate(() => performance.now());
  await page.mouse.up();
  const after = Date.now();
  while (Date.now() - after < 4000) {
    await tickT(); await page.waitForTimeout(200);
    const done = await page.evaluate(x0 => { const l = window.__viewerDiag!.getWitnessLog!(); const issued = new Map(l.ticks.map(t => [t.tick, t.at])); return l.words.some(w => (issued.get(w.tick) ?? -1) > x0); }, exitAt);
    if (done) break;
  }
  const log = await page.evaluate(() => window.__viewerDiag!.getWitnessLog!());
  const request = log.words.at(-1)?.request ?? log.models.at(-1)?.request ?? -1;
  const gen = log.words.find(w => w.request === request)?.gen ?? 0;
  const shards: ShardId[] = log.models.filter(m => m.request === request).map(m => ({ request, shard: m.shard, gen, instance: m.instance }));
  const v = evaluatePhase({ phase: { name: "camera", entry, exit: exitAt }, ticks: log.ticks,
    words: log.words.filter(w => w.request === request), ends: log.ends.filter(e => e.request === request), shards });
  const lt = await page.evaluate(() => (window as unknown as { __lt: Array<[string, number, number, number]> }).__lt);
  const inPhase = lt.filter(([, s, d]) => s + d >= entry && s <= exitAt);
  const nodeIn = node.filter(n => n.pageAt >= entry && n.pageAt <= exitAt);
  let nodeGap = 0, rtMax = 0, pageGap = 0;
  for (let i = 1; i < nodeIn.length; i++) { nodeGap = Math.max(nodeGap, nodeIn[i]!.before - nodeIn[i - 1]!.after); pageGap = Math.max(pageGap, nodeIn[i]!.pageAt - nodeIn[i - 1]!.pageAt); }
  for (const n of nodeIn) rtMax = Math.max(rtMax, n.after - n.before);
  const row = { worker: info.parallelIndex, repeat: info.repeatEachIndex, ok: v.ok, why: v.why, issueGapMs: v.issueGapMs && Math.round(v.issueGapMs),
    pageGapMax: Math.round(pageGap), nodeIdleBetweenCallsMax: nodeGap, evalRoundTripMax: rtMax,
    longtasks: inPhase.filter(e => e[0] === "longtask").map(e => Math.round(e[2])),
    loafMax: Math.round(Math.max(0, ...inPhase.filter(e => e[0] === "long-animation-frame").map(e => e[2]))),
    loafBlockMax: Math.round(Math.max(0, ...inPhase.filter(e => e[0] === "long-animation-frame").map(e => e[3]))) };
  appendFileSync(process.env.G1_PROBE_OUT ?? "/tmp/g1-probe.ndjson", JSON.stringify(row) + "\n");
  console.log("G1PROBE " + JSON.stringify(row));
  expect(true).toBe(true);
});
