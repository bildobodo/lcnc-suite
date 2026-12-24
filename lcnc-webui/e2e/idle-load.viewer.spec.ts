// The viewer's idle load (F16, plan R631–R633): on the real machine the
// joints' feedback moves on every status while the axes stand, and every
// status was a full draw (the machine's trace 21.11.: renders == status
// frames, 1.6 M triangles each, the GPU 4–5 frames behind). The viewer now
// draws a change of the POSE alone only when something moved visibly since
// the last DRAW (viewer/renderBound.ts); the ViewCube draws on demand; the
// banner's pulse is a compositor layer.
//
// The machine's case: a table chain (the path rides the table, clipped at
// the machine bounds, its overflow drawn), a dense program, the encoder
// noise of a standing machine — on the 3-axis chain and a 5-axis one.
import { test, expect, type Page } from "./test";
import * as THREE from "three";
import { STLExporter } from "three/examples/jsm/exporters/STLExporter.js";
import { encode } from "@msgpack/msgpack";
import { ctl, MOCK } from "./ctl";
import { framesDrawn } from "./viewerSettle";
import { fulfillPreview, publishFile, routeText } from "./programFixture";
import { readFileSync } from "node:fs";

type Stats = { draws: number; poseSkip: number; poseDraw: Record<string, number>; cubeDraws: number;
  decideN: number; decideMsSum: number; decideMsMax: number; boundMsSum: number; boundMsMax: number };
const stats = (page: Page) => page.evaluate(() => window.__viewerDiag!.getDrawStats!()) as Promise<Stats>;
const delta = (a: Stats, b: Stats) => ({
  draws: b.draws - a.draws, skip: b.poseSkip - a.poseSkip, cube: b.cubeDraws - a.cubeDraws, decided: b.decideN - a.decideN,
  why: Object.fromEntries(Object.keys(b.poseDraw).map(k => [k, b.poseDraw[k]! - (a.poseDraw[k] ?? 0)]).filter(([, n]) => (n as number) > 0)),
});

/** A dense zigzag (36 000 points), the right part past the machine bounds:
 *  chunked fat lines, clipped, with their overflow overlay. */
function densePreview() {
  const feed: number[][] = [], lines: number[] = [], outside: number[] = [];
  let line = 3;
  for (let r = 0; r < 120; r++) {
    const y = -150 + r * 2.5;
    for (let c = 0; c < 300; c++) {
      const x = -150 + (r % 2 === 0 ? c : 299 - c) * 1.2;
      feed.push([x, y, 0]); lines.push(line++); outside.push(x > 150 ? 1 : 0);
    }
  }
  return {
    lines: line,
    body: Buffer.from(encode({ file: "/dense.ngc", preview_schema: 11, feed, feed_lines: lines, feed_outside: new Uint8Array(outside),
      rapid: [[0, 0, 60], [-150, -150, 60], [-150, -150, 5]], rapid_outside: new Uint8Array(3) })),
  };
}

const stl = (g: THREE.BufferGeometry) => Buffer.from(new STLExporter().parse(new THREE.Mesh(g), { binary: true }).buffer);

const TABLE_3 = {
  units: "mm", stl_base_url: "/machine/", axes: ["X", "Y", "Z"],
  parts: [{ id: "table", file: "table.stl", group: "table", translate: [0, 0, -30] }, { id: "head", file: "head.stl", group: "head", translate: [0, 0, 120] }],
  groups: [{ id: "table", parent: "root" }, { id: "head", parent: "root" }, { id: "tool", parent: "head" }],
  kinematics: [
    { group: "table", joint: 0, type: "translate", direction: "x", sign: -1 },
    { group: "table", joint: 1, type: "translate", direction: "y", sign: -1 },
    { group: "head", joint: 2, type: "translate", direction: "z", sign: 1 },
  ],
  workGroup: "table", toolGroup: "tool",
  machine_bounds: { origin: [-200, -200, -10], size: [340, 400, 200] },
};
const TABLE_5 = {
  ...TABLE_3, axes: ["X", "Y", "Z", "A"],
  parts: [{ id: "table", file: "table.stl", group: "work", translate: [0, 0, -30] }, { id: "head", file: "head.stl", group: "head", translate: [0, 0, 120] }],
  groups: [{ id: "slide", parent: "root" }, { id: "a", parent: "slide" }, { id: "work", parent: "a" },
           { id: "head", parent: "root" }, { id: "tool", parent: "head" }],
  kinematics: [
    { group: "head", joint: 0, type: "translate", direction: "x", sign: 1 },
    { group: "slide", joint: 1, type: "translate", direction: "y", sign: -1 },
    { group: "head", joint: 2, type: "translate", direction: "z", sign: 1 },
    { group: "a", joint: 3, type: "rotate", direction: "x", sign: 1 },
  ],
  workGroup: "work",
};

async function machineWithProgram(page: Page, init: Record<string, unknown>) {
  const preview = densePreview();
  await page.context().route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: preview.body }));
  await routeText(page.context(), Array.from({ length: preview.lines + 1 }, (_, i) => i === 0 ? "(dense)" : `G1 X${i}`).join("\n"));
  await page.route("**/machine/table.stl", r => r.fulfill({ contentType: "application/octet-stream", body: stl(new THREE.BoxGeometry(400, 400, 60)) }));
  await page.route("**/machine/head.stl", r => r.fulfill({ contentType: "application/octet-stream", body: stl(new THREE.CylinderGeometry(40, 40, 160, 32).rotateX(Math.PI / 2)) }));
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready)).toBe(true);
  const n = (init.axes as string[]).length;
  await ctl({ op: "setViewerInit", data: init });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready ? window.__viewerDiag.getAppearance?.().parts.length ?? 0 : 0),
    { timeout: 20_000 }).toBe(2);
  await ctl({ op: "status_delta", data: { active_file: "/dense.ngc", joint_pos: Array(n).fill(0), machine_pos: Array(n).fill(0),
    rotary_abc: [0, 0, 0] } });
  await publishFile("/dense.ngc", 4711);
  await expect(page.locator(".codeLine").nth(3)).toBeVisible();
  await ctl({ op: "quiet", on: true });   // only this spec's statuses (no heartbeat echo)
}

/** The viewer has stopped drawing: the draw count stands for 0.6 s. */
async function settled(page: Page) {
  let last = -1;
  await expect.poll(async () => { const d = (await stats(page)).draws; const same = d === last; last = d; return same; },
    { intervals: [600], timeout: 30_000, message: "the viewer settles" }).toBe(true);
}

/** `n` statuses ~30 Hz (the gateway's active rate), then two frames for the
 *  last one to be applied and decided. */
async function stream(page: Page, n: number, at: (i: number) => Record<string, unknown>) {
  for (let i = 0; i < n; i++) {
    await ctl({ op: "status_delta", data: at(i) });
    await page.waitForTimeout(33);   // the RATE of the stimulus — every read waits for frames
  }
  await framesDrawn(page, 3);
}

/** `n` statuses that must each DRAW, each sent once the page has handled the
 *  one before (a pose decision, or a draw that needed none) and that handling
 *  drew: the counts are then the viewer's decisions, never the frames a
 *  loaded page found in a fixed time. A step
 *  whose statuses DRAW is paced so — the merge gate of 2026-12-14 decided 12
 *  of 40 statuses at the 33 ms pace (each zoomed draw took longer), and the
 *  draw count measured the page's frame rate under load. A stimulus CYCLES
 *  three values, never two: should a stray draw let one status through
 *  early and two land in one frame, the pose shown is still not the one
 *  drawn before — the merge costs one count, never the test (a status equal
 *  to the applied pose is neither decided nor drawn: the poll would wait).
 *  Two in one frame is the limit this covers: three would come back to the
 *  pose drawn before (Fable, f3453e6e). The start counts: the cycled value
 *  begins at 0, so the cycle ENDS on it (−a, +a, 0) and the whole sequence
 *  with its start is a three-cycle — begun −a, 0, the first two merged went
 *  back to the start (Codex R676 MT-I135). */
const cycle3 = (i: number, a: number) => [-a, a, 0][i % 3]!;
async function streamDecided(page: Page, n: number, at: (i: number) => Record<string, unknown>) {
  for (let i = 0; i < n; i++) {
    const s = await stats(page);
    const before = s.decideN + s.draws;
    await ctl({ op: "status_delta", data: at(i) });
    let seen = s;
    await expect.poll(async () => { seen = await stats(page); return seen.decideN + seen.draws; },
      { intervals: [16], timeout: 15_000, message: `status ${i + 1} of ${n} handled` }).toBeGreaterThan(before);
    // a draw happened in the very read that let the status through: a
    // decision that counted its reason but skipped the draw is red here,
    // never hidden by a later frame (Codex R675 MT-I134); the counters move
    // in one synchronous call (ThreeViewer's animate). After a stray draw
    // the draw seen may be the stray's: the reason counts of the step tie
    // the draws to the statuses
    expect(seen.draws, `status ${i + 1} of ${n} drew (${JSON.stringify(delta(s, seen))})`).toBeGreaterThan(s.draws);
  }
  await framesDrawn(page, 3);
}

const noise = (amp: number) => (Math.random() * 2 - 1) * amp;
/** The measured numbers, in the run's output (the build's record). */
const note = (what: string, v: unknown) => console.log(`[F16] ${what} ${JSON.stringify(v)}`);

test.afterEach(async () => { await ctl({ op: "quiet", on: false }); });

test("3-axis table chain at rest with encoder noise: the noise draws nothing; visible noise and real motion draw", async ({ page }) => {
  test.setTimeout(120_000);
  await machineWithProgram(page, TABLE_3);
  await settled(page);
  // G1: ±2 µm on every joint (feedback and machine position) and on the
  // table pose, 90 statuses — the old exact compare drew every one
  let s0 = await stats(page);
  await stream(page, 90, () => {
    const j = [noise(0.002), noise(0.002), noise(0.002)];
    return { joint_pos: j, machine_pos: j, rotary_abc: [noise(0.0001), 0, 0] };
  });
  const s1 = await stats(page);
  let d = delta(s0, s1);
  note("3-axis noise ±2 µm, 90 statuses", d);
  // the cost R633 asked for: preparing the frame and deciding, per pose-only
  // status, on this dense scene (a measurement for the record, no limit — the
  // machine's own telemetry carries pose_decide_mean_ms / _max_ms)
  // — the whole decision and the bound's share (the matrix compare and the
  // corners), with the page timer's measured step (coarsened in a browser)
  const nDec = Math.max(1, s1.decideN - s0.decideN);
  const timerStepMs = await page.evaluate(() => {
    let a = performance.now(), step = Infinity;
    for (let i = 0; i < 200_000 && step > 0.001; i++) { const b = performance.now(); if (b > a) { step = Math.min(step, b - a); a = b; } }
    return step;
  });
  note("decision cost (ms)", { n: s1.decideN - s0.decideN,
    mean: +((s1.decideMsSum - s0.decideMsSum) / nDec).toFixed(3), maxSinceLoad: +s1.decideMsMax.toFixed(3),
    boundMean: +((s1.boundMsSum - s0.boundMsSum) / nDec).toFixed(3), boundMaxSinceLoad: +s1.boundMsMax.toFixed(3),
    timerStepMs: +timerStepMs.toFixed(4) });
  expect(d.skip, `decisions were made (${JSON.stringify(d)})`).toBeGreaterThan(30);
  expect(d.draws, `the noise drew (${JSON.stringify(d)})`).toBeLessThanOrEqual(1);
  // G4: a real move — every applied status moves 1 mm: none is skipped, each
  // draws (paced by the page: the count is the viewer's, not the frames). Its
  // draws are full renders (the trail's step), not pose decisions: the
  // per-status draw check in streamDecided carries this step
  s0 = await stats(page);
  await streamDecided(page, 30, i => ({ joint_pos: [i + 1, 0, 0], machine_pos: [i + 1, 0, 0] }));
  d = delta(s0, await stats(page));
  note("3-axis real move 1 mm/status, 30 statuses", d);
  expect(d.skip, `a real move skips nothing (${JSON.stringify(d)})`).toBe(0);
  expect(d.draws, `a real move draws (${JSON.stringify(d)})`).toBeGreaterThanOrEqual(27);
  // G2: closed in until the same ±2 µm are pixels: now the noise IS visible
  // and draws — by the bound (it stays below the trail's 0.01 mm step).
  // −2 / +2 / 0 µm in turn from 0 (2–4 µm from status to status), paced by the
  // page (streamDecided): every status is decided and draws.
  await stream(page, 1, () => ({ joint_pos: [0, 0, 0], machine_pos: [0, 0, 0] }));
  await page.evaluate(() => window.__viewerDiag!.zoomBy!(1500));
  await settled(page);
  s0 = await stats(page);
  await streamDecided(page, 40, i => { const a = cycle3(i, 0.002); const j = [a, a, 0]; return { joint_pos: j, machine_pos: j }; });
  d = delta(s0, await stats(page));
  note("3-axis zoomed ×1500, −2 / +2 / 0 µm, 40 statuses", d);
  expect(d.decided, `each status decided (${JSON.stringify(d)})`).toBeGreaterThanOrEqual(36);
  expect(d.skip, `visible noise is never left undrawn (${JSON.stringify(d)})`).toBe(0);
  expect(d.why.bound ?? 0, `visible noise draws by the bound (${JSON.stringify(d)})`).toBeGreaterThanOrEqual(36);
});

test("a slow creep draws when it becomes visible: the drawn pose never lags half a pixel (vertex oracle)", async ({ page }) => {
  test.setTimeout(120_000);
  await machineWithProgram(page, TABLE_3);
  // close in: 1 µm a status is a fraction of a pixel here, and the trail's
  // own 0.01 mm step is several statuses apart — the bound decides between
  await page.evaluate(() => window.__viewerDiag!.zoomBy!(300));
  // the oracle's own snapshot of every DRAW (not the decision's reference)
  await page.evaluate(() => window.__viewerDiag!.watchPoseLag!(true));
  await settled(page);
  const s0 = await stats(page);
  let worst = 0, x = 0;
  for (let i = 0; i < 150; i++) {
    x += 0.001;
    await ctl({ op: "status_delta", data: { joint_pos: [x, 0, 0], machine_pos: [x, 0, 0] } });
    await framesDrawn(page, 2);
    worst = Math.max(worst, (await page.evaluate(() => window.__viewerDiag!.getPoseLag!())) ?? Infinity);
  }
  const d = delta(s0, await stats(page));
  note("creep 1 µm/status ×150, zoomed ×300", { ...d, worstLagPx: worst });
  expect(worst, "the largest lag of a real vertex behind the drawn frame (px)").toBeLessThan(0.5);
  expect(worst, "the oracle saw a lag at all (it measures, not returns 0)").toBeGreaterThan(0);
  expect(d.why.bound ?? 0, `it drew when the creep became visible (${JSON.stringify(d)})`).toBeGreaterThan(0);
  expect(d.skip, `and skipped the invisible steps (${JSON.stringify(d)})`).toBeGreaterThan(0);
});

test("5-axis table chain: linear noise draws nothing; any move of the rotary between the clip planes and the work draws", async ({ page }) => {
  test.setTimeout(120_000);
  await machineWithProgram(page, TABLE_5);
  await settled(page);
  let s0 = await stats(page);
  await stream(page, 90, () => { const j = [noise(0.002), noise(0.002), noise(0.002), 0]; return { joint_pos: j, machine_pos: j }; });
  let d = delta(s0, await stats(page));
  note("5-axis linear noise ±2 µm, 90 statuses", d);
  expect(d.skip).toBeGreaterThan(30);
  expect(d.draws, `linear noise drew (${JSON.stringify(d)})`).toBeLessThanOrEqual(1);
  // the clip edge can slide far on a tiny relative move: the rotary chain is
  // compared exactly, no tolerance (R633) — conservative by design
  await settled(page);
  s0 = await stats(page);
  await streamDecided(page, 20, i => ({ joint_pos: [0, 0, 0, cycle3(i, 1e-5)], machine_pos: [0, 0, 0, cycle3(i, 1e-5)] }));
  d = delta(s0, await stats(page));
  note("5-axis rotary −1e-5 / +1e-5 / 0°, 20 statuses", d);
  expect(d.decided, `each status decided (${JSON.stringify(d)})`).toBeGreaterThanOrEqual(18);
  expect(d.skip, `a rotary change is never left undrawn (${JSON.stringify(d)})`).toBe(0);
  expect(d.why.chain ?? 0, `a rotary change draws by its chain (${JSON.stringify(d)})`).toBeGreaterThanOrEqual(18);
});

test("a ghost that appears or goes with the table pose alone is drawn the next frame (MT632-01)", async ({ page }) => {
  test.setTimeout(120_000);
  // the product's own TWP model (TRSRN) — the ghost follows the A stamp at 0.01°
  const mj = JSON.parse(readFileSync(new URL("../../scripts/test_fixtures/legacy_sim/machine-xyzacb-trsrn/machine.json", import.meta.url), "utf8"));
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready)).toBe(true);
  await ctl({ op: "setAxes", axes: ["X", "Y", "Z", "A", "B", "C"] });
  await ctl({ op: "setViewerInit", data: {
    units: "mm", axes: ["X", "Y", "Z", "A", "B", "C"], parts: [], groups: mj.groups, kinematics: mj.kinematics,
    workGroup: mj.workGroup, toolGroup: mj.toolGroup, machine_bounds: { origin: [-500, -500, -500], size: [1000, 1000, 1000] },
    kins: { type: "xyzacb-trsrn", params: { y_pivot: 50, z_pivot: 120, x_offset: 0, y_offset: 0, y_rot_axis: -1000, z_rot_axis: -2000, nut_angle: 55 } },
  } });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready === true && window.__viewerDiag.drewObject!("programZeroGhost") !== null),
    { timeout: 20_000 }).toBe(true);
  const base = { kins_type: 0, g5x_index: 1, wcs_prov_a: [0, 0, 0, 0, 0, 0, 0, 0, 0], g5x_offset: [100, -50, -420, 0, 0, 0, 0, 0, 0],
    joint_pos: [0, 0, 0, 0, 0, 0], machine_pos: [0, 0, 0, 0, 0, 0] };
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "status_delta", data: { ...base, rotary_abc: [0.0100001, 0, 0] } });
  await settled(page);
  const drew = () => page.evaluate(() => window.__viewerDiag!.drewObject!("programZeroGhost"));
  expect(await drew(), "the ghost stands (A 0.0100001° off its 0 stamp)").toBe(true);
  for (const [a, want] of [[0.0099999, false], [0.0100001, true], [0.0099999, false]] as const) {
    const s0 = await stats(page);
    await ctl({ op: "status_delta", data: { rotary_abc: [a, 0, 0] } });   // the table pose ALONE
    await framesDrawn(page, 3);
    expect(await drew(), `A ${a}°: the ghost ${want ? "appears" : "goes"} in the next frame`).toBe(want);
    const d = delta(s0, await stats(page));
    note(`ghost at A ${a}°`, { drawn: want, ...d });
    expect(d.why.set ?? 0, `drawn for the visible set (${JSON.stringify(d)})`).toBeGreaterThan(0);
  }
  await settled(page);
});

test("the ViewCube draws on demand: nothing at rest; a camera move, a hover, a theme and its font each draw", async ({ page }) => {
  test.setTimeout(120_000);
  // hold the UI font: the cube re-draws its labels when it arrives (MT631-02)
  let release!: () => void;
  const held = new Promise<void>(r => { release = r; });
  await page.route(/Inter[^/]*\.woff2/, async r => { await held; await r.continue(); });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready)).toBe(true);
  await ctl({ op: "quiet", on: true });
  await settled(page);
  const cube = () => stats(page).then(s => s.cubeDraws);
  const rest = await cube();
  await page.waitForTimeout(1500);   // a window of REST — nothing else happens in it
  note("cube draws in 1.5 s at rest", await cube() - rest);
  expect(await cube() - rest, "at rest the cube draws nothing").toBe(0);
  // the font arrives with the camera and the pointer still: its labels redraw
  release();
  await expect.poll(cube, { message: "the cube draws its labels in the loaded face" }).toBeGreaterThan(rest);
  let before = await cube();
  await page.evaluate(() => window.__viewerDiag!.setView!("iso"));
  await expect.poll(cube, { message: "a camera move" }).toBeGreaterThan(before);
  await settled(page);
  before = await cube();
  const box = (await page.locator("canvas.viewCube").boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await expect.poll(cube, { message: "a hover" }).toBeGreaterThan(before);
  before = await cube();
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"));
  await expect.poll(cube, { message: "a theme" }).toBeGreaterThan(before);
});

/** The share of the viewer canvas's pixels (as composited, overlays
 *  included) that differ from its most common colour — decoded in the page. */
async function inkOf(page: Page): Promise<number> {
  const png = await page.locator("canvas[data-viewer-canvas]").screenshot();
  return page.evaluate(async bytes => {
    const bmp = await createImageBitmap(new Blob([new Uint8Array(bytes)], { type: "image/png" }));
    const x = new OffscreenCanvas(bmp.width, bmp.height).getContext("2d")!;
    x.drawImage(bmp, 0, 0);
    const d = x.getImageData(0, 0, bmp.width, bmp.height).data;
    const count = new Map<number, number>();
    for (let i = 0; i < d.length; i += 4) { const k = (d[i]! << 16) | (d[i + 1]! << 8) | d[i + 2]!; count.set(k, (count.get(k) ?? 0) + 1); }
    return 1 - Math.max(...count.values()) / (d.length / 4);
  }, [...png]);
}

test("a lost and restored WebGL context draws the scene again, at rest too (Fable B1)", async ({ page }) => {
  test.setTimeout(120_000);
  await machineWithProgram(page, TABLE_3);
  await settled(page);
  const ctx = (what: "lose" | "restore") => page.evaluate(what => new Promise<void>(done => {
    const c = document.querySelector("canvas[data-viewer-canvas]") as HTMLCanvasElement;
    const w = window as unknown as { __f16Ext?: WEBGL_lose_context };
    w.__f16Ext ??= (c.getContext("webgl2") as WebGL2RenderingContext).getExtension("WEBGL_lose_context")!;
    c.addEventListener(what === "lose" ? "webglcontextlost" : "webglcontextrestored", () => done(), { once: true });
    if (what === "lose") w.__f16Ext.loseContext(); else w.__f16Ext.restoreContext();
  }), what);
  const before = await inkOf(page);
  // the labels' read says what the screen shows: nothing while the context is
  // gone — at rest too, where no frame was prepared since the last draw — and
  // the restore's frame once it is drawn (Codex R660 LP-I11)
  const shownNow = () => page.evaluate(() => window.__viewerDiag!.getLabelBoxes!().shown);
  // settled: on screen — so the "pending" below is the loss's, not a frame's
  expect(["drawn", "skipped"], "settled: the labels' frame is on screen").toContain(await shownNow());
  await ctx("lose");
  expect(await shownNow(), "a lost context shows nothing — the labels are pending").toBe("pending");
  // jitter while the context is gone: nothing is drawn, nothing breaks
  await stream(page, 10, () => { const j = [noise(0.002), noise(0.002), noise(0.002)]; return { joint_pos: j, machine_pos: j }; });
  const lost = await inkOf(page);
  expect(await shownNow(), "after the jitter the labels are still pending").toBe("pending");
  // AT REST — no status at all — the restore alone must bring the picture back
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "cadence", on: false });
  await ctx("restore");
  await framesDrawn(page, 3);
  await settled(page);
  const restored = await inkOf(page);
  expect(await shownNow(), "the restore's frame is drawn").toBe("drawn");
  note("context lost and restored, at rest (ink: share of pixels off the commonest colour)", { before, lost, restored });
  expect(before - lost, "losing the context empties the canvas (the guard can see a missing picture)").toBeGreaterThan(0.02);
  expect(restored - lost, "the restored canvas shows the scene again, at rest").toBeGreaterThan((before - lost) * 0.8);
  // and its reference is the restored frame: jitter after it draws nothing
  await ctl({ op: "cadence", on: true });
  await ctl({ op: "quiet", on: false });
  const s0 = await stats(page);
  await stream(page, 30, () => { const j = [noise(0.002), noise(0.002), noise(0.002)]; return { joint_pos: j, machine_pos: j }; });
  const d = delta(s0, await stats(page));
  note("jitter after the restore", d);
  expect(d.draws, `the jitter after the restore drew (${JSON.stringify(d)})`).toBeLessThanOrEqual(1);
});

// The pulse itself (F16, P3) is a layer's opacity: a PULSING banner (not
// homed — idle no longer pulses, operator 2026-12-12) paints nothing.
test("a pulsing banner paints nothing: no main-frame paint while it pulses (F16, P3)", async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.goto(MOCK);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready)).toBe(true);
  await ctl({ op: "status_delta", data: { estop: false, is_estop: false, enabled: true, is_enabled: true, homed: [0, 0, 0] } });
  await expect(page.locator(".statusBanner")).toHaveClass(/banner-pulse/);
  await ctl({ op: "quiet", on: true });
  await settled(page);
  await page.waitForTimeout(1000);   // the banner's state cross-fade ends
  const browser = page.context().browser()!;
  await browser.startTracing(page, { categories: ["devtools.timeline"] });
  await page.waitForTimeout(3000);   // the MEASURED window (3 s at rest)
  const trace = JSON.parse((await browser.stopTracing()).toString()) as { traceEvents: { name: string }[] };
  const paints = trace.traceEvents.filter(e => e.name === "Paint").length;
  note("main-frame paints in 3 s, not homed (banner pulsing)", paints);
  // the background animation painted twice per frame (≈ 360 in 3 s)
  expect(paints, "main-frame paints in 3 s while the banner pulses").toBeLessThan(20);
});

// At REST — homed, idle, a calm banner fill, an unread message (the machine's
// real rest; operator 2026-12-12) — nothing paints either: the old message
// pulse moved the button's background and painted every frame.
test("at rest nothing paints: homed idle, a calm banner, an unread message (2026-12-12)", async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.addInitScript(() => localStorage.setItem("lcnc-messages",
    JSON.stringify([{ id: 1, kind: 2, text: "Command: Machine busy", ts: Date.now() }])));
  await page.goto(MOCK);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready)).toBe(true);
  await ctl({ op: "status_delta", data: { estop: false, is_estop: false, enabled: true, is_enabled: true, homed: [1, 1, 1] } });
  await expect(page.locator(".statusBanner")).toContainText("IDLE");
  await expect(page.locator(".statusBanner")).not.toHaveClass(/banner-pulse/);
  await expect(page.getByTitle(/^Messages \(1\)$/)).toHaveClass(/\bwarning\b/);
  await ctl({ op: "quiet", on: true });
  await settled(page);
  await page.waitForTimeout(1000);   // the banner's state cross-fade ends
  const browser = page.context().browser()!;
  await browser.startTracing(page, { categories: ["devtools.timeline"] });
  await page.waitForTimeout(3000);   // the MEASURED window (3 s at rest)
  const trace = JSON.parse((await browser.stopTracing()).toString()) as { traceEvents: { name: string }[] };
  const paints = trace.traceEvents.filter(e => e.name === "Paint").length;
  note("main-frame paints in 3 s at rest (homed idle, an unread message)", paints);
  expect(paints, "main-frame paints in 3 s at rest").toBeLessThan(20);
});
