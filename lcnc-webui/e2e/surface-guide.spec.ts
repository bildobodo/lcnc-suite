import { test, expect, type Page } from "./test";
import { encode } from "@msgpack/msgpack";
import { ctl } from "./ctl";
import { fulfillPreview } from "./programFixture";
import { PROFILES, VIEWPORTS, openLayout, settleLayout, type LayoutViewport } from "./layout-fixtures";
import { measureLayout, sidewaysOverflow } from "./layout-audit";
import { holdMouse, installHoldClock, onPageClock } from "./holdClock";

// The guided surface map (operator 2026-12-20 / 2026-12-26): five steps whose
// marks come from the machine, one picture each. A press opens a step and
// nothing else; the jobs and the compensation are the panel's own.

type Cmd = { cmd: string; req_id?: string; vars?: Record<string, number>; [k: string]: unknown };
const cmds = async (...names: string[]) => (((await ctl({ op: "lastCmds" })).cmds ?? []) as Cmd[]).filter(c => names.includes(c.cmd));
const MAP = { id: 77, at: Date.UTC(2026, 11, 25, 16, 5) / 1000, points: 25, fixture: 1, zero_z: -30, z: [-0.12, 0.38],
              corners: [[518, 518], [582, 518], [582, 582], [518, 582]], earlier: false };
const side = (page: Page) => page.locator(".sidePane");
const step = (page: Page, name: string) => side(page).getByRole("tab", { name });
const button = (page: Page, name: string) => side(page).getByRole("button", { name, exact: true });
const STEPS = ["1 Probe", "2 Zero", "3 Grid", "4 Scan", "5 Cut"];

async function open(page: Page, status: Record<string, unknown> = {}, probe: Record<string, unknown> = {}, map: unknown = null,
                    viewport: LayoutViewport = VIEWPORTS[0]!) {
  await openLayout(page, PROFILES[0]!, viewport);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { probe } } });
  await ctl({ op: "status_delta", data: { active_file: "", program_id: null, tool_number: 5, eoffset_enabled: false, g5x_index: 1, g5x_offset: [505, 510, -30, 0, 0, 0, 0, 0, 0],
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

test("where the tool can tilt: said before anything is probed, and the way out of an ON by hand", async ({ page }) => {
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  const LEFT = "Z offset left by a compensation — Power off, then on";
  const why = (on: boolean | null) => on === false ? null : on ? "Surface compensation on — switch it off first" : "Surface compensation state unknown — HAL reader stale";
  const comp = (on: boolean | null, z = on ? -0.4 : 0, refusal = why(on)) =>
    ctl({ op: "status_delta", data: { can_tilt: true, eoffset_enabled: on, eoffset_z: z, tilt_refusal: refusal } });
  await comp(false);
  await side(page).getByRole("tab", { name: "Probing", exact: true }).click();
  await side(page).getByRole("tab", { name: "Surface", exact: true }).click();
  await expect(side(page).getByText("Surface map: 3-axis machines only", { exact: true })).toBeVisible();
  await expect(side(page).getByRole("tablist", { name: "Surface map steps" })).toHaveCount(0);
  await expect(button(page, "Disable")).toBeDisabled();
  await page.getByRole("radio", { name: "A C", exact: true }).click();
  const turn = page.getByRole("button", { name: "A+", exact: true });
  await expect(turn).toBeEnabled();
  await comp(null);
  await expect(turn).toBeDisabled();
  await comp(true);
  await expect(turn, "Z moves under a map that does not turn with it").toBeDisabled();
  await ctl({ op: "clearCmds" });
  await button(page, "Disable").click();
  await page.getByRole("dialog").getByRole("button", { name: "Disable", exact: true }).click();
  await expect.poll(async () => (await cmds("set_compensation")).map(c => c.enable)).toEqual([false]);
  await comp(false, -0.4, LEFT);
  await expect(turn, "off, and Z still carries it").toBeDisabled();
  await comp(false);
  await expect(turn).toBeEnabled();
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
  // moved and moved back while another procedure was shown: nobody kept that one
  await ctl({ op: "status_delta", data: { g5x_offset: [505, 510, -30, 0, 0, 0, 0, 0, 0] } });
  await expect(kept).toHaveCount(0);
  await step(page, "2 Zero").click();
  await button(page, "Keep Zero").click();
  await expect(kept).toBeVisible();
  await side(page).getByRole("tab", { name: "Outside", exact: true }).click();
  for (const [n, x] of [[2, 506], [1, 505]] as const) {
    await ctl({ op: "status_delta", data: { g5x_index: n, g5x_offset: [x, 510, -30, 0, 0, 0, 0, 0, 0] } });
    await expect(page.getByRole("radio", { name: n === 2 ? "G55" : "G54", exact: true }), "the page has read it").toHaveAttribute("aria-checked", "true");
  }
  await side(page).getByRole("tab", { name: "Surface", exact: true }).click();
  await expect(step(page, "2 Zero")).toBeVisible();
  await expect(kept, "it came back unseen").toHaveCount(0);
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

test("the measured heights are said at the step and in the dialog — as measured, never as what Z will do", async ({ page }) => {
  await open(page, { tool_number: 5, tool_length: 50 }, {}, MAP);
  await expect(side(page).getByText("Z −0.120 … +0.380")).toBeVisible();
  const dialog = page.getByRole("dialog", { name: "Enable surface compensation?" });
  await button(page, "Enable").click();
  await expect(dialog).toContainText("Z axis will move based on the surface compensation map.");
  await expect(dialog).toContainText("Measured heights: −0.120 … +0.380 mm.");
  await ctl({ op: "status_delta", data: {}, envelope: { surface_map: { ...MAP, id: 78, z: [0, 0.05] } } });
  await expect(side(page).getByText("Z +0.000 … +0.050")).toBeVisible();
  await expect(dialog, "it asks about the map it was opened for: its heights").toContainText("Measured heights: −0.120 … +0.380 mm.");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
});

test("a Load held for one tool or one way loads no other (M7)", async ({ page }) => {
  await installHoldClock(page);
  await open(page, { tool_number: 5 });
  const set = (probeTool: number, toolChangeMode: string) =>
    ctl({ op: "raw", frame: { type: "settings_init", settings: { probe: { probeTool }, machine: { toolChangeMode } } } });
  await set(99, "m6g43");
  await ctl({ op: "clearCmds" });
  const load = side(page).getByRole("button", { name: /^Load T/ });
  const loads = () => cmds("tool_change", "tool_measure", "mdi");
  for (const [tool, way] of [[98, "m6g43"], [98, "m600"]] as const) {
    const at = (await load.boundingBox())!;
    await page.mouse.move(at.x + at.width / 2, at.y + at.height / 2);
    await onPageClock(page, async () => {
      await page.mouse.down();
      await page.clock.runFor(300);
      await set(tool, way);
      await expect(load).toHaveText(`Load T${tool}`);
      await expect.poll(async () => { await page.clock.runFor(20); return (await load.getAttribute("class"))!.includes("holding"); }).toBe(false);
      await page.clock.runFor(700);
      await page.mouse.up();
    });
    expect(await loads(), `${tool} ${way}`).toEqual([]);
  }
  await set(98, "m6g43");
  await holdMouse(page, 700);
  await expect.poll(loads).toEqual([expect.objectContaining({ cmd: "tool_change", tool_number: 98 })]);
});

test("under G92 nothing is laid out: the scan would cancel it and run elsewhere", async ({ page }) => {
  await open(page, { tool_number: 99, g92_offset: [10, 0, 1, 0, 0, 0, 0, 0, 0], rotation_xy: 90 });
  const why = side(page).getByText("G92 offset active — run G92.1 first", { exact: true });
  await step(page, "2 Zero").click();
  await expect(why).toBeVisible();
  await expect(side(page).getByText("X 505.000 Y 520.000 Z -29.000"), "where the zero in effect is").toBeVisible();
  await expect(button(page, "Keep Zero")).toBeDisabled();
  await step(page, "3 Grid").click();
  await ctl({ op: "loadGcode" });
  await expect(why).toBeVisible();
  await expect(button(page, "Fit to Program")).toBeDisabled();
  await step(page, "4 Scan").click();
  await expect(why).toBeVisible();
  await expect(button(page, "Start Scan")).toBeDisabled();
  await ctl({ op: "status_delta", data: { g92_offset: Array(9).fill(0) } });
  await expect(why).toHaveCount(0);
  await expect(button(page, "Start Scan")).toBeEnabled();
  await ctl({ op: "status_delta", data: { g92_offset: [10, 0, 1, 0, 0, 0, 0, 0, 0] } });
  await button(page, "Open MDI").click();
  await expect(side(page).getByRole("tab", { name: "MDI", exact: true })).toHaveAttribute("aria-selected", "true");
});

test("Zero: the corner is probed with Auto Zero for this job alone — and only with the probe in the spindle", async ({ page }) => {
  await installHoldClock(page);
  await open(page, {}, { autoZero: false, wcoRotation: 1 });
  await step(page, "2 Zero").click();
  await expect(side(page).getByText("X 505.000")).toBeVisible();
  await expect(button(page, "Probe XYZ Zero"), "T5 is in the spindle").toBeDisabled();
  await ctl({ op: "status_delta", data: { tool_number: 99 } });
  const press = async (name: string) => {
    const b = button(page, name);
    await expect(b).toBeEnabled();
    const box = (await b.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await holdMouse(page, 700);
  };
  await press("Probe XYZ Zero");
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
  const knob = side(page).locator('[data-grip="x1y1"]');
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

test("Grid: a side's handle moves that side alone, inside the frame the whole of it goes, a tap moves nothing", async ({ page }) => {
  await open(page, { tool_number: 99 }, { scanX0: 10, scanX1: 50, scanY0: 10.25, scanY1: 40.5, scanXProbes: 5, scanYProbes: 4 });
  await step(page, "3 Grid").click();
  await settleLayout(page);
  const field = async (n: string) => Number(await side(page).getByLabel(n, { exact: true }).inputValue());
  const all = async () => [await field("X Min"), await field("X Max"), await field("Y Min"), await field("Y Max")];
  const middle = async (grip: string) => { const b = (await side(page).locator(`[data-grip="${grip}"] .knob, .frame[data-grip="${grip}"]`).boundingBox())!; return [b.x + b.width / 2, b.y + b.height / 2] as const; };
  const pull = async (grip: string, dx: number, dy: number) => {
    const [x, y] = await middle(grip);
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + dx, y + dy, { steps: 6 });
    await page.mouse.up();
  };
  await pull("x1", -40, 30);
  await expect.poll(() => field("X Max")).toBeLessThan(50);
  const x1 = await field("X Max");
  expect(await all(), "Y as it was typed").toEqual([10, x1, 10.25, 40.5]);
  await pull("y1", 30, 25);
  await expect.poll(() => field("Y Max")).toBeLessThan(40);
  const y1 = await field("Y Max");
  expect(await all()).toEqual([10, x1, 10.25, y1]);
  // the whole frame, taken between its points and on one
  await pull("body", 30, -20);
  await expect.poll(() => field("X Min")).toBeGreaterThan(10);
  const [a, b, c, d] = await all() as [number, number, number, number];
  expect(b - a, "as wide as before").toBeCloseTo(x1 - 10, 6);
  expect(d - c, "as deep as before").toBeCloseTo(y1 - 10.25, 6);
  expect(c).toBeGreaterThan(10.25);
  expect([await field("X Probes"), await field("Y Probes")]).toEqual([5, 4]);
  await expect.poll(async () => (await cmds("save_settings")).at(-1)?.data as Record<string, number>).toMatchObject({ scanX0: a, scanX1: b, scanY0: c, scanY1: d });
  const saves = (await cmds("save_settings")).length;
  // a tap, and a finger that trembles
  await pull("body", 0, 0);
  await pull("x1y1", 2, 2);
  await pull("y0", 1, -2);
  await page.waitForTimeout(400);
  expect(await all()).toEqual([a, b, c, d]);
  expect((await cmds("save_settings")).length).toBe(saves);
});

test("Grid: held at the picture's edge the picture opens up, and the side goes on without letting go", async ({ page }) => {
  await open(page, { tool_number: 99 }, { scanX0: 10, scanX1: 50, scanY0: 10, scanY1: 40, scanXProbes: 5, scanYProbes: 4 });
  await step(page, "3 Grid").click();
  await settleLayout(page);
  const said = async () => Number((await side(page).locator(".gridPicture text").filter({ hasText: /^X / }).last().textContent())!.replace(/[^\d.−-]/g, "").replace("−", "-"));
  const pic = (await side(page).locator(".gridPicture").boundingBox())!, knob = (await side(page).locator('[data-grip="x1"] .knob').boundingBox())!;
  const y = knob.y + knob.height / 2;
  await page.mouse.move(knob.x + knob.width / 2, y);
  await page.mouse.down();
  await page.mouse.move(pic.x + pic.width - 4, y, { steps: 8 });
  // the finger stands still; what the picture ended at before is passed
  await expect.poll(said, { timeout: 15_000 }).toBeGreaterThan(200);
  expect(await cmds("save_settings"), "nothing while it is held").toEqual([]);
  // back inside it stands
  await page.mouse.move(pic.x + pic.width * 0.7, y, { steps: 4 });
  const at = await said();
  await page.waitForTimeout(400);
  expect(await said()).toBe(at);
  await page.mouse.up();
  await expect.poll(async () => (await cmds("save_settings")).length).toBe(1);
  await expect(side(page).getByLabel("X Max", { exact: true })).toHaveValue(String(at));
  await expect(side(page).getByLabel("X Min", { exact: true })).toHaveValue("10");
  await expect(side(page).getByLabel("Y Max", { exact: true })).toHaveValue("40");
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

test("a program that runs past the map: a larger frame is no larger map, only another scan is", async ({ page }) => {
  const AT = { scanX0: 0, scanX1: 20, scanY0: 0, scanY1: 20 };
  const small = { ...MAP, zero_z: 0, corners: [[0, 0], [20, 0], [20, 20], [0, 20]] };
  await open(page, { tool_number: 5, tool_length: 50, g5x_offset: Array(9).fill(0) }, AT, small);
  const mark = (name: string, m: string) => step(page, name).getByRole("img", { name: m });
  const anew = async () => {
    await side(page).getByRole("tab", { name: "Outside", exact: true }).click();
    await side(page).getByRole("tab", { name: "Surface", exact: true }).click();
  };
  const beside = side(page).getByText("The program cuts beside the scanned area — scan again", { exact: true });
  const dialog = page.getByRole("dialog", { name: "Enable surface compensation?" });
  await expect(chosen(page)).toContainText("5 Cut");
  await expect(mark("3 Grid", "done"), "no program: the map stands for itself").toBeVisible();
  await expect(button(page, "Enable")).toHaveClass(/primary/);
  await ctl({ op: "loadGcode" });
  for (const s of ["3 Grid", "4 Scan"]) await expect(mark(s, "needs attention"), `${s}: never opened`).toBeVisible();
  await expect(chosen(page), "no step changes by itself").toContainText("5 Cut");
  await expect(beside).toBeVisible();
  await expect(button(page, "Enable")).not.toHaveClass(/primary/);
  await button(page, "Enable").click();
  await expect(dialog).toContainText("The program cuts beside the scanned area — scan again.");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  // … and opened anew the guide begins there
  await anew();
  await expect(chosen(page)).toContainText("3 Grid");
  await expect(side(page).locator(".scannedArea"), "the frame is where the map is").toHaveCount(0);
  await button(page, "Fit to Program").click();
  await expect(mark("3 Grid", "done")).toBeVisible();
  await expect(side(page).locator(".scannedArea")).toBeVisible();
  await expect(mark("4 Scan", "needs attention"), "nothing was scanned").toBeVisible();
  await anew();
  await expect(chosen(page)).toContainText("4 Scan");
  await expect(beside).toBeVisible();
  await expect(button(page, "Next")).not.toHaveClass(/primary/);
  await ctl({ op: "status_delta", data: {}, envelope: { surface_map: { ...small, id: 78, corners: [[0, 0], [100, 0], [100, 101], [0, 101]] } } });
  await expect(mark("4 Scan", "done")).toBeVisible();
  await expect(beside).toHaveCount(0);
  await step(page, "5 Cut").click();
  await expect(button(page, "Enable")).toHaveClass(/primary/);
  await button(page, "Enable").click();
  await expect(dialog).toContainText("Measured heights:");
  await expect(dialog).not.toContainText("scanned area");
});

// Codex R830 MT-I331: a path that is only the program's beginning lies in the
// map as far as it goes, and says nothing of the rest.
for (const [name, over, fit] of [
  ["stopped at an error", { parse_error: "Bad number format", error_line: 5 }, "Preview ends at an error — set the grid by hand"],
  ["refused", { feed: [], feed_lines: [], parse_refused: { message: "Plane not defined", line: 5 } }, "Preview refused the program — set the grid by hand"],
] as const) test(`a preview ${name}: that nobody knows whether it stays in the map is said, and nothing is fitted to it`, async ({ page, context }) => {
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream",
    body: Buffer.from(encode({ file: "/leak.ngc", feed: [[1, 1, 0], [10, 5, 0]], feed_lines: [1, 2], rapid: [], ...over })) }));
  const map = { ...MAP, zero_z: 0, corners: [[0, 0], [20, 0], [20, 20], [0, 20]] };
  await open(page, { tool_number: 5, tool_length: 50, g5x_offset: Array(9).fill(0) }, { scanX0: 0, scanX1: 20, scanY0: 0, scanY1: 20 }, map);
  const unsure = side(page).getByText("Not known whether the program stays in the scanned area", { exact: true });
  await expect(chosen(page)).toContainText("5 Cut");
  await expect(unsure, "no program").toHaveCount(0);
  await ctl({ op: "loadGcode" });
  await expect(unsure).toBeVisible();
  await button(page, "Enable").click();
  const dialog = page.getByRole("dialog", { name: "Enable surface compensation?" });
  await expect(dialog).toContainText("Not known whether the program stays in the scanned area.");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await step(page, "3 Grid").click();
  await expect(button(page, "Fit to Program")).toBeDisabled();
  await button(page, "Fit to Program").click({ force: true });
  await expect(page.getByText(fit, { exact: true })).toBeVisible();
});

test("a program loaded past the map while the compensation is on: one message, whatever tab is open", async ({ page }) => {
  await open(page, { tool_number: 5, tool_length: 50, eoffset_enabled: true, interp_state: 1, g5x_offset: Array(9).fill(0) }, {},
             { ...MAP, zero_z: 0, corners: [[0, 0], [20, 0], [20, 20], [0, 20]] });
  await side(page).getByRole("tab", { name: "Offsets", exact: true }).click();
  await ctl({ op: "loadGcode", programId: "mock.beside" });
  await expect(page.getByTitle("Messages (1)", { exact: true })).toBeVisible();
  await ctl({ op: "loadGcode", programId: "mock.beside" });
  await ctl({ op: "status_delta", data: { g5x_offset: [0, 0, -3, 0, 0, 0, 0, 0, 0] } });
  await page.getByTitle("Messages (1)", { exact: true }).click();
  await expect(page.getByRole("dialog", { name: /^Messages/ }).getByText("Compensation on: the program cuts beside the scanned area", { exact: true })).toHaveCount(1);
  expect(await cmds("set_compensation", "abort"), "nothing is switched").toEqual([]);
});

test("a grid of millions of points is counted, not drawn; the zero's picture has the settings the job runs with", async ({ page }) => {
  await open(page, { tool_number: 99 }, { scanX0: 0, scanX1: 100, scanY0: 0, scanY1: 100, scanXProbes: 5000, scanYProbes: 5000, stepOffWidth: 7, maxZDistance: 21 });
  await expect(side(page).getByRole("img", { name: "The probe above the part's front left corner: at most 7 mm from it and 21 mm above" })).toBeVisible();
  await step(page, "3 Grid").click();
  await expect(side(page).locator('[data-grip="x1y1"]')).toBeVisible();
  await expect(side(page).locator(".gridPicture .point")).toHaveCount(0);
  await step(page, "4 Scan").click();
  await expect(side(page).getByText("25000000 points", { exact: true })).toBeVisible();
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
      heights.push(await side(page).locator(".picture").evaluate(e => Math.round(e.getBoundingClientRect().height)));
      // a picture higher than the least takes what is left, never more
      if (vp.name === "touch-fullhd") expect(heights.at(-1), "higher than it was (operator 2026-12-28)").toBeGreaterThan(name === "3 Grid" ? 230 : 205);
      // the frame's four numbers: whole in the picture and on no handle
      if (name === "3 Grid") expect(await side(page).locator(".gridPicture").evaluate(e => {
        const o = e.getBoundingClientRect(), box = (q: string) => [...e.querySelectorAll(q)].map(x => x.getBoundingClientRect());
        return [...e.querySelectorAll(".ends text")].map(t => {
          const r = t.getBoundingClientRect();
          const cut = r.left < o.left || r.right > o.right || r.top < o.top || r.bottom > o.bottom;
          const on = box(".knob").some(k => r.left < k.right && r.right > k.left && r.top < k.bottom && r.bottom > k.top);
          return `${t.textContent}${cut ? " cut" : ""}${on ? " on a handle" : ""}`;
        });
      }), "the grid's numbers").toEqual(["X 13", "X 77", "Y 8", "Y 72"]);
      if (vp.name === "touch-fullhd" || heights.at(-1)! > 175) expect(acts.over, `${name}: all of it without scrolling, picture ${heights.at(-1)}`).toBe(0);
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
    // … the steps that lay something out, under G92
    await ctl({ op: "status_delta", data: { g92_offset: [1, 0, 0, 0, 0, 0, 0, 0, 0] } });
    for (const name of ["2 Zero", "3 Grid", "4 Scan"]) {
      await step(page, name).click();
      await expect(button(page, "Open MDI")).toBeVisible();
      await settleLayout(page);
      expect(await sidewaysOverflow(side(page)), `${name}, G92`).toEqual([]);
      expect((await measureLayout(side(page), `${name}, G92`)).issues, `${name}, G92`).toEqual([]);
      await info.attach(`${vp.name}-${name}-g92.png`, { body: await side(page).screenshot(), contentType: "image/png" });
    }
    await ctl({ op: "status_delta", data: { g92_offset: Array(9).fill(0) } });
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
    // one height, the grid's own one higher where the pane has the room
    const grid = heights.splice(2, 1)[0]!;
    expect(new Set(heights).size, `${heights}`).toBe(1);
    expect(grid).toBeGreaterThanOrEqual(heights[0]!);
  });
}
