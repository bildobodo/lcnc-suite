// The 3D labels as drawn (plate labels, operator 2026-12-13): every label is
// ONE height on screen at every zoom, an axes label never stands on its own
// origin, no two plates overlap — the placement covers every label, not only
// the pins' (the top view put "G54" on "Program bounds", renders 13.12.) —
// and an axes label's place is continuous: the table's jitter at C = 45°
// from above (the X and the Y tip level on screen, far over the origin)
// switches the highest tip and never moves the label (Fable LP-F03, Codex
// R657 LP-I04: at C = 180° the Z tip always won by 0.06 px — no switch).
import { test, expect, type Page, type BrowserContext } from "./test";
import { readFileSync } from "node:fs";
import { encode } from "@msgpack/msgpack";
import { ctl } from "./ctl";
import { framesDrawn, topViewStands } from "./viewerSettle";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { fulfillPreview, publishFile, routeText } from "./programFixture";
import { LABEL_PLATE } from "../src/viewer/labelPlate";
import { LABEL_ROW_PX } from "../src/viewer/pointMarker";

const MODEL = new URL("../../examples/sim_config/machine-5axis-xyzac/", import.meta.url);
const machine = JSON.parse(readFileSync(new URL("machine.json", MODEL), "utf8"));
const Z9 = [0, 0, 0, 0, 0, 0, 0, 0, 0];
const SET_UP = { touchX: 150, touchY: 0, touchZ: -300, fastFeed: 2000, slowFeed: 200, traverseFeed: 6000,
  maxZTravel: 180, retractDist: 2, spindleZeroHeight: 180 };
const LAYERS = { hud: false, toolpath: true, rapids: false, backplot: false, tool: false, workzero: true, groundGrid: false,
  toolsetter: true, toolChange: true, bounds: false, toolpathBounds: true, machine: false };

/** A pocket from the work zero into +X +Y, down to Z −30: the program box's
 *  label corner (min X, min Y, max Z) IS the work zero — both labels start
 *  on one spot whenever the zero's arrows do not lift its label. */
function program(sx = 120, sy = 80, zs = [0, -10, -20, -30], file = "/labels.ngc") {
  const feed: number[][] = [], lines: number[] = [];
  let line = 3;
  for (const z of zs)
    for (const p of [[0, 0], [sx, 0], [sx, sy], [0, sy], [0, 0]]) { feed.push([p[0]!, p[1]!, z]); lines.push(line++); }
  return {
    lines: line,
    body: Buffer.from(encode({ file, preview_schema: 11, feed, feed_lines: lines,
      feed_outside: new Uint8Array(feed.length), rapid: [], rapid_outside: new Uint8Array(0), violations: [], violations_total: 0,
      wcs_basis: { g5x: Z9, g92: Z9, rotation: 0 }, wcs_basis_index: 1, wcs_used: [1] })),
  };
}

const pose = (c: number, y = 0) => [0, y, -100, 0, c];
const textOf = (lines: number) => Array.from({ length: lines + 1 }, (_, i) => i === 0 ? "(labels)" : `G1 X${i}`).join("\n") + "\n";

const settings = (theme: string, layers: Record<string, boolean> = LAYERS, onTop: Record<string, boolean> = {}) =>
  ctl({ op: "raw", frame: { type: "settings_changed", settings: { toolsetter: SET_UP, display: { theme },
    viewer: { machineEdges: false, layers, onTop } } } });
const init = () => ctl({ op: "setViewerInit", data: { units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"],
  parts: machine.parts, groups: machine.groups, kinematics: machine.kinematics,
  workGroup: machine.workGroup, toolGroup: machine.toolGroup,
  joint_limits: [[-250, 250], [-200, 200], [-400, 0], [-110, 110], [-360, 360]] } });

async function scene(page: Page, context: BrowserContext, c: number) {
  const prog = program();
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  await context.route(/\/g30(\?|$)/, r => r.fulfill({ json: { ok: true, values: { X: -150, Y: 60, Z: -40, A: 0, C: 0 }, mtime_ms: 1, units: "mm" } }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: prog.body }));
  await routeText(context, textOf(prog.lines));
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await init();
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready ? window.__viewerDiag.getAppearance?.().parts.length ?? 0 : 0),
    { timeout: 20_000 }).toBe(machine.parts.length);
  await ctl({ op: "status_delta", data: { joint_pos: pose(c), actual_position: pose(c), position: pose(c),
    g5x_index: 1, g5x_offset: Z9, g92_offset: Z9, tool_offset: Z9, rotation_xy: 0, interp_state: 1 } });
  await settings("light");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await ctl({ op: "status_delta", data: { active_file: "/labels.ngc" } });
  await publishFile("/labels.ngc", 4711, null, { active_file: "/labels.ngc" });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.getPathBox?.() ?? null), { timeout: 30_000 }).not.toBeNull();
  await expect.poll(async () => {
    const l = await page.evaluate(() => window.__viewerDiag?.getLabels?.());
    return l && l.laidOut === l.total && l.labels.some(x => /^Program bounds · /.test(x.text)) ? "laid out" : JSON.stringify(l);
  }, { timeout: 20_000 }).toBe("laid out");
}

type Box = { kind: string; text: string; x0: number; y0: number; x1: number; y1: number;
  origin: { x: number; y: number } | null; tips: number[] | null };
const draws = (page: Page) => page.evaluate(() => window.__viewerDiag!.getDrawStats!().draws);
/** The plates of the last prepared pose, read once the screen shows it with
 *  nothing pending: `exact` — that pose was DRAWN (a pixel read, a draw
 *  proof); otherwise a pose a decision left undrawn counts too (F16: on
 *  screen within half a drawing-buffer px — a tolerance check; Fable LP-B06,
 *  Codex R658 LP-I08). */
const boxes = async (page: Page, exact = false): Promise<Box[]> => {
  await framesDrawn(page, 2);
  let got: Box[] = [];
  await expect.poll(async () => {
    const r = (await page.evaluate(() => window.__viewerDiag!.getLabelBoxes!()))!;
    got = r.boxes;
    return r.shown === "drawn" || (!exact && r.shown === "skipped");
  }, { message: exact ? "the prepared pose is drawn" : "the prepared pose is on screen" }).toBe(true);
  return got;
};
/** A view preset tweens the camera: settled once two reads a few frames
 *  apart give the same plates (Codex R657 LP-I05). */
const settledBoxes = async (page: Page, exact = false): Promise<Box[]> => {
  let last = "", got: Box[] = [];
  await expect.poll(async () => {
    got = await boxes(page, exact);
    const key = JSON.stringify(got.map(b => [b.kind, Math.round(b.x0 * 10), Math.round(b.y0 * 10)]));
    const same = key === last;
    last = key;
    return same;
  }, { message: "the view stands", intervals: [100, 100, 200, 250] }).toBe(true);
  return got;
};
const overlaps = (bs: Box[]) => {
  const out: string[] = [];
  for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) {
    const a = bs[i]!, b = bs[j]!;
    const dx = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0), dy = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
    if (dx > 0.5 && dy > 0.5) out.push(`${a.text} × ${b.text} (${dx.toFixed(1)} × ${dy.toFixed(1)} px)`);
  }
  return out;
};
const onOrigin = (bs: Box[]) => bs.filter(b => b.origin && b.origin.x > b.x0 && b.origin.x < b.x1 && b.origin.y > b.y0 && b.origin.y < b.y1)
  .map(b => b.text);

test("every 3D label is one plate high at every zoom; no plate overlaps another; G54 never stands on its origin", async ({ page, context }) => {
  test.setTimeout(90_000);
  await scene(page, context, 0);
  await settings("light", { ...LAYERS, bounds: true });
  // the theme stays: the bounds' label showing is the sign the layers landed (Fable LP-C03)
  await expect.poll(async () => (await settledBoxes(page)).some(b => b.kind === "machineBounds"), { message: "the bounds layer is on" }).toBe(true);
  for (const view of ["iso", "z+"] as const) {
    await page.evaluate(v => window.__viewerDiag!.setView!(v), view);
    if (view === "z+") await topViewStands(page);
    for (const zoom of [1, 4]) {
      if (zoom !== 1) await page.evaluate(z => window.__viewerDiag!.zoomBy!(z), zoom);
      const bs = await settledBoxes(page);
      const kinds = new Set(bs.map(b => b.kind));
      // every kind this scene shows, at EVERY zoom: a check of the plates
      // present is no check of a plate missing (Codex R657 LP-I05)
      for (const k of ["machineBounds", "programBounds", "workZero", "toolsetter", "toolChange"])
        expect(kinds.has(k), `${view} ×${zoom}: the ${k} label shows: ${JSON.stringify(bs.map(b => b.text))}`).toBe(true);
      for (const b of bs)
        expect(b.y1 - b.y0, `${view} ×${zoom}: "${b.text}" is a plate high`).toBeGreaterThan(LABEL_PLATE.heightPx - 1);
      for (const b of bs)
        expect(b.y1 - b.y0, `${view} ×${zoom}: "${b.text}" is a plate high`).toBeLessThan(LABEL_PLATE.heightPx + 1);
      expect(overlaps(bs), `${view} ×${zoom}: no two plates overlap`).toEqual([]);
      expect(onOrigin(bs), `${view} ×${zoom}: no axes label on its origin`).toEqual([]);
      if (zoom !== 1) await page.evaluate(z => window.__viewerDiag!.zoomBy!(1 / z), zoom);
    }
  }
});

// The plate as DRAWN: a pixel in its side room (no glyph there) is --panel at
// --overlay-alpha over the scene behind it, ±2 per channel — the same mix the
// contrast guard computes (contrast.spec), so the guard holds for the pixels.
// The scene behind is read at the SAME pixel with the plates hidden, over the
// machine model (Codex R657 LP-I06: over the empty ground — near --panel — an
// opaque plate passed): only pixels where neither the bare ground nor an
// opaque plate would be within ±2 of the mix count. Every label layer is on
// top here: a label behind the model is occluded by it, plate and text (the
// program box's is not on top by default).
test("the drawn plate is --panel at --overlay-alpha over the model, in a light and a dark theme", async ({ page, context }) => {
  test.setTimeout(90_000);
  await scene(page, context, 0);
  await page.evaluate(() => window.__viewerDiag!.setView!("iso"));
  const pixels = (png: Buffer, pts: { x: number; y: number }[]) => page.evaluate(async ({ png, pts }) => {
    const img = new Image();
    img.src = `data:image/png;base64,${png}`;
    await img.decode();
    const cv = document.createElement("canvas");
    cv.width = img.width; cv.height = img.height;
    const cx = cv.getContext("2d", { willReadFrequently: true })!;
    cx.drawImage(img, 0, 0);
    return pts.map(p => Array.from(cx.getImageData(p.x, p.y, 1, 1).data.slice(0, 3)));
  }, { png: png.toString("base64"), pts });
  for (const theme of ["light", "dark"] as const) {
    await settings(theme, { ...LAYERS, machine: true }, { workzero: true, toolsetter: true, toolChange: true, toolpathBounds: true, bounds: true });
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    // the light pass changes no theme: this scene's plates on top are the sign these settings landed (Fable LP-C03)
    await expect.poll(async () => {
      const ls = (await page.evaluate(() => window.__viewerDiag!.getLabels!()))!.labels
        .filter(l => ["programBounds", "workZero", "toolsetter", "toolChange"].includes(l.kind));
      return ls.length === 4 && ls.every(l => l.depthTest === false);
    }, { message: "the scene's labels on top" }).toBe(true);
    const want = await page.evaluate(() => {
      const css = getComputedStyle(document.documentElement);
      const cx = document.createElement("canvas").getContext("2d")!;
      cx.fillStyle = css.getPropertyValue("--panel").trim();
      const h = cx.fillStyle;
      return { plate: [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)), alpha: parseFloat(css.getPropertyValue("--overlay-alpha")) / 100 };
    });
    // the style reaches the labels with the theme's refresh
    await expect.poll(async () => (await page.evaluate(() => window.__viewerDiag!.getLabels!()))!.labels
      .every(l => l.plate === "#" + want.plate.map(v => v.toString(16).padStart(2, "0")).join(""))).toBe(true);
    const bs = await settledBoxes(page, true);
    // each plate's side rooms: 2 px in from its edge (the glyphs start at
    // padXPx 4), 3 px clear of its top and bottom (the rounded corners)
    const pts: { x: number; y: number }[] = [];
    for (const b of bs)
      for (let y = Math.ceil(b.y0) + 3; y <= Math.floor(b.y1) - 3; y += 2)
        pts.push({ x: Math.floor(b.x0) + 2, y }, { x: Math.ceil(b.x1) - 3, y });
    const withPlate = await pixels(await page.screenshot(), pts);
    let n = await draws(page);
    await page.evaluate(() => window.__viewerDiag!.setLabelPlatesShown!(false));
    await expect.poll(() => draws(page), { message: "drawn without the plates" }).toBeGreaterThan(n);
    await framesDrawn(page, 2);
    const ground = await pixels(await page.screenshot(), pts);
    n = await draws(page);
    await page.evaluate(() => window.__viewerDiag!.setLabelPlatesShown!(true));
    await expect.poll(() => draws(page), { message: "drawn with the plates again" }).toBeGreaterThan(n);
    const far = (a: number[], b: number[]) => a.some((v, i) => Math.abs(v - b[i]!) > 2);
    const probes = pts.map((p, i) => {
      const mix = want.plate.map((v, c) => v * want.alpha + ground[i]![c]! * (1 - want.alpha));
      return { p, ground: ground[i]!, drawn: withPlate[i]!, mix };
    }).filter(q => far(q.ground, q.mix) && far(want.plate, q.mix));
    console.log(`labels-pixel ${theme}: ${probes.length} of ${pts.length} pixels tell a plate from none and from an opaque one`);
    expect(probes.length, `${theme}: pixels over the model that tell the blend apart`).toBeGreaterThanOrEqual(4);
    const bad = probes.filter(q => far(q.drawn, q.mix));
    expect(bad.map(q => `${JSON.stringify(q.p)} ${JSON.stringify(q.drawn)} ≠ ${JSON.stringify(q.mix.map(Math.round))} over ${JSON.stringify(q.ground)}`),
      `${theme}: every such pixel is the mix`).toEqual([]);
  }
});

test("C = 180° from above: G54 and Program bounds start on one spot — a row apart", async ({ page, context }) => {
  test.setTimeout(90_000);
  await scene(page, context, 180);
  await page.evaluate(() => window.__viewerDiag!.setView!("z+"));
  await topViewStands(page);
  const pick = (bs: Box[], kind: string) => bs.find(b => b.kind === kind);
  const bs = await settledBoxes(page);
  const g54 = pick(bs, "workZero"), prog = pick(bs, "programBounds");
  expect(g54 && prog, `both labels show: ${JSON.stringify(bs)}`).toBeTruthy();
  // the zero's arrows lie level or below it on screen (X left, Y down, Z at the eye):
  // its label's own place is just over the origin — where the program's label
  // stands (rank 1, placed first) — so it stands exactly one row higher
  expect(Math.abs(g54!.origin!.y - 6 - LABEL_ROW_PX - g54!.y1), `G54 one row over its place: ${JSON.stringify({ g54, prog })}`).toBeLessThan(1.5);
  expect(overlaps([g54!, prog!]), "a row apart").toEqual([]);
  expect(onOrigin([g54!])).toEqual([]);
});

// The table's jitter where two arrow tips tie: at C = 45° from above the X
// and the Y tip stand level, well over the origin; ±0.001° swaps which one is
// higher. The label stands over the MAXIMUM of the tips' heights, never over
// a chosen tip — it does not move. A C change always draws (it moves the
// bounds planes' chain, F16 reason "chain"): the draw counter, and the plates
// read from that draw, are the signal that each status is shown.
test("C = 45° from above: the X and the Y tip swap with the table's jitter — the G54 label never moves", async ({ page, context }) => {
  test.setTimeout(90_000);
  await scene(page, context, 45);
  await page.evaluate(() => window.__viewerDiag!.setView!("z+"));
  await topViewStands(page);
  const g54Of = (bs: Box[]) => bs.find(b => b.kind === "workZero");
  const first = g54Of(await settledBoxes(page, true));
  expect(first?.tips, "the G54 label shows with its tips").toBeTruthy();
  const [tx, ty, tz] = first!.tips!;
  expect(Math.abs(tx! - ty!), `X and Y level at C = 45°: ${JSON.stringify(first!.tips)}`).toBeLessThan(0.01);
  // the cross is a few px long over the whole machine: X and Y over the origin, the Z tip at it
  expect(Math.min(tx!, ty!), `X and Y over the origin: ${JSON.stringify(first!.tips)}`).toBeGreaterThan(3);
  expect(Math.min(tx!, ty!), `X and Y far over the Z tip: ${JSON.stringify(first!.tips)}`).toBeGreaterThan(100 * Math.abs(tz!));
  const clip = { x: Math.round(first!.x0) + 2, y: Math.round(first!.y0) + 2,
    width: Math.round(first!.x1 - first!.x0) - 4, height: Math.round(first!.y1 - first!.y0) - 4 };
  const pics = new Set<string>(), highest = new Set<number>();
  let moved = 0;
  for (let k = 0; k < 8; k++) {
    const d = k % 2 ? 0.001 : -0.001, j = pose(45 + d);
    const n = await draws(page);
    await ctl({ op: "status_delta", data: { joint_pos: j, actual_position: j, position: j } });
    let now: Box | undefined;
    await expect.poll(async () => {
      if (await draws(page) <= n) return "not drawn";
      now = g54Of(await boxes(page, true));
      // C > 45° lifts X over Y (c_platter turns +Z)
      return now?.tips && (now.tips[0]! > now.tips[1]!) === d > 0 ? "posed" : JSON.stringify(now?.tips);
    }, { message: `jitter ${k} drawn` }).toBe("posed");
    highest.add(now!.tips![0]! > now!.tips![1]! ? 0 : 1);
    moved = Math.max(moved, Math.abs(now!.x0 - first!.x0), Math.abs(now!.y0 - first!.y0));
    pics.add((await page.screenshot({ clip })).toString("base64"));
  }
  console.log(`labels-c45: moved ${moved.toFixed(4)} px, ${pics.size} picture(s), highest tips ${[...highest]}`);
  expect([...highest].sort(), "the highest tip switched between X and Y").toEqual([0, 1]);
  expect(moved, "the G54 label never jumps with the jitter").toBeLessThan(1);
  expect(pics.size, "one picture of the label through the jitter").toBe(1);
});

// Work Zero off: the G54 label goes with its cross — text, plate and row — and
// stays gone through a rebuild of the scene (Codex R657 LP-I02: the label hung
// beside the cross and stayed, taking a row).
test("Work Zero off: the G54 label goes with its cross, also after a rebuild; on again it is back at its place", async ({ page, context }) => {
  test.setTimeout(90_000);
  await scene(page, context, 0);
  await page.evaluate(() => window.__viewerDiag!.setView!("iso"));
  const on = await settledBoxes(page);
  const g54 = on.find(b => b.kind === "workZero");
  expect(g54, "G54 shows with Work Zero on").toBeTruthy();
  const shown = async () => (await page.evaluate(() => window.__viewerDiag!.getLabels!()))!.labels
    .filter(l => l.kind === "workZero" && l.plateShown).length;
  await settings("light", { ...LAYERS, workzero: false });
  await expect.poll(async () => (await settledBoxes(page)).map(b => b.kind).includes("workZero"), { message: "G54 gone" }).toBe(false);
  const off = await settledBoxes(page);
  expect(off.length, `only G54 went: ${JSON.stringify(off.map(b => b.text))}`).toBe(on.length - 1);
  // no label takes its row: each stays, or one G54 had lifted comes back down
  for (const b of off) {
    const was = on.find(o => o.kind === b.kind)!;
    expect(b.y0 - was.y0, `${b.text}: never lifted when G54 goes`).toBeGreaterThan(-1);
    expect(Math.abs(b.x0 - was.x0), `${b.text}: stays on its anchor`).toBeLessThan(1);
  }
  // a rebuild of the scene makes the cross and its label anew — proven by the
  // rebuild's own stamp, never by a scene that looks the same (Codex R658 LP-I09)
  const before = await page.evaluate(() => window.__viewerDiag?.timestamp ?? 0);
  await init();
  await expect.poll(() => page.evaluate(() => (window.__viewerDiag?.ready && window.__viewerDiag.timestamp) || 0),
    { timeout: 20_000, message: "the scene was rebuilt" }).toBeGreaterThan(before);
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready ? window.__viewerDiag.getAppearance?.().parts.length ?? 0 : 0),
    { timeout: 20_000 }).toBe(machine.parts.length);
  await expect.poll(async () => {
    const l = await page.evaluate(() => window.__viewerDiag?.getLabels?.());
    return l && l.laidOut === l.total && l.labels.some(x => /^Program bounds · /.test(x.text)) ? "laid out" : JSON.stringify(l);
  }, { timeout: 20_000 }).toBe("laid out");
  // the rebuilt G54 label carries its text, laid out — only then is its absence the layer's (Fable LP-C06)
  await expect.poll(async () => {
    const l = (await page.evaluate(() => window.__viewerDiag!.getLabels!()))!;
    return l.laidOut === l.total && l.labels.some(x => x.kind === "workZero" && /^G54\b/.test(x.text));
  }, { message: "the rebuilt G54 label laid out" }).toBe(true);
  expect((await settledBoxes(page)).map(b => b.kind), "G54 stays gone through the rebuild").not.toContain("workZero");
  await settings("light");
  await expect.poll(async () => /^G54\b/.test((await settledBoxes(page)).find(b => b.kind === "workZero")?.text ?? ""), { message: "G54 back" }).toBe(true);
  const back = (await settledBoxes(page)).find(b => b.kind === "workZero")!;
  // the rebuild re-fits the view (the origin moves a few px): its place is
  // over its origin — centred on it, as high over its highest tip as before
  const over = (b: Box) => b.origin!.y - Math.max(0, ...b.tips!) - b.y1;
  expect(Math.abs((back.x0 + back.x1) / 2 - back.origin!.x), `centred on its origin: ${JSON.stringify(back)}`).toBeLessThan(0.5);
  expect(Math.abs(over(back) - over(g54!)), `back at its place: ${JSON.stringify({ back, g54 })}`).toBeLessThan(0.5);
  expect(await shown()).toBe(1);
});

// A new program's size: its label takes the new text in a frame that is drawn
// at once, while troika still holds the old layout. No draw may show a label
// with the layout of an older text (Codex R657 LP-I01: the old size stood at
// the new box until the layout landed) — counted in the draw itself.
test("a new program: its label is never drawn with the old size's layout", async ({ page, context }) => {
  test.setTimeout(90_000);
  await scene(page, context, 0);
  await page.evaluate(() => window.__viewerDiag!.setView!("iso"));
  expect((await settledBoxes(page)).find(b => b.kind === "programBounds")?.text).toBe("Program bounds · 120 × 80 × 30 mm");
  const before = await page.evaluate(() => window.__viewerDiag!.getDrawStats!());
  const next = program(50, 40, [0, -10, -20], "/labels2.ngc");
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: next.body }));
  await routeText(context, textOf(next.lines));
  await ctl({ op: "status_delta", data: { active_file: "/labels2.ngc" } });
  await publishFile("/labels2.ngc", 4712, null, { active_file: "/labels2.ngc" });
  await expect.poll(async () => (await settledBoxes(page)).find(b => b.kind === "programBounds")?.text ?? "", { timeout: 30_000 })
    .toBe("Program bounds · 50 × 40 × 20 mm");
  const after = await page.evaluate(() => window.__viewerDiag!.getDrawStats!());
  console.log(`labels-stale: ${after.draws - before.draws} draws, ${after.staleLabels - before.staleLabels} with an older layout`);
  expect(after.draws, "drawn through the change").toBeGreaterThan(before.draws);
  expect(after.staleLabels - before.staleLabels, "no draw showed a label with the layout of an older text").toBe(0);
});
