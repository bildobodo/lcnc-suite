import { test, expect, type Page, type BrowserContext } from "./test";
import { encode } from "@msgpack/msgpack";
import { readFileSync } from "node:fs";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { announcement, fulfillPreview, loadOf, loadStatus, newLoad, publishFile, routeText } from "./programFixture";

// VP188-02 E2 (plan basiswechsel-last Fassung 4, Codex R193/R194): while the
// gateway re-parses the loaded program, an offset change does not re-bake
// the drawn path, and the path stays MUTED until the matching path is
// actually drawn — read at the visible result: the drawn colour (muted or
// not), the drawn path's world box (its anchor), the path's build count —
// beside the diagnostic keys. On the real XYZAC model, in the part frame.
// E1 (plan Fassung 5 3e, Codex R197): the collision check waits at the same
// hold — read at its starts, whether one runs, and the offsets it read.
const MODEL = new URL("../../examples/sim_config/machine-5axis-xyzac/", import.meta.url);
const machine = JSON.parse(readFileSync(new URL("machine.json", MODEL), "utf8"));
const FILE = "/nc/hold.ngc";
const FEED = [[-50, 0, -100], [50, 0, -100], [50, 20, -100]];
const z9 = (z = 0) => [0, 0, z, 0, 0, 0, 0, 0, 0];
// the envelope's run_basis as the gateway sends it once the start was
// written (scripts/test_fixtures/run_check_wire.json; collisions.viewer.spec)
const RUN = { run_basis: { run_id: 7, state: "sent", file: FILE, source: "s", version: 100, program_id: loadOf(FILE).id, ctx_digest: "d",
  tool_basis_rev: 1, verified: true, why: null, start_line: 0,
  start: { g5x_index: 1, g5x_offset: z9(), g92_offset: z9(), rotation_xy: 0, wcs_table: null, tool_number: 0,
           tool_diameter: null, tool_length: null, tool_table_z: null, tool_offset: z9() } } };
const INIT = { units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"],
  parts: machine.parts, groups: machine.groups, kinematics: machine.kinematics,
  workGroup: machine.workGroup, toolGroup: machine.toolGroup };

function payload(o: { abc?: boolean; frames?: number[][] } = {}) {
  return Buffer.from(encode({ file: FILE, preview_schema: 11, feed: FEED, feed_lines: [1, 2, 3], feed_seq: [1, 2, 3],
    feed_outside: new Uint8Array(3), rapid: [], violations: [], violations_total: 0,
    ...(o.abc === false ? {} : { feed_abc: FEED.map(() => [0, 0, 0]) }),
    ...(o.frames ? { wcs_frames: o.frames } : {}) }));
}

async function prepare(page: Page, context: BrowserContext, o: {
  bad?: number[]; stall?: number[]; abc?: boolean; frames?: number[][];
  /** Versions served without the abc channel: drawn in the PROGRAMMED display. */
  plain?: number[];
  /** The fixture table to send with the live offsets (a machine's G54 row
   *  equals its live G54) — the mock's own (setAxes: G54 = 10.123 …) does not. */
  table?: boolean;
} = {}) {
  const body = payload(o);
  const plainBody = payload({ ...o, abc: false });
  await context.route(/\/preview(\?|$)/, r => {
    const v = Number(new URL(r.request().url()).searchParams.get("v"));
    if (o.stall?.includes(v)) return;           // never answered: that version stays out
    if (o.plain?.includes(v)) return fulfillPreview(r, { contentType: "application/octet-stream", body: plainBody });
    if (o.bad?.includes(v)) return fulfillPreview(r, { contentType: "application/octet-stream", body: Buffer.from([0xc1, 0xc1]) });
    return fulfillPreview(r, { contentType: "application/octet-stream", body });
  });
  await routeText(context, "G1 X-50\nG1 X50\nG1 Y20\n");
  await context.route(/\/surface_points(\?|$)/, r => r.fulfill({ status: 503, body: "" }));
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "setViewerInit", data: INIT });
  await ctl({ op: "status_delta", data: { active_file: FILE, joint_pos: [0, 0, 0, 0, 0], actual_position: [0, 0, 0, 0, 0],
    g5x_index: 1, g5x_offset: z9(), g92_offset: z9(), tool_offset: z9(), rotation_xy: 0,
    is_enabled: false, enabled: false, interp_state: 1, task_mode: 1,
    ...(o.table ? { wcs_table: ["G54", "G55", "G56", "G57", "G58", "G59", "G59.1", "G59.2", "G59.3"]
      .map(name => ({ name, x: 0, y: 0, z: 0, a: 0, c: 0, r: 0 })) } : {}) } });
  await publish(100);
  await waitDrawn(page);
}

type Basis = ReturnType<NonNullable<NonNullable<Window["__viewerDiag"]>["getPathBasis"]>>;
const basis = (page: Page) => page.evaluate(() => window.__viewerDiag?.getPathBasis?.() ?? null) as Promise<Basis>;
/** The diag is installed once the model is built — null before. */
const basisOrNull = (page: Page) => page.evaluate(() => window.__viewerDiag?.getPathBasis?.() ?? null);
const builds = (page: Page) => page.evaluate(() => window.__viewerDiag!.getPathMemory!().generation);
/** The path drawn MUTED: its drawn colour is not the feed role's own. */
const muted = (page: Page) => page.evaluate(() => {
  const p = window.__viewerDiag!.getPalette!();
  return p.drawn.feed !== (p.resolved as Record<string, string>).feed;
});
const boxZ = (page: Page) => page.evaluate(() => window.__viewerDiag!.getPathBox!()!.min[2]!);
const sendZ = (z: number) => ctl({ op: "status_delta", data: { g5x_offset: z9(z) } });
/** A G54 Z offset, applied by the page (its wanted key carries it — or, out
 *  of scope, the drawn path's box follows the live origin). */
async function setZ(page: Page, z: number) {
  await sendZ(z);
  await expect.poll(async () => {
    const b = await basis(page);
    return b.want == null || b.want.includes(`[0,0,${z},`);
  }, { timeout: 10_000 }).toBe(true);
}
const parse = (job: number | null) => ctl({ op: "status_delta", data: {}, envelope: { preview_refresh: job == null ? null
  : { reason: "wcsoff:G54:z", file: "hold.ngc", expected_ms: 9000, started_ms: 1, job, queued: false, superseded: 0 } } });
const publish = (version: number) => publishFile(FILE, version);
/** The drawn path is the wanted one: baked, applied, not muted. */
async function waitDrawn(page: Page) {
  await expect.poll(async () => {
    const b = await basisOrNull(page);
    return !!b?.drawn && (b.want === null || b.drawn === b.want) && !b.behind;
  }, { timeout: 20_000 }).toBe(true);
}
/** ...and drawn unmuted: no parse running, nothing behind. */
async function waitClear(page: Page) {
  await waitDrawn(page);
  await expect.poll(() => muted(page)).toBe(false);
}
const waitHold = (page: Page, state: Basis["hold"]) =>
  expect.poll(async () => (await basis(page)).hold, { timeout: 10_000 }).toBe(state);
/** The 300 ms re-bake timer has fired (and found the hold). */
/** The re-bake (300 ms) and re-check (400 ms) debounce timers' firing counts. */
type Fired = { bake: number; check: number };
const fired = (page: Page) => page.evaluate(() => window.__viewerDiag!.getDebounceFired!()) as Promise<Fired>;
/** Run `change`, then wait until each named debounce timer has FIRED since —
 *  its own count taken before the change, a signal, never a fixed wait: the
 *  700 / 900 ms waits ran short under the merge gate's load (2026-11-05). */
async function debounced(page: Page, kinds: keyof Fired | (keyof Fired)[], change: () => Promise<unknown>) {
  const before = await fired(page);
  await change();
  for (const kind of Array.isArray(kinds) ? kinds : [kinds])
    await expect.poll(async () => (await fired(page))[kind], { timeout: 10_000, message: `the ${kind} timer fired` })
      .toBeGreaterThan(before[kind]);
}
/** A change with no hold while the part-frame replies are kept out: the
 *  re-bake was asked for and its reply waits in the queue. */
const replyKept = (page: Page) => expect.poll(() => page.evaluate(() => window.__viewerDiag!.heldPartFrameReplies!()),
  { timeout: 10_000 }).toBeGreaterThan(0);
// E1: the check
const activity = (page: Page) => page.evaluate(() => window.__viewerDiag!.getCollisionActivity!());
const holdLog = (page: Page) => page.evaluate(() => window.__viewerDiag!.getCollisionHoldLog!());
/** The hold log's product entries: everything but the test seam's "diag" —
 *  empty since the check runs through (operator 2026-11-26, plan checks v2 §1). */
const productHolds = async (page: Page) => (await holdLog(page)).filter(l => !l.startsWith("diag "));
/** The offsets the last main check read: its G54 Z. */
const checkZ = (page: Page) => page.evaluate(() => window.__viewerDiag!.getCollisionBasis!()?.g5x[2] ?? null);
/** The test seam's hold (why "diag"): kept through a stop and a park,
 *  released only here (plan checks v2 §1.2). */
const sweepHold = (page: Page, on: boolean) => page.evaluate(o => window.__viewerDiag!.setSweepHold!(o), on);
/** A check with its result on hand, none running, none parked (a parked
 *  check shows its sweep so far as a result too). */
async function waitChecked(page: Page) {
  await expect.poll(async () => { const a = await activity(page); return !a.busy && !a.resumable && a.result; },
                    { timeout: 30_000 }).toBe(true);
}

test.afterEach(async ({ page }) => {
  await sweepHold(page, false).catch(() => { /* the page is gone */ });
  await ctl({ op: "reset" });
});

test("an offset change without a parse re-bakes once, at the new offsets", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  const [g0, z0] = [await builds(page), await boxZ(page)];
  await setZ(page, -10);
  await waitDrawn(page);
  expect(await builds(page)).toBe(g0 + 1);
  expect(await boxZ(page)).toBeCloseTo(z0 - 10, 3);
});

test("A→B→A held across the supersede gap and the loading: muted until the matching path is DRAWN (VP193-01)", async ({ page, context }) => {
  test.setTimeout(90_000);
  await prepare(page, context);
  const z0 = await boxZ(page);
  await setZ(page, -10);                         // B: no parse yet — baked at once
  await waitDrawn(page);
  const zB = await boxZ(page);
  expect(zB).toBeCloseTo(z0 - 10, 3);
  await parse(1);
  await waitHold(page, "parsing");
  const g1 = await builds(page);
  await debounced(page, "bake", () => setZ(page, 0));                           // back to A — held
  let b = await basis(page);
  expect(b.held).toBe(true);
  expect(b.behind, "drawn B, wanted A").toBe(true);
  expect(await muted(page)).toBe(true);
  expect(await builds(page)).toBe(g1);
  expect(await boxZ(page)).toBeCloseTo(zB, 3);
  await parse(null);                       // the supersede gap: no parse in the status
  await waitHold(page, "after_parse");
  expect(await muted(page), "muted without a parse and with the preview's basis back at the live one").toBe(true);
  await parse(2);
  await waitHold(page, "parsing");
  // the publication arrives and is adopted — its part-frame reply kept out
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(true));
  await publish(101);
  await expect.poll(async () => (await basis(page)).want ?? "").toContain("101");
  b = await basis(page);
  expect(b.drawn).not.toContain("101");
  expect(b.behind, "adopted, not drawn").toBe(true);
  expect(await muted(page)).toBe(true);
  expect(await boxZ(page)).toBeCloseTo(zB, 3);
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(false));
  expect(await page.evaluate(() => window.__viewerDiag!.releasePartFrameReplies!())).toBe(1);
  await waitDrawn(page);
  expect(await boxZ(page)).toBeCloseTo(z0, 3);
  expect(await builds(page), "the adoption's bake alone").toBe(g1 + 1);
  await parse(null);
  await waitClear(page);
});

test("the adoption ends the hold: the next offset change re-bakes at once, no window left to wait out", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  const z0 = await boxZ(page);
  await parse(1);
  await waitHold(page, "parsing");
  const g0 = await builds(page);
  await debounced(page, "bake", () => setZ(page, -10));                         // held
  expect(await builds(page)).toBe(g0);
  await parse(null);                             // the parse ends, then its publication arrives
  await waitHold(page, "after_parse");
  await publish(101);
  await expect.poll(async () => (await basis(page)).want ?? "").toContain("101");
  await waitDrawn(page);
  expect(await boxZ(page), "the adoption bakes at the live offsets").toBeCloseTo(z0 - 10, 3);
  expect(await builds(page)).toBe(g0 + 1);
  await setZ(page, -20);                         // no parse: the debounce alone
  await expect.poll(() => builds(page), { message: "re-baked within the debounce, not at a window's end", timeout: 5_000 })
    .toBe(g0 + 2);
  await waitClear(page);
  expect(await boxZ(page)).toBeCloseTo(z0 - 20, 3);
  expect((await basis(page)).hold).toBe("free");
});

test("the supersede window runs out: ONE catch-up bake — only when a change was held", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  const z0 = await boxZ(page);
  // nothing held: the window ends without a bake
  await parse(1);
  await waitHold(page, "parsing");
  await parse(null);
  await waitHold(page, "after_parse");
  const g0 = await builds(page);
  await waitHold(page, "free");
  await page.waitForTimeout(500);
  expect(await builds(page)).toBe(g0);
  // a held change: one catch-up at the live offsets
  await parse(2);
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -10));
  expect((await basis(page)).held).toBe(true);
  await parse(null);
  await waitHold(page, "after_parse");
  await waitHold(page, "free");
  await waitClear(page);
  expect(await builds(page)).toBe(g0 + 1);
  expect(await boxZ(page)).toBeCloseTo(z0 - 10, 3);
  await page.waitForTimeout(1000);
  expect(await builds(page), "once").toBe(g0 + 1);
});

test("only THIS decode's failure ends the loading with its catch-up; a surface-points failure does not", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context, { bad: [102] });
  await parse(1);
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -10));
  const g0 = await builds(page);
  // another channel's failure (the mixed previewLoadError) changes nothing
  await ctl({ op: "raw", frame: { type: "surface_points_ready", version: 7 } });
  await page.waitForTimeout(500);
  expect((await basis(page)).hold).toBe("parsing");
  await parse(null);                       // the parse ends, its publication arrives
  await publish(102);                      // its bytes do not decode
  await waitHold(page, "free");
  await waitClear(page);
  expect(await builds(page)).toBe(g0 + 1);
});

test("the loading has a bound: 20 s without its adoption, one catch-up", async ({ page, context }) => {
  test.setTimeout(90_000);
  await prepare(page, context, { stall: [103] });
  await parse(1);
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -10));
  const g0 = await builds(page);
  await parse(null);
  await publish(103);                      // arrives, never answered
  await waitHold(page, "loading");
  await page.waitForTimeout(15_000);
  expect((await basis(page)).hold).toBe("loading");
  expect(await muted(page)).toBe(true);
  await expect.poll(async () => (await basis(page)).hold, { timeout: 10_000 }).toBe("free");
  await waitClear(page);
  expect(await builds(page)).toBe(g0 + 1);
});

test("admitted at every refresh: a run already going holds nothing; a run beginning in a hold catches up", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  // the run first, then the parse signal: no hold
  await ctl({ op: "status_delta", envelope: RUN, data: { task_mode: 2, interp_state: 2 } });
  await parse(1);
  await expect.poll(async () => (await basis(page)).admission).toBe("a run");
  expect((await basis(page)).hold).toBe("free");
  let g = await builds(page);
  await setZ(page, -10);
  await waitDrawn(page);
  expect(await builds(page)).toBe(g + 1);
  await ctl({ op: "status_delta", envelope: { run_basis: null }, data: { task_mode: 1, interp_state: 1 } });
  // a hold, then the run begins: its catch-up
  await parse(2);
  await expect.poll(async () => (await basis(page)).admission, { timeout: 10_000 }).toBeNull();
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -20));
  g = await builds(page);
  await ctl({ op: "status_delta", envelope: RUN, data: { task_mode: 2, interp_state: 2 } });
  await waitHold(page, "free");
  await waitDrawn(page);
  expect(await builds(page)).toBe(g + 1);
  await parse(null);
});

test("a run or the simulation beginning in the gap or the loading ends the hold at once — no parse in the status says so", async ({ page, context }) => {
  test.setTimeout(90_000);
  await prepare(page, context, { stall: [101] });
  // the supersede gap: the parse has ended, no preview_refresh in the status
  await parse(1);
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -10));
  let g = await builds(page);
  await parse(null);
  await waitHold(page, "after_parse");
  await ctl({ op: "status_delta", envelope: RUN, data: { task_mode: 2, interp_state: 2 } });
  await expect.poll(() => builds(page), { message: "caught up at the run's start, not at the 6 s window's end", timeout: 3_000 })
    .toBe(g + 1);
  expect((await basis(page)).hold).toBe("free");
  await ctl({ op: "status_delta", envelope: { run_basis: null }, data: { task_mode: 1, interp_state: 1 } });
  // the loading: the newer version arrived and is never answered
  await parse(2);
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -20));
  g = await builds(page);
  await parse(null);
  await publish(101);
  await waitHold(page, "loading");
  await page.locator(".scrubBar input.toggle").check();
  await expect(page.locator(".simBanner")).toBeVisible();
  await expect.poll(() => builds(page), { message: "caught up at the simulation's start, not at the 20 s window's end", timeout: 3_000 })
    .toBe(g + 1);
  expect((await basis(page)).hold).toBe("free");
  await page.locator(".scrubBar input.toggle").uncheck();
});

test("a lost connection in a hold catches up", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  await parse(1);
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -10));
  const g = await builds(page);
  await ctl({ op: "refuseWs", on: true });
  await ctl({ op: "shutdownClose" });
  await waitHold(page, "free");
  await expect.poll(() => builds(page)).toBe(g + 1);
  await ctl({ op: "refuseWs", on: false });
});

test("a reply asked for before the hold is drawn with its own anchor; a later held change keeps the path muted", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  const z0 = await boxZ(page);
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(true));
  await setZ(page, -10);
  await replyKept(page);                  // the bake for −10 is asked for, its reply kept out
  await parse(1);
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -20));                         // held
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(false));
  expect(await page.evaluate(() => window.__viewerDiag!.releasePartFrameReplies!())).toBe(1);
  await expect.poll(() => boxZ(page)).toBeCloseTo(z0 - 10, 3);
  const b = await basis(page);
  expect(b.behind, "drawn −10, wanted −20").toBe(true);
  expect(await muted(page)).toBe(true);
  await parse(null);
  await publish(104);
  await waitClear(page);
  expect(await boxZ(page)).toBeCloseTo(z0 - 20, 3);
});

test("the adoption consumes a pending re-bake: no second bake after it", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  await page.evaluate(() => window.__viewerDiag!.setBakeDebounceMs!(3000));
  const g = await builds(page);
  await setZ(page, -10);                         // its re-bake waits 3 s
  await publish(105);                      // adopted well before
  await waitDrawn(page);
  expect(await builds(page)).toBe(g + 1);
  await page.waitForTimeout(3500);
  expect(await builds(page), "the timer was consumed").toBe(g + 1);
  await page.evaluate(() => window.__viewerDiag!.setBakeDebounceMs!(300));
});

test("a programmed path: the plain epoch of the active fixture is never held nor behind — it follows at once, the check waits (E1)", async ({ page, context }) => {
  test.setTimeout(60_000);
  // one epoch of the active fixture G54 (idx 1), not rewritten: out of scope
  // the table as a machine has it: its G54 row is the live G54 (the mock's
  // own differs, and the path drawn against it is rebased — anchored, not
  // following; whether it arrived before the first build was a race)
  await prepare(page, context, { abc: false, frames: [[0, 1, 0, 0, ...Array(12).fill(0)]], table: true });
  const b = await basis(page);
  expect(b.mode).toBe("programmed");
  expect(b.want, "the path follows the live origin — nothing to bake").toBeNull();
  await waitChecked(page);
  const [g, z0, s0] = [await builds(page), await boxZ(page), (await activity(page)).starts];
  await parse(1);
  // admitted without the path scope (E1): the hold is the check's too
  await waitHold(page, "parsing");
  expect((await basis(page)).admission).toBeNull();
  await debounced(page, "check", async () => {
    await sendZ(-10);
    // the drawn path follows its live anchor AT ONCE — geometry, not a build
    await expect.poll(() => boxZ(page), { timeout: 3_000 }).toBeCloseTo(z0 - 10, 3);
  });
  const after = await basis(page);
  expect(after.behind, "never behind: nothing to bake").toBe(false);
  expect(after.held, "no bake asked for, none noted").toBe(false);
  expect(await builds(page), "no re-bake asked for (the scheduler's own exception)").toBe(g);
  expect(after.checkHeld, "the check's restart noted").toBe(true);
  expect((await activity(page)).starts, "no check starts beside the parse").toBe(s0);
  await parse(null);
  await publish(101);
  await expect.poll(async () => (await activity(page)).starts, { timeout: 10_000 }).toBe(s0 + 1);
  await waitChecked(page);
  expect(await checkZ(page), "the adoption's check at the live offsets").toBe(-10);
});

test("a programmed path with a rewritten epoch is held while the program re-parses", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context, { abc: false, frames: [[0, 1, 0, 1, ...Array(12).fill(0)]] });
  let b = await basis(page);
  expect(b.mode).toBe("programmed");
  expect(b.want).not.toBeNull();
  const g = await builds(page);
  await parse(1);
  await waitHold(page, "parsing");
  await debounced(page, "bake", () => setZ(page, -10));
  b = await basis(page);
  expect(b.held).toBe(true);
  expect(b.behind).toBe(true);
  expect(await muted(page)).toBe(true);
  expect(await builds(page)).toBe(g);
  await parse(null);
});

test("a failed part-frame bake: the programmed fallback is drawn, named, and MUTED until the part frame is drawn again", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  const z0 = await boxZ(page);
  await page.evaluate(() => window.__viewerDiag!.failNextPartFrameReply!());
  await setZ(page, -10);
  await expect.poll(async () => (await basis(page)).drawn ?? "", { timeout: 10_000 }).toContain('"programmed"');
  const b = await basis(page);
  expect(b.wantMode, "the display asked for stays the part frame").toBe("part");
  expect(b.want).toContain('"part"');
  expect(b.behind, "a fallback is no current path on the part").toBe(true);
  expect(await muted(page)).toBe(true);
  // the next offset change bakes the part frame again
  await setZ(page, -20);
  await waitClear(page);
  expect((await basis(page)).drawn).toContain('"part"');
  expect(await boxZ(page)).toBeCloseTo(z0 - 20, 3);
});

test("a scene rebuild leaves no key vouching for the new geometry: behind until the path is drawn again", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(true));
  await ctl({ op: "setViewerInit", data: INIT });          // the same machine again: a real scene rebuild
  await expect.poll(async () => {
    const b = await basisOrNull(page);
    return b ? { drawn: b.drawn, behind: b.behind } : null;
  }, { timeout: 20_000 }).toEqual({ drawn: null, behind: true });
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(false));
  await page.evaluate(() => window.__viewerDiag!.releasePartFrameReplies!());
  await waitClear(page);
});

// Codex R195 VP-I133: a hold's window outlives no viewer. Torn down in the
// gap and in the loading with a change held, the window's end bakes nothing:
// no part-frame worker is created for the gone component, and a reply held
// at the teardown is dropped, not applied.
for (const state of ["after_parse", "loading"] as const) {
  test(`the viewer torn down in ${state} with a change held: no worker after it, no reply applied`, async ({ page, context }) => {
    test.setTimeout(90_000);
    await page.addInitScript(() => {
      const log: string[] = [];
      (window as unknown as { __workerLog: string[] }).__workerLog = log;
      const Real = window.Worker;
      window.Worker = class extends Real {
        private label: string;
        constructor(url: string | URL, opts?: WorkerOptions) { super(url, opts); this.label = String(url); log.push(`create ${this.label}`); }
        terminate() { log.push(`terminate ${this.label}`); super.terminate(); }
      } as typeof Worker;
    });
    await prepare(page, context, { stall: [104] });
    // a reply asked for before the hold, still out at the teardown
    await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(true));
    await setZ(page, -5);
    await replyKept(page);
    await parse(1);
    await waitHold(page, "parsing");
    await debounced(page, "bake", () => setZ(page, -10));
    expect((await basis(page)).held).toBe(true);
    await parse(null);
    if (state === "loading") await publish(104);   // arrives, never answered
    await waitHold(page, state);
    // The check's restart is noted when its timer comes in the hold — set by
    // this change, or still pending from the one before: whether a change
    // sets one depends on a result or a running check at that moment (the
    // merge gate of 2026-11-05 met none there). The hold's own flag is the signal.
    await expect.poll(async () => (await basis(page)).checkHeld, { message: "a check restart noted too (E1)", timeout: 10_000 })
      .toBe(true);
    const partFrame = (log: string[], kind: string) => log.filter(l => l.startsWith(kind) && l.includes("partFrameWorker")).length;
    const checker = (log: string[]) => log.filter(l => l.startsWith("create") && l.includes("collisionWorker")).length;
    const before = await page.evaluate(() => {
      const app = (document.getElementById("app") as unknown as { __vue_app__?: { unmount(): void } }).__vue_app__;
      if (!app) throw new Error("Vue root not found");
      app.unmount();
      return [...(window as unknown as { __workerLog: string[] }).__workerLog];
    });
    expect(partFrame(before, "terminate"), "the teardown ends its worker").toBe(partFrame(before, "create"));
    // past the window's end (6 s in the gap, 20 s in the loading)
    await page.waitForTimeout(state === "loading" ? 21_000 : 7_000);
    const released = await page.evaluate(() => window.__viewerDiag!.releasePartFrameReplies!());
    expect(released, "a reply held at the teardown is dropped").toBe(0);
    const after = await page.evaluate(() => [...(window as unknown as { __workerLog: string[] }).__workerLog]);
    expect(partFrame(after, "create"), "no part-frame worker after the teardown").toBe(partFrame(before, "create"));
    expect(checker(after), "no check after the teardown (E1)").toBe(checker(before));
  });
}

// Codex R195 VP-I132: the hold asks the CONTROLLER whether the interpreter is
// idle, never whether a run basis says a run — an AUTO run without a run
// basis, an MDI executing and an unknown state hold nothing, and each ends a
// hold already there, in the gap and in the loading too (no parse asks again).
const BUSY = [
  { name: "an AUTO run without a run basis", data: { task_mode: 2, interp_state: 2 }, why: "the interpreter is busy", end: "after_parse" },
  { name: "an MDI executing", data: { task_mode: 3, interp_state: 2 }, why: "the interpreter is busy", end: "loading" },
  { name: "an unknown interpreter state", data: { task_mode: 1, interp_state: null }, why: "interpreter state unknown", end: "after_parse" },
] as const;
const IDLE = { task_mode: 1, interp_state: 1 };
for (const c of BUSY) {
  test(`${c.name}: no hold begins, and one in ${c.end} ends at once with its catch-up`, async ({ page, context }) => {
    test.setTimeout(90_000);
    await prepare(page, context, { stall: [105] });
    const z0 = await boxZ(page);
    // before the parse signal: admitted never, the change re-bakes as without a parse
    await ctl({ op: "status_delta", data: c.data });
    await parse(1);
    await expect.poll(async () => (await basis(page)).admission).toBe(c.why);
    expect((await basis(page)).hold).toBe("free");
    let g = await builds(page);
    await setZ(page, -10);
    await waitDrawn(page);
    expect(await builds(page)).toBe(g + 1);
    // idle again: the same parse holds
    await ctl({ op: "status_delta", data: IDLE });
    await waitHold(page, "parsing");
    await debounced(page, "bake", () => setZ(page, -20));
    expect((await basis(page)).held).toBe(true);
    g = await builds(page);
    await parse(null);
    if (c.end === "loading") await publish(105);    // arrives, never answered
    await waitHold(page, c.end);
    await ctl({ op: "status_delta", data: c.data });
    await expect.poll(() => builds(page), { message: `caught up as the interpreter left idle, not at the ${c.end === "loading" ? 20 : 6} s window's end`, timeout: 3_000 })
      .toBe(g + 1);
    expect((await basis(page)).hold).toBe("free");
    await waitDrawn(page);
    expect(await boxZ(page), "at the live offsets").toBeCloseTo(z0 - 20, 3);
    await ctl({ op: "status_delta", data: IDLE });
  });
}

// ---- E1 (plan basiswechsel-last Fassung 5 3e, Codex R197; split by plan
// checks v2 §1.3, operator 2026-11-26): while the program re-parses no NEW
// check starts, and the publication brings exactly one check of the new
// version at the live offsets — but a check already running computes on
// through the parse (it used to pause: the check runs through now). ----

test("E1: an offset change without a parse re-checks once, at the new offsets", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  await waitChecked(page);
  const s0 = (await activity(page)).starts;
  await setZ(page, -10);
  await expect.poll(async () => (await activity(page)).starts, { timeout: 5_000 }).toBe(s0 + 1);
  await waitChecked(page);
  expect(await checkZ(page)).toBe(-10);
});

test("E1: a running check computes on through the parse; later changes start none; the adoption starts ONE check at the live offsets", async ({ page, context }) => {
  test.setTimeout(90_000);
  await prepare(page, context);
  await waitChecked(page);
  const s0 = (await activity(page)).starts;
  // a check still running when the parse begins (the seam holds it so)
  await sweepHold(page, true);
  await setZ(page, -5);
  await expect.poll(async () => (await activity(page)).starts, { timeout: 5_000 }).toBe(s0 + 1);
  expect((await activity(page)).busy).toBe(true);
  const p0 = (await activity(page)).progress;
  await parse(1);
  await waitHold(page, "parsing");
  expect(await productHolds(page), "the parse pauses nothing").toEqual([]);
  // (i) the seam lets go: the owned check computes on INSIDE the hold —
  // progress rises or its own result lands while the parse still runs
  await sweepHold(page, false);
  await expect.poll(async () => { const a = await activity(page); return a.result || a.progress > p0; },
                    { timeout: 30_000, message: "the owned check progresses through `parsing`" }).toBe(true);
  expect((await basis(page)).hold, "still inside the hold").toBe("parsing");
  // (ii) a later change: the check ends (cancelled or its result dropped), the restart is noted
  await debounced(page, "check", () => setZ(page, -10));
  let a = await activity(page);
  expect(a.starts, "no check starts in the hold").toBe(s0 + 1);
  expect([a.busy, a.result]).toEqual([false, false]);
  expect((await basis(page)).checkHeld).toBe(true);
  // nothing left to re-check (that check ended): this change sets no
  // re-check timer — its bake timer fired (the change was taken), none is set
  await debounced(page, "bake", () => setZ(page, -20));
  expect(await page.evaluate(() => window.__viewerDiag!.checkTimerPending!()), "no re-check timer for the third change").toBe(false);
  expect((await activity(page)).starts, "nor at a third change").toBe(s0 + 1);
  // the publication: ONE check of the new version, at the live offsets
  await parse(null);
  await publish(101);
  await waitHold(page, "free");
  await expect.poll(async () => (await activity(page)).starts, { timeout: 10_000 }).toBe(s0 + 2);
  await waitChecked(page);
  expect(await checkZ(page)).toBe(-20);
  await page.waitForTimeout(1_500);
  a = await activity(page);
  expect(a.starts, "exactly one").toBe(s0 + 2);
  expect(await productHolds(page)).toEqual([]);
  // only the seam's own hold (re-applied at the check's post: "diag on" twice)
  expect(new Set(await holdLog(page)), "only the seam's own hold").toEqual(new Set(["diag on", "diag off"]));
});

test("E1: the supersede gaps send no hold at all; the noted re-check starts once", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  await waitChecked(page);
  const s0 = (await activity(page)).starts;
  await parse(1);
  await waitHold(page, "parsing");
  // a change in the hold: noted, not started
  await debounced(page, "check", () => setZ(page, -10));
  expect((await basis(page)).checkHeld).toBe(true);
  await parse(null);
  await waitHold(page, "after_parse");
  await parse(2);
  await waitHold(page, "parsing");
  await parse(null);
  await waitHold(page, "after_parse");
  expect(await holdLog(page), "no hold through the gaps").toEqual([]);
  expect((await activity(page)).starts, "none in the gaps").toBe(s0);
  await publish(101);
  await waitHold(page, "free");
  await expect.poll(async () => (await activity(page)).starts, { timeout: 10_000 }).toBe(s0 + 1);
  await waitChecked(page);
  await page.waitForTimeout(1_500);
  expect((await activity(page)).starts, "exactly once").toBe(s0 + 1);
  expect(await holdLog(page)).toEqual([]);
});

test("E1: a parse that ends without a publication — a noted restart checks once after the gap; without one the running check simply finishes", async ({ page, context }) => {
  test.setTimeout(90_000);
  // noted: one check after the 6 s gap, at the live offsets
  await prepare(page, context);
  await waitChecked(page);
  let s0 = (await activity(page)).starts;
  await parse(1);
  await waitHold(page, "parsing");
  await debounced(page, "check", () => setZ(page, -10));
  expect((await activity(page)).starts).toBe(s0);
  await parse(null);
  await waitHold(page, "after_parse");
  await page.waitForTimeout(4_000);
  expect((await activity(page)).starts, "not before the gap's end").toBe(s0);
  await expect.poll(async () => (await activity(page)).starts, { message: "one check at the gap's end", timeout: 6_000 }).toBe(s0 + 1);
  await waitChecked(page);
  expect(await checkZ(page)).toBe(-10);
  // nothing noted: a check running into the parse finishes inside it — no new start
  await sweepHold(page, true);
  await setZ(page, -20);
  await expect.poll(async () => (await activity(page)).starts, { timeout: 5_000 }).toBe(s0 + 2);
  s0 += 2;
  await parse(2);
  await waitHold(page, "parsing");
  await sweepHold(page, false);
  await waitChecked(page);
  expect((await basis(page)).hold, "finished while the parse still runs").toBe("parsing");
  await parse(null);
  await waitHold(page, "after_parse");
  await waitHold(page, "free");
  expect((await activity(page)).starts, "the running check finished, none started").toBe(s0);
  expect(await productHolds(page)).toEqual([]);
  expect(await checkZ(page)).toBe(-20);
});

test("E1: a run beginning in a hold with a noted restart — the catch-up goes through the auto check: none in the run, one at idle", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  await waitChecked(page);
  const s0 = (await activity(page)).starts;
  await parse(1);
  await waitHold(page, "parsing");
  await debounced(page, "check", () => setZ(page, -10));
  expect((await basis(page)).checkHeld).toBe(true);
  // an AUTO run without a run basis: the hold ends, its check is held by the run
  await debounced(page, "check", async () => {
    await ctl({ op: "status_delta", data: { task_mode: 2, interp_state: 2 } });
    await waitHold(page, "free");
  });
  expect((await activity(page)).starts, "no baseline check in the run").toBe(s0);
  // idle again with the parse still in the status: the hold begins anew and
  // the run's held check is noted in it — still none beside the parse
  await debounced(page, "check", async () => {
    await ctl({ op: "status_delta", data: { task_mode: 1, interp_state: 1 } });
    await waitHold(page, "parsing");
  });
  expect((await activity(page)).starts, "none beside the parse").toBe(s0);
  expect((await basis(page)).checkHeld).toBe(true);
  // the parse ends without a publication: one check after the gap
  await parse(null);
  await expect.poll(async () => (await activity(page)).starts, { timeout: 10_000 }).toBe(s0 + 1);
  await waitChecked(page);
  expect(await checkZ(page)).toBe(-10);
});

test("E1: a check parked by a rotary jog under the hold goes on after the hold — never left paused", async ({ page, context }) => {
  test.setTimeout(90_000);
  await prepare(page, context);
  await ctl({ op: "status_delta", data: { rotary_abc: [0, 0, 0] } });
  await waitChecked(page);
  const s0 = (await activity(page)).starts;
  // the seam keeps the check running until the jog parks it (the parse
  // itself pauses nothing any more)
  await sweepHold(page, true);
  await setZ(page, -5);
  await expect.poll(async () => (await activity(page)).starts, { timeout: 5_000 }).toBe(s0 + 1);
  await parse(1);
  await waitHold(page, "parsing");
  await parse(null);
  await waitHold(page, "after_parse");
  // 4 s into the gap's 6: the pose settles 4.5 s after the jog, 2.5 s behind the
  // hold's end (1.5 s were too few under load, 1 of 100)
  await page.waitForTimeout(4_000);
  // a rotary jog parks the running check (the park stays: a pose change)
  await ctl({ op: "status_delta", data: { rotary_abc: [1, 0, 0] } });
  await expect.poll(async () => (await activity(page)).resumable, { timeout: 5_000 }).toBe(true);
  // the seam lets go of the PARKED check: what continues it is the settle
  await sweepHold(page, false);
  // the hold ends (the gap's 6 s) before the pose counts as settled (4.5 s
  // after the jog): it lets go of the PARKED check, which the settle continues
  await waitHold(page, "free");
  expect((await activity(page)).resumable, "still parked as the hold ends").toBe(true);
  await waitChecked(page);
  expect((await activity(page)).starts, "continued, not restarted").toBe(s0 + 1);
});

test("E1: the re-parse line's help names the collision check", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  await parse(1);
  await expect(page.locator(".hudWarn", { hasText: "Preview re-parsing" })).toHaveCount(1);
  await expect(page.getByText("Path, limits, collision check and simulation update when it lands", { exact: false })).toHaveCount(1);
  await parse(null);
});


// ── P2b-F1 scene: a part-frame reply still out never draws a hidden preview ──
// Codex R455 probe (docs/reviews/maschinentag.r455.codex-probe.spec.ts, its
// two cases adopted here as product guards): on the real XYZAC model the
// part-frame worker's reply arrives late; the identity changes meanwhile (a
// new load of the same path, none of its publications yet). Hidden is drawn
// as an unload (ThreeViewer `_clearShownPreview`): the reply drawn after the
// hide draws nothing — superseded by the clear's programmed apply
// (`++_pfReqId`: the empty payload has no abc, `displayDecision` says
// "programmed") and, while hidden, by `_pfOnReply`'s own `if (!g) return` —
// and an old reply never replaces the new load's own drawing, in the part
// frame (its own request supersedes it) or in the programmed display (the
// third case: there only the programmed apply's `++_pfReqId` supersedes it).
const sceneNow = (page: Page) => page.evaluate(() => {
  const d = window.__viewerDiag!;
  const m = d.getPathMemory!();
  return { box: d.getPathBox!(), cpu: m.cpu.total, gpu: m.gpu.total,
           drawn: d.getPathBasis!().drawn, shown: d.getShownVersion!() };
});
const emptyScene = { box: null, cpu: 0, gpu: 0, drawn: null, shown: null };
/** A re-bake asked for in the part frame, its reply kept out. */
async function pendingOldReply(page: Page) {
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(true));
  await sendZ(-10);
  await replyKept(page);
  expect((await basis(page)).mode, "the positive control: drawn in the part frame").toBe("part");
}
/** Another load of the same path, none of its publications yet: hidden. */
async function hiddenLoad(page: Page) {
  const next = newLoad(FILE);
  await ctl({ op: "status_delta", data: loadStatus(next) });
  await expect.poll(() => sceneNow(page), { message: "hidden: nothing of the part-frame path drawn" }).toEqual(emptyScene);
  return next;
}
const twoFrames = (page: Page) =>
  page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));

test("Codex R455: a part-frame reply released while hidden draws nothing; the load's own publication draws", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  expect((await sceneNow(page)).box, "the positive control: the path drawn").not.toBeNull();
  await pendingOldReply(page);
  const next = await hiddenLoad(page);
  const count = await page.evaluate(() => {
    window.__viewerDiag!.holdPartFrameReplies!(false);
    return window.__viewerDiag!.releasePartFrameReplies!();
  });
  expect(count, "the held reply was out").toBeGreaterThan(0);
  await sendZ(-20);
  // an offset change while hidden: no re-bake may draw (its debounce is 300 ms)
  await page.waitForTimeout(500);
  expect(await sceneNow(page), "the released reply drew nothing of the hidden preview").toEqual(emptyScene);
  await ctl({ op: "raw", frame: announcement(next, 200) });
  await waitDrawn(page);
  await expect.poll(async () => (await sceneNow(page)).shown).toBe(200);
  expect((await sceneNow(page)).box, "its own publication drawn").not.toBeNull();
});

test("Codex R455: an old part-frame reply never replaces the new load's own drawing", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context);
  await pendingOldReply(page);
  const next = await hiddenLoad(page);
  await sendZ(-25);
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(false));
  await ctl({ op: "raw", frame: announcement(next, 201) });
  await waitDrawn(page);
  await expect.poll(async () => (await sceneNow(page)).shown).toBe(201);
  // the offset can reach the viewer after the announcement: the new load is
  // then drawn at the one before it and re-baked 300 ms later (P5 gate 2)
  await expect.poll(async () => (await sceneNow(page)).drawn, { message: "the new drawing at the offset sent" }).toContain("[0,0,-25,");
  const before = await sceneNow(page);
  expect(before.box, "the new load's own path drawn").not.toBeNull();
  const count = await page.evaluate(() => window.__viewerDiag!.releasePartFrameReplies!());
  expect(count, "the old reply was out").toBeGreaterThan(0);
  await twoFrames(page);
  expect(await sceneNow(page), "the old part-frame reply changed nothing of the new drawing").toEqual(before);
});

test("an old part-frame reply never replaces the new load's PROGRAMMED drawing", async ({ page, context }) => {
  test.setTimeout(60_000);
  await prepare(page, context, { plain: [202] });
  await pendingOldReply(page);
  const next = await hiddenLoad(page);
  await sendZ(-25);
  await page.evaluate(() => window.__viewerDiag!.holdPartFrameReplies!(false));
  await ctl({ op: "raw", frame: announcement(next, 202) });
  await waitDrawn(page);
  await expect.poll(async () => (await sceneNow(page)).shown).toBe(202);
  expect((await basis(page)).mode, "the positive control: the new load drawn programmed").toBe("programmed");
  await expect.poll(() => boxZ(page), { message: "the new drawing at the offset sent" }).toBe(-125);
  const before = await sceneNow(page);
  expect(before.box, "the new load's own path drawn").not.toBeNull();
  const count = await page.evaluate(() => window.__viewerDiag!.releasePartFrameReplies!());
  expect(count, "the old reply was out").toBeGreaterThan(0);
  await twoFrames(page);
  expect(await sceneNow(page), "the old part-frame reply changed nothing of the programmed drawing").toEqual(before);
});
