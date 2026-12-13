// The 3D labels as drawn (plate labels, operator 2026-12-13): every label is
// ONE height on screen at every zoom, an axes label never stands on its own
// origin, no two plates overlap — the placement covers every label, not only
// the pins' (the top view put "G54" on "Program bounds", renders 13.12.) —
// and an axes label's place is continuous: the table's jitter at C = 180°
// (two arrow tips level on screen) never moves it (Fable LP-F03).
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
function program() {
  const feed: number[][] = [], lines: number[] = [];
  let line = 3;
  for (const z of [0, -10, -20, -30])
    for (const p of [[0, 0], [120, 0], [120, 80], [0, 80], [0, 0]]) { feed.push([p[0]!, p[1]!, z]); lines.push(line++); }
  return {
    lines: line,
    body: Buffer.from(encode({ file: "/labels.ngc", preview_schema: 11, feed, feed_lines: lines,
      feed_outside: new Uint8Array(feed.length), rapid: [], rapid_outside: new Uint8Array(0), violations: [], violations_total: 0,
      wcs_basis: { g5x: Z9, g92: Z9, rotation: 0 }, wcs_basis_index: 1, wcs_used: [1] })),
  };
}

const pose = (c: number, y = 0) => [0, y, -100, 0, c];

async function scene(page: Page, context: BrowserContext, c: number) {
  const prog = program();
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  await context.route(/\/g30(\?|$)/, r => r.fulfill({ json: { ok: true, values: { X: -150, Y: 60, Z: -40, A: 0, C: 0 }, mtime_ms: 1, units: "mm" } }));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: prog.body }));
  await routeText(context, Array.from({ length: prog.lines + 1 }, (_, i) => i === 0 ? "(labels)" : `G1 X${i}`).join("\n") + "\n");
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "setViewerInit", data: { units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"],
    parts: machine.parts, groups: machine.groups, kinematics: machine.kinematics,
    workGroup: machine.workGroup, toolGroup: machine.toolGroup } });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready ? window.__viewerDiag.getAppearance?.().parts.length ?? 0 : 0),
    { timeout: 20_000 }).toBe(machine.parts.length);
  await ctl({ op: "status_delta", data: { joint_pos: pose(c), actual_position: pose(c), position: pose(c),
    g5x_index: 1, g5x_offset: Z9, g92_offset: Z9, tool_offset: Z9, rotation_xy: 0, interp_state: 1 } });
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { toolsetter: SET_UP, display: { theme: "light" },
    viewer: { machineEdges: false, layers: LAYERS } } } });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await ctl({ op: "status_delta", data: { active_file: "/labels.ngc" } });
  await publishFile("/labels.ngc", 4711, null, { active_file: "/labels.ngc" });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.getPathBox?.() ?? null), { timeout: 30_000 }).not.toBeNull();
  await expect.poll(async () => {
    const l = await page.evaluate(() => window.__viewerDiag?.getLabels?.());
    return l && l.laidOut === l.total && l.labels.some(x => /^Program bounds · /.test(x.text)) ? "laid out" : JSON.stringify(l);
  }, { timeout: 20_000 }).toBe("laid out");
}

type Box = { kind: string; text: string; x0: number; y0: number; x1: number; y1: number; origin: { x: number; y: number } | null };
const boxes = async (page: Page): Promise<Box[]> => {
  await framesDrawn(page, 2);
  return (await page.evaluate(() => window.__viewerDiag!.getLabelBoxes!()))!;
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
  for (const view of ["iso", "z+"] as const) {
    await page.evaluate(v => window.__viewerDiag!.setView!(v), view);
    if (view === "z+") await topViewStands(page);
    for (const zoom of [1, 4]) {
      if (zoom !== 1) await page.evaluate(z => window.__viewerDiag!.zoomBy!(z), zoom);
      const bs = await boxes(page);
      const kinds = new Set(bs.map(b => b.kind));
      for (const k of ["programBounds", "workZero", "toolsetter", "toolChange"])
        if (zoom === 1) expect(kinds.has(k), `${view}: the ${k} label shows: ${JSON.stringify(bs.map(b => b.text))}`).toBe(true);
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
test("the drawn plate is --panel at --overlay-alpha over the scene, in a light and a dark theme", async ({ page, context }) => {
  test.setTimeout(90_000);
  await scene(page, context, 0);
  await page.evaluate(() => window.__viewerDiag!.setView!("iso"));
  for (const theme of ["light", "dark"] as const) {
    await ctl({ op: "raw", frame: { type: "settings_changed", settings: { toolsetter: SET_UP, display: { theme },
      viewer: { machineEdges: false, layers: LAYERS } } } });
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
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
    const b = (await boxes(page)).find(x => x.kind === "toolChange")!;
    expect(b, "the G30 label shows").toBeTruthy();
    const y = (b.y0 + b.y1) / 2;
    const shot = await page.screenshot();
    const [px] = await page.evaluate(async ({ png, pts }) => {
      const img = new Image();
      img.src = `data:image/png;base64,${png}`;
      await img.decode();
      const cv = document.createElement("canvas");
      cv.width = img.width; cv.height = img.height;
      const cx = cv.getContext("2d", { willReadFrequently: true })!;
      cx.drawImage(img, 0, 0);
      return [pts.map(p => Array.from(cx.getImageData(Math.floor(p.x), Math.floor(p.y), 1, 1).data.slice(0, 3)))];
    }, { png: shot.toString("base64"), pts: [{ x: b.x0 - 6, y }, { x: b.x1 + 6, y }, { x: b.x0 + 2, y }] });
    const [left, right, inside] = px!;
    // a uniform ground on both sides: the scene behind the plate is known
    expect(left!.map((v, i) => Math.abs(v - right![i]!)).every(d => d <= 2), `${theme}: one ground beside the plate ${JSON.stringify(px)}`).toBe(true);
    const mix = want.plate.map((p, i) => p * want.alpha + left![i]! * (1 - want.alpha));
    expect(inside!.map((v, i) => Math.abs(v - mix[i]!)).every(d => d <= 2),
      `${theme}: the plate's pixel ${JSON.stringify(inside)} is the mix ${JSON.stringify(mix.map(Math.round))}`).toBe(true);
  }
});

test("C = 180° from above: G54 and Program bounds start on one spot — a row apart, and the table's jitter never moves them", async ({ page, context }) => {
  test.setTimeout(90_000);
  await scene(page, context, 180);
  await page.evaluate(() => window.__viewerDiag!.setView!("z+"));
  await topViewStands(page);
  const pick = (bs: Box[], kind: string) => bs.find(b => b.kind === kind);
  const bs = await boxes(page);
  const g54 = pick(bs, "workZero"), prog = pick(bs, "programBounds");
  expect(g54 && prog, `both labels show: ${JSON.stringify(bs)}`).toBeTruthy();
  // the zero's arrows lie level or below it on screen (X left, Y down, Z at the eye):
  // its label's own place is just over the origin — where the program's label
  // stands (rank 1, placed first) — so it stands exactly one row higher
  expect(Math.abs(g54!.origin!.y - 6 - LABEL_ROW_PX - g54!.y1), `G54 one row over its place: ${JSON.stringify({ g54, prog })}`).toBeLessThan(1.5);
  expect(overlaps([g54!, prog!]), "a row apart").toEqual([]);
  expect(onOrigin([g54!])).toEqual([]);
  // the table's jitter: two arrow tips swap which one is higher — the label
  // stays where it is (a maximum of the tips' heights, never which tip). Y
  // jitters with C (the table rides Y — X moves the head): the origin's own
  // sub-pixel step is the signal that each status is posed (a sub-pixel pose
  // is prepared, never drawn — F16 — so the labels' matrices are compared).
  // A frame drawn for anything else would show the pose prepared here.
  const clip = { x: Math.round(g54!.x0) + 2, y: Math.round(g54!.y0) + 2,
    width: Math.round(g54!.x1 - g54!.x0) - 4, height: Math.round(g54!.y1 - g54!.y0) - 4 };
  const pics = new Set<string>();
  let moved = 0, lastY = g54!.origin!.y;
  for (let k = 0; k < 8; k++) {
    const d = k % 2 ? 0.001 : -0.001, j = pose(180 + d, d);
    await ctl({ op: "status_delta", data: { joint_pos: j, actual_position: j, position: j } });
    let now: Box | undefined;
    await expect.poll(async () => {
      now = pick(await boxes(page), "workZero");
      return !!now?.origin && now.origin.y !== lastY;
    }, { message: `jitter ${k} drawn` }).toBe(true);
    lastY = now!.origin!.y;
    moved = Math.max(moved, Math.abs(now!.x0 - g54!.x0), Math.abs(now!.y0 - g54!.y0));
    pics.add((await page.screenshot({ clip })).toString("base64"));
  }
  console.log(`labels-c180: moved ${moved.toFixed(3)} px, ${pics.size} picture(s)`);
  expect(moved, "the G54 label never jumps with the jitter").toBeLessThan(1);
  expect(pics.size, "one picture of the label through the jitter").toBe(1);
});
