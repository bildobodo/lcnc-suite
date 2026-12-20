import { test, expect, type Page, type Locator, type CDPSession } from "./test";
import { ctl } from "./ctl";
import { PROFILES, VIEWPORTS, openLayout, setLayoutState, settleLayout, type LayoutViewport } from "./layout-fixtures";

// The slider's own touch gesture (speeds plan v5 S1, 2026-12-20) and the
// Speeds rate rows (S2). A native range froze a touch drag for ~15 px
// headless (~32 px on the machine's touchscreen) and then jumped several
// steps; a tap jumped to the finger and sent it. The override and jog
// sliders are `relative`: a touch drag counts whole steps from the shown
// value from the first step on, a tap leaves the value, the release sends
// ONE change, a cancel or a gate loss sends nothing. A mouse keeps the native
// input. The bars lie horizontal (variant C): right = higher. Real touch
// through CDP (Input.dispatchTouchEvent), never a synthetic DOM event.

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
// a native press hands over only its OWN input. The end is read at a signal:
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

// The second pointer MOVES: its native events neither change nor take over
// the first one's draft.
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
