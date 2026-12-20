import { test, expect, type Page, type Locator, type CDPSession } from "./test";
import { ctl } from "./ctl";
import { PROFILES, VIEWPORTS, openLayout, setLayoutState, settleLayout, type LayoutViewport } from "./layout-fixtures";

// The slider's own touch gesture (speeds plan v5 S1, 2026-12-20). A native
// range froze a touch drag for ~15 px headless (~32 px on the machine's
// touchscreen) and then jumped several steps; a tap jumped to the finger and
// sent it. The override and jog sliders are `relative`: a touch drag counts
// whole steps from the shown value from the first step on, a tap leaves the
// value, the release sends ONE change, a cancel or a gate loss sends nothing.
// A mouse keeps the native input. Real touch through CDP
// (Input.dispatchTouchEvent), never a synthetic DOM event.

test.use({ hasTouch: true });

const DESKTOP = VIEWPORTS.find(v => v.name === "desktop")!;
const TOUCH = VIEWPORTS.find(v => v.name === "touch-landscape")!;
const PORTRAIT = VIEWPORTS.find(v => v.name === "touch-portrait")!;
const XYZ = PROFILES[0]!;
const QUIET = ["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat", "save_settings"];
type Cmd = { cmd: string; [k: string]: unknown };
const sent = async (): Promise<Cmd[]> => ((await ctl({ op: "lastCmds" })).cmds as Cmd[])
  .filter(c => !QUIET.includes(c.cmd)).map(({ req_id: _, ...c }) => c as Cmd);
const overrides = (page: Page) => page.locator('[data-strip="overrides"]');
const feed = (page: Page) => overrides(page).getByRole("slider", { name: "Feed override", exact: true });
const feedRowText = (page: Page) => overrides(page).locator(".ovrCol")
  .filter({ has: page.getByRole("slider", { name: "Feed override", exact: true }) }).locator(".val-slot");
const resetFeed = (page: Page) => overrides(page).getByRole("button", { name: "Reset feed override to 100 %", exact: true });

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

/** A point on the slider a quarter from its TOP (a vertical .vSlider: top =
 *  max) — off the thumb at 100 %, where a native tap jumps the value. */
async function upperQuarter(s: Locator) {
  const b = (await s.boundingBox())!;
  return { x: b.x + b.width / 2, y: b.y + b.height * 0.25 };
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
    await touch(cdp, "touchMove", p.x, p.y + d);   // down = lower on a .vSlider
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
  const r = (await resetFeed(page).boundingBox())!;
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
  for (let d = 2; d <= 20; d += 2) await touch(cdp, "touchMove", p.x, p.y + d);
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
  for (let d = 2; d <= 20; d += 2) await touch(cdp, "touchMove", p.x, p.y + d);
  await expect(s).not.toHaveValue("100");
  await ctl({ op: "status_delta", data: { feed_override_enabled: false } });
  await expect(s).toBeDisabled();
  await expect(s, "the draft discarded").toHaveValue("100");
  await ctl({ op: "status_delta", data: { feed_override_enabled: true } });
  await expect(s).toBeEnabled();
  for (let d = 22; d <= 40; d += 2) await touch(cdp, "touchMove", p.x, p.y + d);
  await touch(cdp, "touchEnd");
  await expect(s).toHaveValue("100");
  expect(await sentBeforeReset(page)).toEqual([]);
});

test("a mouse keeps the native slider: a press sets the value at the pointer, the release sends it", async ({ page }) => {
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
  await expect(s, "the native jump to the pointer").not.toHaveValue("100");
  const v = Number(await s.inputValue());
  expect(v).toBeGreaterThan(100);
  await page.mouse.up();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: v / 100 })]);
});

// Off-grid starts (MT720-01, Codex R727 MT727-05): an external rapid override
// off the 25 % grid. The row shows the machine's value, the drag counts whole
// steps on the grid from there: ±1 px and a move across the bar keep it, one
// step down from 90 shows 75 and back shows 90 again (nothing sent), from 10
// a step outward changes nothing and the first inward step shows 25.
const rapid = (page: Page) => overrides(page).getByRole("slider", { name: "Rapid override", exact: true });
const rapidRow = (page: Page) => overrides(page).locator(".ovrCol")
  .filter({ has: page.getByRole("slider", { name: "Rapid override", exact: true }) }).locator(".val-slot");
const resetRapid = (page: Page) => overrides(page).getByRole("button", { name: "Reset rapid override to 100 %", exact: true });

/** One grid step of the rapid bar in CSS px: the bar's travel (its length
 *  less the thumb, as MachineSlider measures it) over its three steps. */
async function rapidStepPx(page: Page): Promise<number> {
  return rapid(page).evaluate(el => {
    const thumb = parseFloat(getComputedStyle(el).getPropertyValue("--range-thumb")) || 0;
    return (el.getBoundingClientRect().height - thumb) / 3;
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
  for (const [dx, dy, what] of [[0, 1, "1 px down"], [0, -1, "1 px up"], [6, 0, "across"], [0, 0, "back"]] as const) {
    await touch(cdp, "touchMove", p.x + dx, p.y + dy);
    await expect(rapidRow(page), what).toHaveText("90 %");
  }
  await touch(cdp, "touchMove", p.x, p.y + stepPx * 1.25);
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
  await touch(cdp, "touchMove", p.x, p.y + stepPx * 1.25);
  await expect(rapidRow(page), "outward: below the bar's minimum").toHaveText("10 %");
  await touch(cdp, "touchMove", p.x, p.y);
  await expect(rapidRow(page)).toHaveText("10 %");
  expect(await sent(), "nothing while the finger moves").toEqual([]);
  await touch(cdp, "touchMove", p.x, p.y - stepPx * 1.25);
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
  for (const [dx, dy, what] of [[0, 1, "1 px down"], [0, -1, "1 px up"], [6, 0, "across"], [0, 0, "back"]] as const) {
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
    for (let d = 2; d <= 20; d += 2) await touch(cdp, "touchMove", p.x, p.y + d);
    await expect(s).not.toHaveValue("100");
    await setLayoutState(page, XYZ, state);
    await expect(s).toBeDisabled();
    await expect(s, "the draft discarded").toHaveValue("100");
    await setLayoutState(page, XYZ, "homed");
    await ctl({ op: "status_delta", data: { feed_override: 1, feed_override_enabled: true } });
    await expect(s).toBeEnabled();
    for (let d = 22; d <= 40; d += 2) await touch(cdp, "touchMove", p.x, p.y + d);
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
  const s = page.locator('[data-strip="jog"]').getByRole("slider", { name: "Jog speed", exact: true });
  await s.scrollIntoViewIfNeeded();
  await expect(s).toBeEnabled();
  const readout = page.locator('[data-strip="jog"] .jogSpeedVal .val-slot').first();
  const before = (await readout.textContent())!.trim();
  const b = (await s.boundingBox())!;
  const p = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  await touch(cdp, "touchStart", p.x, p.y);
  await expect(readout, "no jump to the finger").toHaveText(before);
  for (let d = 1; d <= 10; d++) await touch(cdp, "touchMove", p.x, p.y - d);   // up = faster
  const during = (await readout.textContent())!.trim();
  expect(Number(during), `the readout follows the draft: ${before} → ${during}`).toBeGreaterThan(Number(before));
  await expect(s).toHaveAttribute("aria-valuetext", new RegExp(`^${during} `));
  await touch(cdp, "touchEnd");
  await expect(readout, "the release keeps the value").toHaveText(during);
  expect(await sent(), "a preselection sends nothing").toEqual([]);
});
