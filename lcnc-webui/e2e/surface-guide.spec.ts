import { test, expect, type Page } from "./test";
import { encode } from "@msgpack/msgpack";
import { ctl } from "./ctl";
import { PROFILES, VIEWPORTS, openLayout, settleLayout, type LayoutViewport } from "./layout-fixtures";
import { measureLayout, sidewaysOverflow } from "./layout-audit";
import { holdMouse, installHoldClock } from "./holdClock";

// The guided surface map (operator 2026-12-20 / 2026-12-26): five steps whose
// marks come from the machine, one picture each. A press opens a step and
// nothing else; the jobs and the compensation are the panel's own.

type Cmd = { cmd: string; req_id?: string; vars?: Record<string, number>; [k: string]: unknown };
const cmds = async (...names: string[]) => (((await ctl({ op: "lastCmds" })).cmds ?? []) as Cmd[]).filter(c => names.includes(c.cmd));
const MAP = { id: 77, at: Date.UTC(2026, 11, 25, 16, 5) / 1000, points: 25, fixture: 1, zero_z: -30, earlier: false };
const side = (page: Page) => page.locator(".sidePane");
const step = (page: Page, name: string) => side(page).getByRole("tab", { name });
const button = (page: Page, name: string) => side(page).getByRole("button", { name, exact: true });
const STEPS = ["1 Probe", "2 Zero", "3 Grid", "4 Scan", "5 Cut"];

async function open(page: Page, status: Record<string, unknown> = {}, probe: Record<string, unknown> = {}, map: unknown = null,
                    viewport: LayoutViewport = VIEWPORTS[0]!) {
  await openLayout(page, PROFILES[0]!, viewport);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { probe } } });
  await ctl({ op: "status_delta", data: { tool_number: 5, eoffset_enabled: false, g5x_index: 1, g5x_offset: [505, 510, -30, 0, 0, 0, 0, 0, 0],
                                          g92_offset: Array(9).fill(0), rotation_xy: 0, ...status }, envelope: { surface_map: map } });
  const area = side(page).getByRole("combobox", { name: "Side panel", exact: true });
  if (await area.count()) {
    await area.selectOption("probe");
    await side(page).getByRole("combobox", { name: "Probing procedure", exact: true }).selectOption("surface");
  } else {
    await side(page).getByRole("tab", { name: "Probing", exact: true }).click();
    await side(page).getByRole("tab", { name: "Surface", exact: true }).click();
  }
  await expect(step(page, "1 Probe")).toBeVisible();
  await ctl({ op: "clearCmds" });
}
const chosen = (page: Page) => side(page).getByRole("tablist", { name: "Surface map steps" }).locator('[aria-selected="true"]');

test("opens where the work stands: another tool, the probe, a map", async ({ page }) => {
  await open(page);
  await expect(chosen(page)).toContainText("1 Probe");
  await expect(side(page).getByRole("img", { name: "Change T5 for the probe T99" })).toBeVisible();
  const again = async (data: Record<string, unknown>, map: unknown) => {
    await side(page).getByRole("tab", { name: "Outside", exact: true }).click();
    await ctl({ op: "status_delta", data, envelope: { surface_map: map } });
    await side(page).getByRole("tab", { name: "Surface", exact: true }).click();
  };
  await again({ tool_number: 99 }, null);
  await expect(chosen(page)).toContainText("2 Zero");
  await expect(step(page, "1 Probe").getByRole("img", { name: "done" })).toBeVisible();
  await again({ tool_number: 5 }, MAP);
  await expect(chosen(page)).toContainText("5 Cut");
  await expect(step(page, "4 Scan").getByRole("img", { name: "done" })).toBeVisible();
  await expect(step(page, "5 Cut").getByRole("img", { name: "needs attention" }), "a cutter over a scanned part, the compensation off").toBeVisible();
});

test("a press opens a step and sends nothing; the focus stays in the view", async ({ page }) => {
  await open(page, { tool_number: 99 });
  await expect(chosen(page)).toContainText("2 Zero");
  await button(page, "Keep Zero").focus();
  await page.keyboard.press("Enter");
  await expect(chosen(page)).toContainText("3 Grid");
  await expect(step(page, "3 Grid"), "the pressed button is gone: the step row has the focus").toBeFocused();
  // the row's arrows move among the steps — and jog nothing
  await page.keyboard.press("ArrowRight");
  await expect(step(page, "4 Scan")).toBeFocused();
  await expect(chosen(page), "manual activation").toContainText("3 Grid");
  await button(page, "Next").click();
  await expect(chosen(page)).toContainText("4 Scan");
  await step(page, "5 Cut").click();
  await button(page, "Choose Tool").click();
  await expect(side(page).getByRole("tab", { name: "Tools", exact: true })).toHaveAttribute("aria-selected", "true");
  expect(await cmds("jog_cont", "jog_incr", "jog_stop", "mdi", "probe_run", "surface_scan_run", "tool_change", "set_params", "save_settings", "set_compensation")).toEqual([]);
});

test("Keep Zero holds for that zero alone; a map can be used without the probe's steps", async ({ page }) => {
  await open(page, { tool_number: 99 }, {}, MAP);
  const kept = step(page, "2 Zero").getByRole("img", { name: "done" });
  await expect(kept, "a scan proves no zero").toHaveCount(0);
  await step(page, "2 Zero").click();
  await button(page, "Keep Zero").click();
  await expect(kept).toBeVisible();
  await side(page).getByRole("tab", { name: "Outside", exact: true }).click();
  await side(page).getByRole("tab", { name: "Surface", exact: true }).click();
  await expect(kept, "the view came back").toBeVisible();
  await ctl({ op: "status_delta", data: { g5x_offset: [505.01, 510, -30, 0, 0, 0, 0, 0, 0] } });
  await expect(kept, "X moved: another zero").toHaveCount(0);
  await step(page, "1 Probe").click();
  await button(page, "Use the Map").click();
  await expect(chosen(page)).toContainText("5 Cut");
});

test("Probe and Cut show the input and the length the tool really has", async ({ page }) => {
  await open(page, { tool_number: 99, probe_input: false }, {}, MAP);
  await step(page, "1 Probe").click();
  const touched = side(page).locator(".picture").getByText("Touched", { exact: true });
  await expect(touched).toHaveCount(0);
  await ctl({ op: "status_delta", data: { probe_input: true } });
  await expect(touched).toBeVisible();
  await step(page, "5 Cut").click();
  await ctl({ op: "status_delta", data: { tool_number: 5, tool_length: 0 } });
  await expect(side(page).getByText("No length", { exact: true })).toBeVisible();
  await expect(button(page, "Measure Tool"), "no length: measuring comes first").toHaveClass(/primary/);
  await expect(button(page, "Choose Tool"), "it is chosen").toHaveCount(0);
  await expect(button(page, "Enable")).not.toHaveClass(/primary/);
  // switched on all the same: neither a tick nor a green way to the program
  const mark = (name: string) => step(page, "5 Cut").getByRole("img", { name });
  await ctl({ op: "status_delta", data: { eoffset_enabled: true } });
  await expect(mark("needs attention")).toBeVisible();
  await expect(button(page, "Measure Tool")).toHaveClass(/primary/);
  await expect(button(page, "Open Program")).not.toHaveClass(/primary/);
  await ctl({ op: "status_delta", data: { tool_length: 50 } });
  await expect(mark("done")).toBeVisible();
  await expect(button(page, "Measure Tool")).toHaveCount(0);
  await expect(button(page, "Open Program")).toHaveClass(/primary/);
  await ctl({ op: "status_delta", data: { eoffset_enabled: false } });
  await expect(button(page, "Enable")).toHaveClass(/primary/);
  await expect(button(page, "Choose Tool")).not.toHaveClass(/primary/);
});

test("Measure Tool is the tool table's job, a hold; a machine without a toolsetter is not asked for a length", async ({ page }) => {
  await installHoldClock(page);
  await open(page, { tool_number: 5, tool_length: 0 }, {}, MAP);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { probe: {}, toolsetter: { touchX: 0, touchY: 0, touchZ: -300, fastFeed: 200, slowFeed: 0, traverseFeed: 500, maxZTravel: 180, retractDist: 2, spindleZeroHeight: 180 } } } });
  await ctl({ op: "clearCmds" });
  await expect(button(page, "Measure Tool")).toBeEnabled();
  await button(page, "Measure Tool").click();
  expect(await cmds("tool_measure"), "a tap starts nothing").toEqual([]);
  const at = (await button(page, "Measure Tool").boundingBox())!;
  await page.mouse.move(at.x + at.width / 2, at.y + at.height / 2);
  await holdMouse(page, 700);
  await expect.poll(() => cmds("tool_measure")).toEqual([expect.objectContaining({ cmd: "tool_measure", tool: 5 })]);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { probe: {}, features: { toolsetter: false } } } });
  await expect(button(page, "Measure Tool")).toHaveCount(0);
  await expect(button(page, "Choose Tool")).toHaveClass(/primary/);
});

test("the map's heights are said at the step and in the dialog that moves Z", async ({ page }) => {
  const pts = Array.from({ length: 25 }, (_, i) => [i % 5, Math.floor(i / 5), i === 7 ? 0.38 : i === 9 ? -0.12 : 0]);
  await page.context().route(/\/surface_points\?/, r => r.fulfill({ body: Buffer.from(encode(pts)) }));
  await open(page, { tool_number: 5, tool_length: 50 }, {}, MAP);
  const dialog = page.getByRole("dialog", { name: "Enable surface compensation?" });
  await button(page, "Enable").click();
  await expect(dialog, "nothing read yet: no numbers").toContainText("Z axis will move based on the surface compensation map.");
  await ctl({ op: "raw", frame: { type: "surface_points_ready", version: 9 } });
  await expect(dialog).toContainText("Z axis moves now, by −0.120 to +0.380 mm.");
  await expect(side(page).getByText("Z −0.120 … +0.380")).toBeVisible();
  await ctl({ op: "status_delta", data: {}, envelope: { surface_map: { ...MAP, id: 78 } } });
  await expect(dialog, "the points are another map's now").not.toContainText("+0.380");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
});

test("Zero: the corner is probed with Auto Zero for this job alone — and only with the probe in the spindle", async ({ page }) => {
  await installHoldClock(page);
  await open(page, {}, { autoZero: false, wcoRotation: 1 });
  await step(page, "2 Zero").click();
  await expect(side(page).getByText("X 505.000")).toBeVisible();
  await expect(button(page, "Probe Corner"), "T5 is in the spindle").toBeDisabled();
  await ctl({ op: "status_delta", data: { tool_number: 99 } });
  const press = async (name: string) => {
    const b = button(page, name);
    await expect(b).toBeEnabled();
    const box = (await b.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await holdMouse(page, 700);
  };
  await press("Probe Corner");
  await expect.poll(async () => (await cmds("probe_run")).length).toBe(1);
  const [job] = await cmds("probe_run");
  expect(job!.routine).toBe("probe_front_left_top_corner");
  expect([job!.vars!["3030"], job!.vars!["3031"]], "sets the zero, turns nothing").toEqual([0, 0]);
  expect(await cmds("save_settings"), "the switch of the other procedures is not touched").toEqual([]);
  await side(page).getByRole("tab", { name: "Outside", exact: true }).click();
  await expect(side(page).getByRole("checkbox", { name: "Auto Zero" })).not.toBeChecked();
});

test("Grid: a dragged corner is saved once at the release; a cancelled press changes nothing", async ({ page }) => {
  await open(page, { tool_number: 99 }, { scanX0: 10, scanX1: 50, scanY0: 10, scanY1: 40, scanXProbes: 5, scanYProbes: 4 });
  await step(page, "3 Grid").click();
  const field = (n: string) => side(page).getByLabel(n, { exact: true });
  const knob = side(page).locator('[data-corner="x1y1"]');
  await expect(side(page).locator(".gridPicture .point")).toHaveCount(20);
  const at = async () => { const b = (await knob.boundingBox())!; return [b.x + b.width / 2, b.y + b.height / 2] as const; };
  const [x, y] = await at();
  // cancelled by the system: the frame stands where it was
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 60, y + 40, { steps: 4 });
  await expect.poll(async () => (await at())[0]).toBeLessThan(x - 40);
  await knob.dispatchEvent("pointercancel", { pointerId: 1 });
  await expect.poll(async () => Math.round((await at())[0])).toBe(Math.round(x));
  await page.mouse.up();
  expect(await cmds("save_settings", "set_params")).toEqual([]);
  // dragged and released
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 60, y + 40, { steps: 6 });
  expect(await cmds("save_settings"), "nothing while it moves").toEqual([]);
  await page.mouse.up();
  await expect.poll(async () => Number(await field("X Max").inputValue())).toBeLessThan(50);
  const [x1, y1] = [Number(await field("X Max").inputValue()), Number(await field("Y Max").inputValue())];
  expect([x1 % 1, y1 % 1], "whole millimetres").toEqual([0, 0]);
  expect(y1).toBeLessThan(40);
  await expect(field("X Min")).toHaveValue("10");
  await expect.poll(async () => (await cmds("save_settings")).length).toBe(1);
  expect(((await cmds("save_settings"))[0]!.data as Record<string, number>)).toMatchObject({ scanX0: 10, scanX1: x1, scanY0: 10, scanY1: y1 });
  await page.waitForTimeout(400);   // no second save and no second write can follow
  expect((await cmds("save_settings")).length).toBe(1);
  expect((await cmds("set_params")).length).toBeLessThanOrEqual(1);
});

test("Grid: Fit to Program frames the loaded program's cuts; without one it says why", async ({ page }) => {
  await open(page, { tool_number: 99, g5x_offset: Array(9).fill(0) });
  await step(page, "3 Grid").click();
  await ctl({ op: "loadGcode" });
  await expect(side(page).locator(".gridPicture").getByText("Program", { exact: true })).toBeVisible();
  await expect(button(page, "Fit to Program"), "the program runs out of the grid: this comes first").toHaveClass(/primary/);
  await expect(button(page, "Next")).not.toHaveClass(/primary/);
  await button(page, "Fit to Program").click();
  await expect(button(page, "Next")).toHaveClass(/primary/);
  await expect(step(page, "3 Grid").getByRole("img", { name: "done" })).toBeVisible();
  for (const [n, v] of [["X Min", "0"], ["X Max", "100"], ["Y Min", "0"], ["Y Max", "101"]] as const)
    await expect(side(page).getByLabel(n, { exact: true }), n).toHaveValue(v);
  await ctl({ op: "raw", frame: { type: "viewer_gcode", data: null } });
  await expect(button(page, "Fit to Program")).toBeDisabled();
});

test("a program that runs past the map is said on the step row, whichever step is open", async ({ page }) => {
  const SMALL = { scanX0: 0, scanX1: 20, scanY0: 0, scanY1: 20 };
  await open(page, { tool_number: 5, g5x_offset: Array(9).fill(0) }, SMALL, MAP);
  const grid = (mark: string) => step(page, "3 Grid").getByRole("img", { name: mark });
  await expect(chosen(page)).toContainText("5 Cut");
  await expect(grid("done"), "no program: the map stands for itself").toBeVisible();
  await ctl({ op: "loadGcode" });
  await expect(grid("needs attention"), "the Grid step was never opened").toBeVisible();
  await expect(chosen(page), "no step changes by itself").toContainText("5 Cut");
  // … and opened anew the guide begins there
  await side(page).getByRole("tab", { name: "Outside", exact: true }).click();
  await side(page).getByRole("tab", { name: "Surface", exact: true }).click();
  await expect(chosen(page)).toContainText("3 Grid");
});

test("a grid that makes no scan says so and goes no further", async ({ page }) => {
  await open(page, { tool_number: 99 }, { scanX0: 50, scanX1: 10 });
  await step(page, "3 Grid").click();
  await expect(side(page).getByText("X Max must be above X Min", { exact: true })).toBeVisible();
  await expect(button(page, "Next")).toBeDisabled();
  await expect(step(page, "3 Grid").getByRole("img", { name: "needs attention" })).toBeVisible();
  await step(page, "4 Scan").click();
  await expect(button(page, "Start Scan")).toBeDisabled();
});

test("Scan: a search that ends above the zero is said beside its fields", async ({ page }) => {
  await open(page, { tool_number: 99 }, { scanSafeZ: 15, scanDepthZ: 10 });
  await step(page, "4 Scan").click();
  const note = side(page).getByText("Probe Depth ends above Z 0 — make it larger", { exact: true });
  await expect(note).toBeVisible();
  await expect(side(page).locator(".picture").getByText("Z 5", { exact: true }), "where the search ends").toBeVisible();
  await expect(side(page).getByRole("img", { name: "The probe crosses at Safe Z 15 and searches 10 down" })).toBeVisible();
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { probe: { scanSafeZ: 15, scanDepthZ: 25 } } } });
  await expect(note).toHaveCount(0);
  await expect(side(page).locator(".picture").getByText("Z −10", { exact: true })).toBeVisible();
});

const RUN = { n: "g.1", v: 1, state: "running", grid: [10, 50, 10, 40, 5, 4], done: 6, missed: 0, left_s: null, why: null };
const HITS = [[0, 0, 0.44], [1, 0, 3.09], [2, 0, 4.5], [3, 0, 4.69], [4, 0, 3.64], [4, 1, 5.01]];

test("a scan as it runs: its points, how long, the missed ones — and an old map makes a stopped one no good one", async ({ page }) => {
  let body: Record<string, unknown> = { n: "g.1", v: 1, hits: HITS, missed: [] };
  let fails = false;
  const asked: string[] = [];
  await page.route(/\/surface_scan\?/, r => {
    asked.push(new URL(r.request().url()).search);
    return fails ? r.fulfill({ status: 500, json: { detail: "no" } }) : r.fulfill({ json: body });
  });
  await open(page, { tool_number: 99 }, { scanX0: 10, scanX1: 50, scanY0: 10, scanY1: 40, scanXProbes: 5, scanYProbes: 4 }, MAP);
  const frame = (over: Record<string, unknown>) => ctl({ op: "status_delta", data: {}, envelope: { surface_map: MAP, surface_scan: { ...RUN, ...over } } });
  await frame({});
  await step(page, "4 Scan").click();
  const picture = side(page).getByRole("img", { name: "The scan seen from above" });
  await expect(picture.locator(".touched")).toHaveCount(6);
  await expect(picture.getByText("5.01", { exact: true })).toBeVisible();
  await expect(picture.locator(".nextPoint")).toHaveCount(1);
  await expect(side(page).getByText("6 of 20", { exact: true })).toBeVisible();
  await expect(step(page, "4 Scan").getByRole("img"), "the map there is an older one's").toHaveCount(0);
  await expect(button(page, "Next")).toHaveCount(0);

  // the next points cannot be read: said, and asked for again
  fails = true;
  await frame({ v: 2, done: 7, missed: 1, left_s: 130 });
  await expect(side(page).getByText("about 2 min left", { exact: true })).toBeVisible();
  await expect(side(page).getByText("1 touched nothing", { exact: true })).toBeVisible();
  await expect(side(page).getByText("Scan points not read:")).toBeVisible();
  await expect(picture.locator(".touched"), "what was read stands").toHaveCount(6);
  fails = false;
  body = { n: "g.1", v: 2, hits: [...HITS, [3, 1, 6.05]], missed: [[2, 1]] };
  await expect(picture.locator(".missedPoint")).toHaveCount(1);
  await expect(side(page).getByText("Scan points not read:")).toHaveCount(0);
  expect(asked.at(-1)).toBe("?n=g.1&v=2");

  await frame({ v: 2, done: 7, missed: 1, state: "stopped", why: "1 of 20 points touched nothing — map unchanged" });
  await expect(side(page).getByText("1 point touched nothing — beside the part, or lower than the depth", { exact: true })).toBeVisible();
  for (const s of ["3 Grid", "4 Scan"]) await expect(step(page, s).getByRole("img", { name: "needs attention" }), s).toBeVisible();
  await expect(picture.locator(".nextPoint")).toHaveCount(0);
  await expect(button(page, "Next")).toHaveCount(0);
  // heights for another scan: their picture; another grid: nothing of this scan
  const heights = side(page).getByRole("img", { name: /^The probe crosses at Safe Z/ });
  await expect(heights).toHaveCount(0);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { probe: { scanX0: 5, scanX1: 50, scanY0: 10, scanY1: 40, scanXProbes: 5, scanYProbes: 4 } } } });
  await expect(heights).toBeVisible();
  await expect(step(page, "4 Scan").getByRole("img", { name: "done" })).toBeVisible();
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { probe: { scanX0: 10, scanX1: 50, scanY0: 10, scanY1: 40, scanXProbes: 5, scanYProbes: 4 } } } });
  await expect(picture).toBeVisible();
  await expect(button(page, "Change Grid")).toHaveClass(/primary/);
  await expect(button(page, "Start Scan"), "the same grid would miss again").not.toHaveClass(/primary/);
  await button(page, "Change Grid").click();
  await expect(chosen(page)).toContainText("3 Grid");
  await expect(button(page, "Next"), "nothing changed yet").not.toHaveClass(/primary/);
  // where it missed stays in the picture while the grid is changed — not for another zero
  const crosses = side(page).locator(".gridPicture .missedPoint");
  await expect(crosses).toHaveCount(1);
  const xMax = (v: number) => ctl({ op: "raw", frame: { type: "settings_init", settings: { probe: { scanX0: 10, scanX1: v, scanY0: 10, scanY1: 40, scanXProbes: 5, scanYProbes: 4 } } } });
  await xMax(40);
  await expect(side(page).getByLabel("X Max", { exact: true })).toHaveValue("40");
  await expect(button(page, "Next")).toHaveClass(/primary/);
  await expect(crosses).toHaveCount(1);
  await ctl({ op: "status_delta", data: { g5x_offset: [505, 511, -30, 0, 0, 0, 0, 0, 0] } });
  await expect(crosses).toHaveCount(0);
  await ctl({ op: "status_delta", data: { g5x_offset: [505, 510, -30, 0, 0, 0, 0, 0, 0] } });
  await xMax(50);
  await expect(crosses).toHaveCount(1);
  // … nor when the zero was moved while another procedure was shown
  const zero = (y: number) => ctl({ op: "status_delta", data: { g5x_offset: [505, y, -30, 0, 0, 0, 0, 0, 0] } });
  for (const [y, n] of [[511, 0], [510, 1]] as const) {
    await side(page).getByRole("tab", { name: "Outside", exact: true }).click();
    await expect(side(page).locator(".surfaceGuide")).toHaveCount(0);
    await zero(y);
    await side(page).getByRole("tab", { name: "Surface", exact: true }).click();
    await step(page, "4 Scan").click();
    await expect(picture.locator(".missedPoint"), "the scan's own picture has them in any zero").toHaveCount(1);
    await step(page, "3 Grid").click();
    await expect(crosses, `Y zero ${y}`).toHaveCount(n);
  }
  // it made the map
  await frame({ n: "g.2", v: 0, state: "done", done: 20 });
  await expect(step(page, "4 Scan").getByRole("img", { name: "done" })).toBeVisible();
  await step(page, "4 Scan").click();
  await expect(button(page, "Next")).toBeVisible();
});

// Every step in every density: nothing runs out of the pane, no control lies
// on another, the picture keeps one height, and what to do next is on screen
// before anything is scrolled; on the machine's own panel all of a step is.
for (const vp of VIEWPORTS) {
  test(`${vp.name}: every step fits the pane`, async ({ page }, info) => {
    await open(page, { tool_number: 99 }, { scanX0: 13, scanX1: 77, scanY0: 8, scanY1: 72, scanSafeZ: 15, scanDepthZ: 25 }, MAP, vp);
    const heights: number[] = [];
    for (const name of STEPS) {
      await step(page, name).click();
      await settleLayout(page);
      expect(await sidewaysOverflow(side(page)), name).toEqual([]);
      const snap = await measureLayout(side(page), name);
      expect(snap.issues, name).toEqual([]);
      await side(page).locator(".probePanel").evaluate(e => { e.scrollTop = e.scrollHeight; });
      expect((await measureLayout(side(page), name)).issues, `${name}, scrolled to its end`).toEqual([]);
      await side(page).locator(".probePanel").evaluate(e => { e.scrollTop = 0; });
      const acts = await side(page).locator(".acts").evaluate(e => {
        const r = e.getBoundingClientRect(), p = e.closest(".probePanel")!, q = p.getBoundingClientRect();
        return { inside: r.top >= q.top && r.bottom <= q.bottom + 0.5, over: p.scrollHeight - p.clientHeight, at: p.scrollTop };
      });
      expect(acts, name).toMatchObject({ inside: true, at: 0 });
      if (vp.name === "touch-fullhd") expect(acts.over, `${name}: all of it without scrolling`).toBe(0);
      heights.push(await side(page).locator(".picture").evaluate(e => Math.round(e.getBoundingClientRect().height)));
      await info.attach(`${vp.name}-${name}.png`, { body: await side(page).screenshot(), contentType: "image/png" });
    }
    // … Cut at its fullest: on, with a cutter that has no length
    await ctl({ op: "status_delta", data: { tool_number: 5, tool_length: 0, eoffset_enabled: true, eoffset_z: -0.1234 } });
    await expect(button(page, "Measure Tool")).toBeVisible();
    await settleLayout(page);
    expect(await sidewaysOverflow(side(page)), "on, unmeasured").toEqual([]);
    expect((await measureLayout(side(page), "on, unmeasured")).issues, "on, unmeasured").toEqual([]);
    await info.attach(`${vp.name}-unmeasured.png`, { body: await side(page).screenshot(), contentType: "image/png" });
    await ctl({ op: "status_delta", data: { tool_number: 99, eoffset_enabled: false } });
    // … and Scan at its fullest: stopped, with missed points
    await page.route(/\/surface_scan\?/, r => r.fulfill({ json: { n: "f.1", v: 1, hits: HITS, missed: [[3, 3], [4, 3], [4, 2]] } }));
    await ctl({ op: "status_delta", data: {}, envelope: { surface_map: MAP, surface_scan: { ...RUN, n: "f.1", grid: [13, 77, 8, 72, 5, 5], missed: 3, state: "stopped" } } });
    await step(page, "4 Scan").click();
    await expect(side(page).locator(".missedPoint")).toHaveCount(3);
    await settleLayout(page);
    expect(await sidewaysOverflow(side(page)), "stopped").toEqual([]);
    expect((await measureLayout(side(page), "stopped")).issues, "stopped").toEqual([]);
    heights.push(await side(page).locator(".picture").evaluate(e => Math.round(e.getBoundingClientRect().height)));
    await info.attach(`${vp.name}-stopped.png`, { body: await side(page).screenshot(), contentType: "image/png" });
    expect(new Set(heights).size, `${heights}`).toBe(1);
  });
}
