import { test, expect, type Page, type Locator, type CDPSession } from "./test";
import { ctl } from "./ctl";
import { PROFILES, VIEWPORTS, openLayout, setLayoutState, settleLayout, type LayoutViewport } from "./layout-fixtures";

// The slider's own touch gesture (speeds plan v5 S1, 2026-12-20) and the
// Speeds rate rows (S2). A native range froze a touch drag for ~15 px
// headless (~32 px on the machine's touchscreen) and then jumped several
// steps; a tap jumped to the finger and sent it. The override and jog
// sliders are `relative`: a touch drag counts whole steps from the shown
// value from the first step on, a tap leaves the value, the release sends
// ONE change, a cancel or a gate loss sends nothing. On a rate row a mouse
// and a pen run the same gesture (R735). The bars lie horizontal (variant
// C): right = higher. Real touch and pen through CDP
// (Input.dispatchTouchEvent / dispatchMouseEvent), never a synthetic DOM
// event.

test.use({ hasTouch: true });

const DESKTOP = VIEWPORTS.find(v => v.name === "desktop")!;
const TOUCH = VIEWPORTS.find(v => v.name === "touch-landscape")!;
const PORTRAIT = VIEWPORTS.find(v => v.name === "touch-portrait")!;
const XYZ = PROFILES[0]!;
const QUIET = ["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat", "save_settings"];
type Cmd = { cmd: string; [k: string]: unknown };
const sent = async (): Promise<Cmd[]> => ((await ctl({ op: "lastCmds" })).cmds as Cmd[])
  .filter(c => !QUIET.includes(c.cmd)).map(({ req_id: _, ...c }) => c as Cmd);
const speeds = (page: Page) => page.locator('[data-strip="speeds"]');
const rowOf = (page: Page, slider: string) => speeds(page).locator(".rateRow")
  .filter({ has: page.getByRole("slider", { name: slider, exact: true }) });
const feed = (page: Page) => speeds(page).getByRole("slider", { name: "Feed override", exact: true });
const feedRowText = (page: Page) => rowOf(page, "Feed override").locator(".rateValue");
const resetFeed = (page: Page) => speeds(page).getByRole("button", { name: "Reset feed override to 100 %", exact: true });

async function open(page: Page, vp: LayoutViewport = TOUCH): Promise<CDPSession> {
  // the machine's form: a touch viewport, the page in its touch sizes (enterTouch)
  await openLayout(page, XYZ, vp);
  await ctl({ op: "status_delta", data: { feed_override: 1, feed_override_enabled: true, spindle_override: 1,
    spindle_override_enabled: true, rapid_override: 1 } });
  await settleLayout(page);
  await feed(page).scrollIntoViewIfNeeded();
  await expect(feed(page)).toBeEnabled();
  await expect(feed(page)).toHaveValue("100");
  await ctl({ op: "clearCmds" });
  return page.context().newCDPSession(page);
}

async function touch(cdp: CDPSession, type: "touchStart" | "touchMove" | "touchEnd" | "touchCancel", x = 0, y = 0) {
  await cdp.send("Input.dispatchTouchEvent", type === "touchEnd" || type === "touchCancel"
    ? { type, touchPoints: [] }
    : { type, touchPoints: [{ x, y, id: 1, radiusX: 5, radiusY: 5, force: 1 }] });
}

/** A point on the bar a quarter from its RIGHT end (right = max) — off the
 *  thumb at 100 %, where a native tap jumps the value. */
async function upperQuarter(s: Locator) {
  const b = (await s.boundingBox())!;
  return { x: b.x + b.width * 0.75, y: b.y + b.height / 2 };
}

/** Everything sent before a marker: the reset's own command closes the list,
 *  so "nothing else" is read after a signal, never after a fixed wait. */
async function sentBeforeReset(page: Page): Promise<Cmd[]> {
  await resetFeed(page).click();
  await expect.poll(async () => (await sent()).at(-1)).toEqual(expect.objectContaining({ cmd: "set_feed_override", scale: 1 }));
  return (await sent()).slice(0, -1);
}

test("a touch drag follows from the first step and the release sends ONE change", async ({ page }) => {
  const cdp = await open(page);
  const s = feed(page);
  const p = await upperQuarter(s);
  await touch(cdp, "touchStart", p.x, p.y);
  await expect(s, "no jump to the finger").toHaveValue("100");
  const values: string[] = [];
  for (let d = 1; d <= 12; d++) {
    await touch(cdp, "touchMove", p.x - d, p.y);   // left = lower
    values.push(await s.inputValue());
  }
  const first = values.findIndex(v => v !== "100") + 1;
  expect(first, `the first change within one step's pixels, not after a dead zone: ${values.join(" ")}`).toBeGreaterThan(0);
  expect(first).toBeLessThanOrEqual(6);
  // whole steps of 5, downward only, one step at a time
  const nums = values.map(Number);
  for (let i = 1; i < nums.length; i++) {
    expect(nums[i]! - nums[i - 1]!, values.join(" ")).toBeLessThanOrEqual(0);
    expect(nums[i - 1]! - nums[i]!, values.join(" ")).toBeLessThanOrEqual(5);
  }
  expect(await sent(), "nothing sent while the finger moves").toEqual([]);
  const last = nums.at(-1)!;
  await touch(cdp, "touchEnd");
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: last / 100 })]);
  // the slider's touch gives no click (its touchstart is cancelled): the next
  // touch on a button still acts — no press is left open
  await ctl({ op: "clearCmds" });
  // the reset ends the row: at 1280 px the strip scrolls it into view first
  await resetFeed(page).scrollIntoViewIfNeeded();
  const r = (await resetFeed(page).boundingBox())!;
  expect(r.x + r.width / 2, "the reset's centre in the window").toBeLessThan(page.viewportSize()!.width);
  await touch(cdp, "touchStart", r.x + r.width / 2, r.y + r.height / 2);
  await touch(cdp, "touchEnd");
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1 })]);
});

test("a tap on the bar leaves the value and sends nothing", async ({ page }) => {
  const cdp = await open(page);
  const s = feed(page);
  const p = await upperQuarter(s);
  await touch(cdp, "touchStart", p.x, p.y);
  await touch(cdp, "touchEnd");
  await expect(s).toHaveValue("100");
  expect(await sentBeforeReset(page)).toEqual([]);
});

test("a cancelled drag sends nothing and shows the status value again", async ({ page }) => {
  const cdp = await open(page);
  const s = feed(page);
  const p = await upperQuarter(s);
  await touch(cdp, "touchStart", p.x, p.y);
  for (let d = 2; d <= 20; d += 2) await touch(cdp, "touchMove", p.x - d, p.y);
  await expect(s, "the drag moved the value").not.toHaveValue("100");
  await touch(cdp, "touchCancel");
  await expect(s, "the draft discarded").toHaveValue("100");
  expect(await sentBeforeReset(page)).toEqual([]);
});

test("a gate loss during the drag ends it for good — a re-opened gate does not revive it", async ({ page }) => {
  const cdp = await open(page);
  const s = feed(page);
  const p = await upperQuarter(s);
  await touch(cdp, "touchStart", p.x, p.y);
  for (let d = 2; d <= 20; d += 2) await touch(cdp, "touchMove", p.x - d, p.y);
  await expect(s).not.toHaveValue("100");
  await ctl({ op: "status_delta", data: { feed_override_enabled: false } });
  await expect(s).toBeDisabled();
  await expect(s, "the draft discarded").toHaveValue("100");
  await ctl({ op: "status_delta", data: { feed_override_enabled: true } });
  await expect(s).toBeEnabled();
  for (let d = 22; d <= 40; d += 2) await touch(cdp, "touchMove", p.x - d, p.y);
  await touch(cdp, "touchEnd");
  await expect(s).toHaveValue("100");
  expect(await sentBeforeReset(page)).toEqual([]);
});

// R735: on a rate row the mouse runs the row's own gesture like the finger —
// a press on the bar off the thumb leaves the value (it used to jump there
// natively), a drag counts whole steps from the shown value.
test("a mouse on a rate row runs the row's gesture: a press off the thumb leaves the value, a drag counts steps, the release sends it", async ({ page }) => {
  await openLayout(page, XYZ, DESKTOP);
  await ctl({ op: "status_delta", data: { feed_override: 1, feed_override_enabled: true } });
  await settleLayout(page);
  await ctl({ op: "clearCmds" });
  const s = feed(page);
  await s.scrollIntoViewIfNeeded();
  await expect(s).toHaveValue("100");
  const p = await upperQuarter(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await expect(s, "no jump to the pointer").toHaveValue("100");
  await page.mouse.move(p.x + 40, p.y, { steps: 4 });
  const v = Number(await s.inputValue());
  expect(v, "steps from the shown value").toBeGreaterThan(100);
  await page.mouse.up();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: v / 100 })]);
});

// Off-grid starts (MT720-01, Codex R727 MT727-05): an external rapid override
// off the 25 % grid. The row shows the machine's value, the drag counts whole
// steps on the grid from there: ±1 px and a move across the bar keep it, one
// step down from 90 shows 75 and back shows 90 again (nothing sent), from 10
// a step outward changes nothing and the first inward step shows 25.
const rapid = (page: Page) => speeds(page).getByRole("slider", { name: "Rapid override", exact: true });
const rapidRow = (page: Page) => rowOf(page, "Rapid override").locator(".rateValue");
const resetRapid = (page: Page) => speeds(page).getByRole("button", { name: "Reset rapid override to 100 %", exact: true });

/** One grid step of the rapid bar in CSS px: the bar's travel (its length
 *  less the thumb, as MachineSlider measures it) over its three steps. */
async function rapidStepPx(page: Page): Promise<number> {
  return rapid(page).evaluate(el => {
    const cs = getComputedStyle(el);
    const thumb = parseFloat(cs.getPropertyValue("--range-thumb")) || 0;
    const pad = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
    return (el.getBoundingClientRect().width - pad - thumb) / 3;
  });
}

async function rapidSentBeforeReset(page: Page): Promise<Cmd[]> {
  await resetRapid(page).click();
  await expect.poll(async () => (await sent()).at(-1)).toEqual(expect.objectContaining({ cmd: "set_rapid_override", scale: 1 }));
  return (await sent()).slice(0, -1);
}

test("off grid from 90 %: ±1 px and across keep 90, one step down shows 75, back shows 90 — nothing sent", async ({ page }) => {
  const cdp = await open(page);
  await ctl({ op: "status_delta", data: { rapid_override: 0.9 } });
  await expect(rapidRow(page)).toHaveText("90 %");
  await rapid(page).scrollIntoViewIfNeeded();
  const stepPx = await rapidStepPx(page);
  expect(stepPx, "a measurable step").toBeGreaterThan(8);
  const b = (await rapid(page).boundingBox())!;
  const p = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  await touch(cdp, "touchStart", p.x, p.y);
  await expect(rapidRow(page), "the press keeps the value").toHaveText("90 %");
  for (const [dx, dy, what] of [[-1, 0, "1 px down"], [1, 0, "1 px up"], [0, 6, "across"], [0, 0, "back"]] as const) {
    await touch(cdp, "touchMove", p.x + dx, p.y + dy);
    await expect(rapidRow(page), what).toHaveText("90 %");
  }
  await touch(cdp, "touchMove", p.x - stepPx * 1.25, p.y);
  await expect(rapidRow(page), "one step down").toHaveText("75 %");
  await expect(rapid(page)).toHaveAttribute("aria-valuetext", "75 %");
  await touch(cdp, "touchMove", p.x, p.y);
  await expect(rapidRow(page), "back at the start").toHaveText("90 %");
  await touch(cdp, "touchEnd");
  await expect(rapidRow(page)).toHaveText("90 %");
  expect(await rapidSentBeforeReset(page), "back at the start sends nothing").toEqual([]);
});

test("off grid from 10 %: a step outward changes nothing, the first step inward shows 25 and the release sends it", async ({ page }) => {
  const cdp = await open(page);
  await ctl({ op: "status_delta", data: { rapid_override: 0.1 } });
  await expect(rapidRow(page)).toHaveText("10 %");
  await rapid(page).scrollIntoViewIfNeeded();
  const stepPx = await rapidStepPx(page);
  const b = (await rapid(page).boundingBox())!;
  const p = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  await touch(cdp, "touchStart", p.x, p.y);
  await touch(cdp, "touchMove", p.x - stepPx * 1.25, p.y);
  await expect(rapidRow(page), "outward: below the bar's minimum").toHaveText("10 %");
  await touch(cdp, "touchMove", p.x, p.y);
  await expect(rapidRow(page)).toHaveText("10 %");
  expect(await sent(), "nothing while the finger moves").toEqual([]);
  await touch(cdp, "touchMove", p.x + stepPx * 1.25, p.y);
  await expect(rapidRow(page), "the first step inward").toHaveText("25 %");
  await touch(cdp, "touchEnd");
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_rapid_override", scale: 0.25 })]);
});

test("off grid from 10 %: ±1 px and a move across keep 10 and send nothing", async ({ page }) => {
  const cdp = await open(page);
  await ctl({ op: "status_delta", data: { rapid_override: 0.1 } });
  await expect(rapidRow(page)).toHaveText("10 %");
  await rapid(page).scrollIntoViewIfNeeded();
  const b = (await rapid(page).boundingBox())!;
  const p = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  await touch(cdp, "touchStart", p.x, p.y);
  for (const [dx, dy, what] of [[-1, 0, "1 px down"], [1, 0, "1 px up"], [0, 6, "across"], [0, 0, "back"]] as const) {
    await touch(cdp, "touchMove", p.x + dx, p.y + dy);
    await expect(rapidRow(page), what).toHaveText("10 %");
  }
  await touch(cdp, "touchEnd");
  await expect(rapidRow(page)).toHaveText("10 %");
  expect(await rapidSentBeforeReset(page)).toEqual([]);
});

for (const state of ["estop", "disarmed"] as const) {
  test(`the real gate closing during a drag (${state}) ends it for good: nothing sent, no revival`, async ({ page }) => {
    const cdp = await open(page);
    const s = feed(page);
    const p = await upperQuarter(s);
    await touch(cdp, "touchStart", p.x, p.y);
    for (let d = 2; d <= 20; d += 2) await touch(cdp, "touchMove", p.x - d, p.y);
    await expect(s).not.toHaveValue("100");
    await setLayoutState(page, XYZ, state);
    await expect(s).toBeDisabled();
    await expect(s, "the draft discarded").toHaveValue("100");
    await setLayoutState(page, XYZ, "homed");
    await ctl({ op: "status_delta", data: { feed_override: 1, feed_override_enabled: true } });
    await expect(s).toBeEnabled();
    for (let d = 22; d <= 40; d += 2) await touch(cdp, "touchMove", p.x - d, p.y);
    await touch(cdp, "touchEnd");
    await expect(s).toHaveValue("100");
    expect(await sentBeforeReset(page)).toEqual([]);
  });
}

test("portrait: the bar lies horizontal — a drag to the right raises the value, the release sends it", async ({ page }) => {
  const cdp = await open(page, PORTRAIT);
  const s = feed(page);
  const b = (await s.boundingBox())!;
  expect(b.width, "horizontal in portrait").toBeGreaterThan(b.height * 2);
  const p = { x: b.x + b.width * 0.3, y: b.y + b.height / 2 };
  await touch(cdp, "touchStart", p.x, p.y);
  await expect(s, "no jump to the finger").toHaveValue("100");
  for (let d = 2; d <= 24; d += 2) await touch(cdp, "touchMove", p.x + d, p.y);
  const v = Number(await s.inputValue());
  expect(v, "right = higher").toBeGreaterThan(100);
  await expect(feedRowText(page)).toHaveText(`${v} %`);
  expect(await sent(), "nothing while the finger moves").toEqual([]);
  await touch(cdp, "touchEnd");
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: v / 100 })]);
});

test("jog speed: a drag follows in steps, the readout shows the draft, the release keeps it — no machine command", async ({ page }) => {
  const cdp = await open(page);
  const s = speeds(page).getByRole("slider", { name: "Jog speed", exact: true });
  await s.scrollIntoViewIfNeeded();
  await expect(s).toBeEnabled();
  const readout = rowOf(page, "Jog speed").locator(".rateValue");
  const num = async () => Number((await readout.textContent())!.trim().split(" ")[0]);
  const before = await num();
  const b = (await s.boundingBox())!;
  const p = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  await touch(cdp, "touchStart", p.x, p.y);
  expect(await num(), "no jump to the finger").toBe(before);
  for (let d = 1; d <= 10; d++) await touch(cdp, "touchMove", p.x + d, p.y);   // right = faster
  const during = await num();
  expect(during, `the readout follows the draft: ${before} → ${during}`).toBeGreaterThan(before);
  await expect(s).toHaveAttribute("aria-valuetext", new RegExp(`^${during} `));
  await touch(cdp, "touchEnd");
  expect(await num(), "the release keeps the value").toBe(during);
  expect(await sent(), "a preselection sends nothing").toEqual([]);
});

// Codex R883 MT-I408: the start value was the same number in the new run, so
// nothing ended the drag — 96 mm/min was let go as 96 in/min.
for (const [what, before, run, unit, shown] of [
  ["a new one in another unit", "7:100", "9:555", "in", "600 in/min"],
  ["a new one in the same unit", "7:100", "9:555", "mm", "600 mm/min"],
  ["one without a name, in another unit", "7:100", null, "in", "600 in/min"],
  ["none ever named, only the unit is another", null, null, "in", "600 in/min"],
] as const)
  test(`a held jog slider ends with its LinuxCNC run: ${what}, the start value the same number`, async ({ page }) => {
    const cdp = await open(page);
    const machine = (lcnc_run: string | null, linear_units: string) => ctl({ op: "setViewerInit", data: { units: "mm", axes: ["X", "Y", "Z", "A"], parts: [], kinematics: [],
      stl_base_url: "/machine/", lcnc_run, ini_config: { linear_units, default_jog_velocity: 10, max_jog_velocity: 100, default_angular_jog_velocity: 10, max_angular_jog_velocity: 100 } } });
    await machine(before, "mm");
    for (const [name, start, after] of [["Linear jog speed", "600 mm/min", shown], ["Rotary jog speed", "600 °/min", "600 °/min"]] as const) {
      await machine(before, "mm");
      const s = speeds(page).getByRole("slider", { name, exact: true }), readout = rowOf(page, name).locator(".rateValue");
      await expect(readout).toHaveText(start);
      await s.scrollIntoViewIfNeeded();
      const b = (await s.boundingBox())!, p = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
      await touch(cdp, "touchStart", p.x, p.y);
      for (let d = 2; d <= 24; d += 2) await touch(cdp, "touchMove", p.x + d, p.y);
      await expect(readout).not.toHaveText(start);
      await machine(before, "mm");      // the same run again: the drag goes on
      await page.waitForTimeout(100);
      await expect(readout, "the same run").not.toHaveText(start);
      await machine(run, unit);
      await expect(readout, "the finger still down").toHaveText(after);
      await touch(cdp, "touchMove", p.x + 40, p.y);
      await touch(cdp, "touchEnd");
      await page.waitForTimeout(100);
      await expect(readout, "let go").toHaveText(after);
    }
    expect(await sent(), "a preselection sends nothing").toEqual([]);
  });

// Codex R878 MT-I395: the page learnt the LinuxCNC run late and took back what
// had been chosen before the reload — behind a held slider. A key then asked
// for 3000 mm/min under a shown 600.
test("a jog runs at the speed that is shown: the draft of a held slider, and the new one at once when it changes under the finger", async ({ page }) => {
  const cdp = await open(page);
  const machine = (lcnc_run: string, default_jog_velocity: number) => ctl({ op: "setViewerInit", data: { units: "mm", axes: ["X", "Y", "Z"], parts: [], kinematics: [],
    stl_base_url: "/machine/", lcnc_run, ini_config: { default_jog_velocity, max_jog_velocity: 100 } } });
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { keyboard: { jogEnabled: true, buttonsEnabled: true } } } });
  await machine("7:100", 10);
  const s = speeds(page).getByRole("slider", { name: "Jog speed", exact: true }), readout = rowOf(page, "Jog speed").locator(".rateValue");
  await expect(s).toHaveAttribute("max", "100");
  await expect(readout).toHaveText("600 mm/min");
  await s.scrollIntoViewIfNeeded();
  const jog = async (why: string) => {
    const shown = Number((await readout.textContent())!.trim().split(" ")[0]);
    await expect(s, why).toHaveAttribute("aria-valuetext", `${shown} mm/min`);
    await ctl({ op: "clearCmds" });
    await page.keyboard.press("ArrowRight");
    await expect.poll(async () => (await sent()).filter(c => c.cmd === "jog_incr" || c.cmd === "jog_cont").map(c => Math.round(Number(c.vel) * 60)), why).toEqual([shown]);
    return shown;
  };
  const b = (await s.boundingBox())!, p = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  await touch(cdp, "touchStart", p.x, p.y);
  for (let d = 2; d <= 24; d += 2) await touch(cdp, "touchMove", p.x + d, p.y);
  expect(await jog("the draft under the finger")).toBeGreaterThan(600);
  // back at its start, the finger still down: nothing on the screen says so
  for (let d = 22; d >= 0; d -= 2) await touch(cdp, "touchMove", p.x + d, p.y);
  await expect(readout).toHaveText("600 mm/min");
  await machine("9:555", 50);
  await expect(readout, "shown at once, the finger still down").toHaveText("3000 mm/min");
  expect(await jog("changed under the finger")).toBe(3000);
  // that drag is over: neither a move nor the late release takes the value back
  await touch(cdp, "touchMove", p.x - 30, p.y);
  await expect(readout).toHaveText("3000 mm/min");
  await touch(cdp, "touchEnd");
  expect(await jog("after the late release")).toBe(3000);
  // … also when the drag stood away from its start
  await touch(cdp, "touchStart", p.x, p.y);
  for (let d = 2; d <= 24; d += 2) await touch(cdp, "touchMove", p.x - d, p.y);
  await expect(readout).not.toHaveText("3000 mm/min");
  await machine("11:1", 20);
  await expect(readout).toHaveText("1200 mm/min");
  await touch(cdp, "touchEnd");
  expect(await jog("a second one")).toBe(1200);
  // a cancelled drag leaves the speed that was
  await touch(cdp, "touchStart", p.x, p.y);
  for (let d = 2; d <= 24; d += 2) await touch(cdp, "touchMove", p.x + d, p.y);
  await touch(cdp, "touchCancel");
  expect(await jog("cancelled")).toBe(1200);
});

// − / + (S2): ONE step per press from the SHOWN value — a value handed over
// stays shown (muted) until its echo, so three presses inside one status
// interval are three steps; a held key repeats nothing; a step never moves
// a value the wrong way from outside the bar's range.
const lowerFeed = (page: Page) => speeds(page).getByRole("button", { name: "Lower feed override", exact: true });
const raiseFeed = (page: Page) => speeds(page).getByRole("button", { name: "Raise feed override", exact: true });

test("+ three times inside one status interval sends three steps; the value reads muted until its echo", async ({ page }) => {
  await open(page);
  const plus = raiseFeed(page);
  await plus.click();
  await plus.click();
  await plus.click();
  await expect.poll(sent).toEqual([1.05, 1.1, 1.15].map(scale => expect.objectContaining({ cmd: "set_feed_override", scale })));
  await expect(feedRowText(page)).toHaveText("115 %");
  await expect(feedRowText(page), "handed over, not yet echoed").toHaveClass(/text-muted/);
  await ctl({ op: "status_delta", data: { feed_override: 1.05 } });
  await expect(feedRowText(page), "an older echo changes nothing").toHaveText("115 %");
  await ctl({ op: "status_delta", data: { feed_override: 1.15 } });
  await expect(feedRowText(page)).not.toHaveClass(/text-muted/);
  await expect(feedRowText(page), "away from 100 % it warns").toHaveClass(/warn/);
});

test("a value never echoed shows the status again after the hold", async ({ page }) => {
  await open(page);
  await lowerFeed(page).click();
  await expect(feedRowText(page)).toHaveText("95 %");
  await expect(feedRowText(page), "the status again after 1 s").toHaveText("100 %", { timeout: 3000 });
});

test("a held Enter on + is one step: a key repeat is no new press", async ({ page }) => {
  await open(page);
  const plus = raiseFeed(page);
  await plus.focus();
  await page.keyboard.down("Enter");
  for (let i = 0; i < 4; i++) await page.keyboard.down("Enter");   // auto-repeat: keydown with repeat
  await page.keyboard.up("Enter");
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 })]);
  expect(await sentBeforeReset(page)).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 })]);
});

test("from 10 % rapid (under the bar) − changes nothing and + goes to 25 %", async ({ page }) => {
  await open(page);
  await ctl({ op: "status_delta", data: { rapid_override: 0.1 } });
  await expect(rapidRow(page)).toHaveText("10 %");
  await speeds(page).getByRole("button", { name: "Lower rapid override", exact: true }).click();
  await speeds(page).getByRole("button", { name: "Raise rapid override", exact: true }).click();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_rapid_override", scale: 0.25 })]);
});

test("jog speed + is one step of 5 % of its maximum and sends nothing", async ({ page }) => {
  await open(page);
  const readout = rowOf(page, "Jog speed").locator(".rateValue");
  const before = Number((await readout.textContent())!.trim().split(" ")[0]);
  const max = Number(await speeds(page).getByRole("slider", { name: "Jog speed", exact: true }).getAttribute("max")) * 60;
  await speeds(page).getByRole("button", { name: "Raise jog speed", exact: true }).click();
  const step = max * 0.05;
  const expected = Math.round(Math.min(max, (Math.floor(before / step + 1e-6) + 1) * step));
  await expect(readout).toHaveText(new RegExp(`^${expected} `));
  expect(await sent(), "a preselection sends nothing").toEqual([]);
});

// A second action during a drag (Codex R728 MT-I185): − / + and the reset
// end the slider's gesture for good — from its start, before its first
// step — and step from the row's value (the status or the value handed
// over), never from the drag's draft; the gesture's own release or cancel
// hands nothing over afterwards.
for (const end of ["touchCancel", "touchEnd"] as const) {
  test(`Enter on a focused + during a touch drag steps from the row's value; the drag's ${end} hands nothing over`, async ({ page }) => {
    const cdp = await open(page);
    const s = feed(page);
    await raiseFeed(page).focus();
    const p = await upperQuarter(s);
    await touch(cdp, "touchStart", p.x, p.y);
    for (let d = 6; d <= 60; d += 6) await touch(cdp, "touchMove", p.x + d, p.y);
    await expect(s, "the draft").not.toHaveValue("100");
    await page.keyboard.press("Enter");
    await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 })]);
    await expect(feedRowText(page), "the step, not the draft").toHaveText("105 %");
    for (let d = 66; d <= 90; d += 6) await touch(cdp, "touchMove", p.x + d, p.y);
    expect(Number(await s.inputValue()), "the drag is over: no draft past the step").toBeLessThanOrEqual(105);
    await touch(cdp, end);
    expect(await sentBeforeReset(page), "only the step").toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 })]);
  });
}

test("Enter on a focused + right after a touch lands (no step yet) ends that gesture: its later drag hands nothing over", async ({ page }) => {
  const cdp = await open(page);
  const s = feed(page);
  await raiseFeed(page).focus();
  const p = await upperQuarter(s);
  await touch(cdp, "touchStart", p.x, p.y);
  await page.keyboard.press("Enter");
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 })]);
  for (let d = 6; d <= 60; d += 6) await touch(cdp, "touchMove", p.x + d, p.y);
  expect(Number(await s.inputValue()), "the gesture is over: no draft past the step").toBeLessThanOrEqual(105);
  await touch(cdp, "touchEnd");
  expect(await sentBeforeReset(page), "only the step").toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 })]);
});

// Codex R729 MT-I185 rest: the slider itself focused, a range key during a
// touch drag would step the DOM value and fire `change` in its own task — a
// hand-over mid-drag (1.65) and the drag's end a second one. The pointer owns
// the interaction until its release: the key steps nothing; a cancel hands
// nothing over, an end only the drag's value.
for (const end of ["touchCancel", "touchEnd"] as const) {
  test(`a range key on the focused slider during a touch drag steps nothing; the ${end} hands over ${end === "touchEnd" ? "only the drag's value" : "nothing"}`, async ({ page }) => {
    const cdp = await open(page);
    const s = feed(page);
    await s.focus();
    const p = await upperQuarter(s);
    await touch(cdp, "touchStart", p.x, p.y);
    for (let d = 6; d <= 60; d += 6) await touch(cdp, "touchMove", p.x + d, p.y);
    const v = Number(await s.inputValue());
    expect(v, "the draft").toBeGreaterThan(100);
    for (const key of ["ArrowRight", "ArrowUp", "End", "PageUp", "Home"]) await page.keyboard.press(key);
    await expect(s, "the keys stepped nothing").toHaveValue(String(v));
    await expect(feedRowText(page)).toHaveText(`${v} %`);
    await touch(cdp, end);
    expect(await sentBeforeReset(page), `the ${end}`).toEqual(end === "touchEnd"
      ? [expect.objectContaining({ cmd: "set_feed_override", scale: v / 100 })] : []);
  });
}

// ── Two pointers on one slider (Codex R733 MT-I192) ─────────────────────
// A mouse held still on the thumb and a finger dragging on the same slider:
// the mouse's release handed the finger's 1.25 over (both press orders,
// Chromium), the finger still captured. ONE pointer leads — the first — and
// hands over only its OWN value (R735: every pointer runs the row's own
// gesture, which knows its pointer). The end is read at a signal:
// a command of ANOTHER row (spindle ±) closes the list — never the feed
// row's own ± or reset, which end the slider's interaction themselves.
const raiseSpindle = (page: Page) => speeds(page).getByRole("button", { name: "Raise spindle override", exact: true });
const lowerSpindle = (page: Page) => speeds(page).getByRole("button", { name: "Lower spindle override", exact: true });
const feedScales = async () => (await sent()).filter(c => c.cmd === "set_feed_override").map(c => c.scale);
/** The feed commands handed over before a spindle command now sent. */
async function feedBeforeMarker(page: Page, which: "raise" | "lower"): Promise<unknown[]> {
  const n = (await sent()).filter(c => c.cmd === "set_spindle_override").length;
  await (which === "raise" ? raiseSpindle(page) : lowerSpindle(page)).click();
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "set_spindle_override").length).toBe(n + 1);
  return feedScales();
}

/** The thumb's centre at the slider's present value (client px). */
async function thumbCentre(s: Locator) {
  return s.evaluate(el => {
    const i = el as HTMLInputElement;
    const cs = getComputedStyle(i);
    const thumb = parseFloat(cs.getPropertyValue("--range-thumb")) || 16;
    const r = i.getBoundingClientRect();
    const padL = parseFloat(cs.paddingLeft) || 0, padR = parseFloat(cs.paddingRight) || 0;
    const frac = (Number(i.value) - Number(i.min)) / (Number(i.max) - Number(i.min));
    return { x: r.left + padL + thumb / 2 + frac * (r.width - padL - padR - thumb), y: r.top + r.height / 2 };
  });
}

/** After the overlap: a regular touch drag and a regular mouse drag each
 *  hand over exactly once. */
async function regularAfter(page: Page, cdp: CDPSession, before: unknown[]) {
  const s = feed(page);
  const p = await thumbCentre(s);
  await touch(cdp, "touchStart", p.x, p.y);
  for (let d = 6; d <= 36; d += 6) await touch(cdp, "touchMove", p.x + d, p.y);
  const t = Number(await s.inputValue());
  await touch(cdp, "touchEnd");
  await expect.poll(feedScales, "a regular touch drag, once").toEqual([...before, t / 100]);
  await ctl({ op: "status_delta", data: { feed_override: t / 100 } });
  await expect(s).toHaveValue(String(t));
  const q = await thumbCentre(s);
  await page.mouse.move(q.x, q.y);
  await page.mouse.down();
  await page.mouse.move(q.x - 30, q.y, { steps: 3 });
  const m = Number(await s.inputValue());
  expect(m).toBeLessThan(t);
  await page.mouse.up();
  await expect.poll(feedScales, "a regular mouse drag, once").toEqual([...before, t / 100, m / 100]);
}

for (const first of ["mouse", "touch"] as const) {
  test(`a mouse held still and a finger on the same slider (${first} first): the mouse's release hands nothing over, before and after the touch cancel`, async ({ page }) => {
    const cdp = await open(page);
    const s = feed(page);
    const p = await thumbCentre(s);
    await page.mouse.move(p.x, p.y);
    if (first === "mouse") { await page.mouse.down(); await touch(cdp, "touchStart", p.x, p.y); }
    else { await touch(cdp, "touchStart", p.x, p.y); await page.mouse.down(); }
    for (let d = 6; d <= 60; d += 6) await touch(cdp, "touchMove", p.x + d, p.y);
    // the mouse led: the finger moved nothing; the finger led: the row shows it
    if (first === "mouse") await expect(feedRowText(page), "the finger is ignored").toHaveText("100 %");
    else await expect(feedRowText(page), "the finger leads").not.toHaveText("100 %");
    await page.mouse.up();
    expect(await feedBeforeMarker(page, "raise"), "the mouse's release").toEqual([]);
    await touch(cdp, "touchCancel");
    expect(await feedBeforeMarker(page, "lower"), "and after the touch cancel").toEqual([]);
    await expect(feedRowText(page)).toHaveText("100 %");
    await regularAfter(page, cdp, []);
  });
}

// The second pointer MOVES: it neither changes nor takes over the first
// one's draft.
test("a mouse drag leads: a finger dragging on the same slider changes nothing, the mouse's release hands its own value over once", async ({ page }) => {
  const cdp = await open(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 30, p.y, { steps: 3 });
  const m = Number(await s.inputValue());
  expect(m).toBeGreaterThan(100);
  await touch(cdp, "touchStart", p.x + 30, p.y);
  for (let d = 6; d <= 60; d += 6) await touch(cdp, "touchMove", p.x + 30 + d, p.y);
  await expect(feedRowText(page), "the row keeps the mouse's value").toHaveText(`${m} %`);
  await page.mouse.up();
  expect(await feedBeforeMarker(page, "raise"), "the mouse's own value, once").toEqual([m / 100]);
  await touch(cdp, "touchEnd");
  expect(await feedBeforeMarker(page, "lower"), "the ignored finger's end hands nothing over").toEqual([m / 100]);
});

test("a touch drag leads: a mouse dragging on the same slider changes nothing, the touch end hands the finger's value over once, the mouse's release nothing", async ({ page }) => {
  const cdp = await open(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await touch(cdp, "touchStart", p.x, p.y);
  for (let d = 6; d <= 60; d += 6) await touch(cdp, "touchMove", p.x + d, p.y);
  const t = Number(await s.inputValue());
  expect(t, "the finger's draft").toBeGreaterThan(100);
  const q = await thumbCentre(s);
  await page.mouse.move(q.x, q.y);
  await page.mouse.down();
  await page.mouse.move(q.x - 40, q.y, { steps: 4 });
  await expect(feedRowText(page), "the row keeps the finger's value").toHaveText(`${t} %`);
  await touch(cdp, "touchEnd");
  await expect.poll(feedScales, "the finger's value, once").toEqual([t / 100]);
  await page.mouse.move(q.x - 60, q.y, { steps: 2 });
  await page.mouse.up();
  expect(await feedBeforeMarker(page, "raise"), "the stray mouse's release hands nothing over").toEqual([t / 100]);
});

// ── A release lost on another page (Codex R734 MT-I193) ─────────────────
// A pen (or a mouse) pressed on this page, the window changed, the release
// on the other page — this page never sees it. The native path kept a record
// of the lost release that blocked every press of the OTHER device until the
// same pen pressed again. Every pointer runs the row's own gesture now: the
// focus loss ends the press as a cancel (nothing handed over), no record
// stays, a fresh press of any pointer hands over once, and the old pointer's
// late events take nothing. Headless Chromium moves neither the focus nor
// the visibility between two pages (probe 2026-12-20: `bringToFront` left
// both focused and visible), so the window's `blur` is dispatched; the
// release itself goes to the OTHER page through CDP and this page provably
// never sees it. Mouse and pen both through CDP (Input.dispatchMouseEvent),
// so no tracked button state of Playwright's mouse sends a stale button.
type Pointer = "mouse" | "pen";

async function otherPage(page: Page) {
  const other = await page.context().newPage();
  await other.setContent("<p>Another tab</p>");
  await page.bringToFront();
  // every release this page sees, by pointer
  await page.evaluate(() => {
    const w = window as unknown as { __ups: string[] };
    w.__ups = [];
    window.addEventListener("pointerup", e => w.__ups.push(`${e.pointerType}${e.pointerId}`), true);
  });
  return { other, otherCdp: await page.context().newCDPSession(other) };
}

const ups = (page: Page) => page.evaluate(() => (window as unknown as { __ups: string[] }).__ups);

/** A mouse or a pen through CDP on one page: press, move with the button
 *  (the pen's tip) down, release, or hover with nothing pressed. */
async function ptr(cdp: CDPSession, who: Pointer, type: "press" | "move" | "release" | "hover", x: number, y: number) {
  const send = (t: string, button: string, buttons: number) => cdp.send("Input.dispatchMouseEvent",
    { type: t as "mouseMoved", pointerType: who, x, y, button: button as "left", buttons, clickCount: t === "mouseMoved" ? 0 : 1 });
  if (type === "press") { await send("mouseMoved", "none", 0); await send("mousePressed", "left", 1); }
  else if (type === "move") await send("mouseMoved", "left", 1);
  else if (type === "hover") await send("mouseMoved", "none", 0);
  else await send("mouseReleased", "left", 0);
}

/** A pointer pressed on the thumb and moved by `dx` in four steps — still
 *  down; returns where it stands and the row's draft. */
async function pressAndMove(page: Page, cdp: CDPSession, who: Pointer, dx: number, from?: { x: number; y: number }) {
  const p = from ?? await thumbCentre(feed(page));
  await ptr(cdp, who, "press", p.x, p.y);
  for (let i = 1; i <= 4; i++) await ptr(cdp, who, "move", p.x + (dx * i) / 4, p.y);
  return { x: p.x + dx, y: p.y, v: Number(await feed(page).inputValue()) };
}

/** A whole drag on THIS page from the thumb by `dx`: its draft at the release. */
async function drag(page: Page, cdp: CDPSession, who: Pointer, dx: number) {
  const at = await pressAndMove(page, cdp, who, dx);
  await ptr(cdp, who, "release", at.x, at.y);
  return at.v;
}

/** The late events of a pointer whose gesture is over: a hover across the
 *  whole bar (nothing pressed). */
async function hoverAcross(page: Page, cdp: CDPSession, who: Pointer) {
  const b = (await feed(page).boundingBox())!;
  for (const f of [0.1, 0.5, 0.9]) await ptr(cdp, who, "hover", b.x + b.width * f, b.y + b.height / 2);
}

for (const [first, second] of [["pen", "mouse"], ["mouse", "pen"]] as const) {
  test(`a ${first} released on another page after the window changed: nothing handed over, a ${second} here at once hands over once, the ${first} too`, async ({ page }) => {
    const cdp = await open(page);
    const { other, otherCdp } = await otherPage(page);
    const s = feed(page);
    const at = await pressAndMove(page, cdp, first, 45);
    expect(at.v, `the ${first} leads`).toBeGreaterThan(100);
    await page.evaluate(() => window.dispatchEvent(new Event("blur")));   // the window changed
    await ptr(otherCdp, first, "release", at.x, at.y);                     // released THERE
    expect(await ups(page), `this page saw no release of the ${first}`).toEqual([]);
    await expect(feedRowText(page), "the focus loss dropped the draft").toHaveText("100 %");
    // at once, before the old pointer shows up here again: the other device
    const v = await drag(page, cdp, second, 40);
    expect(v, `the ${second} drags`).toBeGreaterThan(100);
    await expect.poll(feedScales, `the ${second}'s value, once — nothing of the ${first}`).toEqual([v / 100]);
    await ctl({ op: "status_delta", data: { feed_override: v / 100 } });
    await expect(s).toHaveValue(String(v));
    await hoverAcross(page, cdp, first);
    await expect(feedRowText(page), `the ${first}'s late moves took nothing`).toHaveText(`${v} %`);
    const w = await drag(page, cdp, first, -40);
    expect(w).toBeLessThan(v);
    await expect.poll(feedScales, `and the ${first} again, once`).toEqual([v / 100, w / 100]);
    expect(await feedBeforeMarker(page, "raise"), "nothing else").toEqual([v / 100, w / 100]);
    await other.close();
  });
}

// No focus change at all (a browser that sends no `blur`): the old pointer
// still holds the slider until it shows up here with its button up — then
// its gesture ends as a cancel (Chromium releases the capture at that move;
// the slider's own rule holds where a browser does not) and the other device
// hands over once.
for (const [first, second] of [["pen", "mouse"], ["mouse", "pen"]] as const) {
  test(`a ${first} released on another page without a focus change ends at its next move here: nothing handed over, then a ${second} once`, async ({ page }) => {
    const cdp = await open(page);
    const { other, otherCdp } = await otherPage(page);
    const at = await pressAndMove(page, cdp, first, 45);
    expect(at.v).toBeGreaterThan(100);
    await ptr(otherCdp, first, "release", at.x, at.y);
    expect(await ups(page)).toEqual([]);
    await ptr(cdp, first, "hover", at.x + 10, at.y);
    await expect(feedRowText(page), "its move with the button up ended it").toHaveText("100 %");
    const v = await drag(page, cdp, second, 40);
    expect(v).toBeGreaterThan(100);
    await expect.poll(feedScales, `the ${second}'s value, once`).toEqual([v / 100]);
    expect(await feedBeforeMarker(page, "raise"), "nothing else").toEqual([v / 100]);
    await other.close();
  });
}

// The pen added while a finger leads (Codex R734: "the lost second pen"): it
// is ignored, the finger's cancel hands nothing over, the window changes and
// the pen is released on the other page — then a mouse here and a finger
// here each hand over once.
test("a pen pressed while a finger leads and released on another page: nothing handed over, then a mouse and a finger here, once each", async ({ page }) => {
  const cdp = await open(page);
  const { other, otherCdp } = await otherPage(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await touch(cdp, "touchStart", p.x, p.y);
  for (let d = 6; d <= 36; d += 6) await touch(cdp, "touchMove", p.x + d, p.y);
  const t = Number(await s.inputValue());
  expect(t, "the finger leads").toBeGreaterThan(100);
  const pen = await pressAndMove(page, cdp, "pen", -50, { x: p.x + 36, y: p.y });
  await expect(feedRowText(page), "the pen is ignored").toHaveText(`${t} %`);
  await touch(cdp, "touchCancel");
  await expect(feedRowText(page), "the cancel dropped the finger's draft").toHaveText("100 %");
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  await ptr(otherCdp, "pen", "release", pen.x, pen.y);
  expect((await ups(page)).filter(u => u.startsWith("pen")), "no release of the pen here").toEqual([]);
  const m = await drag(page, cdp, "mouse", 40);
  expect(m).toBeGreaterThan(100);
  await expect.poll(feedScales, "the mouse, once — nothing of the finger or the pen").toEqual([m / 100]);
  await ctl({ op: "status_delta", data: { feed_override: m / 100 } });
  await expect(s).toHaveValue(String(m));
  const q = await thumbCentre(s);
  await touch(cdp, "touchStart", q.x, q.y);
  for (let d = 6; d <= 30; d += 6) await touch(cdp, "touchMove", q.x - d, q.y);
  const f = Number(await s.inputValue());
  expect(f).toBeLessThan(m);
  await touch(cdp, "touchEnd");
  await expect.poll(feedScales, "and the finger, once").toEqual([m / 100, f / 100]);
  await other.close();
});

// Two pointers that are not touch pressed on the slider together, both on
// this page, read only after both let go (a click elsewhere mid-gesture would
// take the slider's focus — a cancel by itself). Each value is its own
// pointer's (the gesture reads that pointer's coordinates; no browser event
// without a pointer is taken), so nothing is ambiguous: ONE hand-over, the
// leading pointer's own value. Pen first: Chromium keeps both captures — the
// pen leads, the mouse changes nothing. Mouse first: Chromium moves the
// capture to the pen at its press (probe 2026-12-20) — the mouse's gesture is
// over unseen (nothing of it handed over), the pen leads from there.
test("a pen and then a mouse pressed together: the pen leads and hands its own value over once, the mouse nothing", async ({ page }) => {
  const cdp = await open(page);
  const pen = await pressAndMove(page, cdp, "pen", 40);
  expect(pen.v, "the pen's draft").toBeGreaterThan(100);
  const mouse = await pressAndMove(page, cdp, "mouse", -70, { x: pen.x, y: pen.y });
  await expect(feedRowText(page), "the row keeps the pen's value").toHaveText(`${pen.v} %`);
  await ptr(cdp, "mouse", "release", mouse.x, mouse.y);
  await ptr(cdp, "pen", "release", pen.x, pen.y);
  await expect.poll(feedScales, "the pen's own value, once").toEqual([pen.v / 100]);
  expect(await feedBeforeMarker(page, "raise"), "nothing of the mouse").toEqual([pen.v / 100]);
});

test("a mouse and then a pen pressed together: the mouse hands nothing over, the pen's own value goes once", async ({ page }) => {
  const cdp = await open(page);
  const mouse = await pressAndMove(page, cdp, "mouse", 40);
  expect(mouse.v, "the mouse's draft").toBeGreaterThan(100);
  const pen = await pressAndMove(page, cdp, "pen", -70, { x: mouse.x, y: mouse.y });
  await ptr(cdp, "pen", "release", pen.x, pen.y);
  await ptr(cdp, "mouse", "move", mouse.x + 20, mouse.y);
  await ptr(cdp, "mouse", "release", mouse.x + 20, mouse.y);
  const sentNow = await feedBeforeMarker(page, "raise");
  expect(sentNow, "ONE hand-over").toHaveLength(1);
  expect(sentNow[0], "the pen's own value, never the mouse's").toBe(pen.v / 100);
  expect(pen.v, "the pen dragged below the start").toBeLessThan(100);
});
