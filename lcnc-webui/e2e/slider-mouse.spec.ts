import { test, expect, type Page, type Locator } from "./test";
import { ctl } from "./ctl";
import { PROFILES, VIEWPORTS, openLayout, settleLayout } from "./layout-fixtures";

// A rate row's slider under the MOUSE (speeds S1–S3, Codex R728 MT-I183 /
// MT-I184, Fable F1; R735): the mouse runs the row's own gesture like the
// finger — the browser's slider takes no part — and the row holds what it
// drags only for the drag: a drag that ends without a change leaves the row
// to the status again, and a lock during the drag sends nothing, not at the
// lock and not at the release, also when the lock lifts before the release.
// Outcomes only — what was handed over and what the row shows next — never
// the browser's event order. Mouse and keyboard only: this file runs in the
// Firefox core too (no touch call here — e2e/test.ts throws on one under
// BiDi).

const DESKTOP = VIEWPORTS.find(v => v.name === "desktop")!;
const XYZ = PROFILES[0]!;
const QUIET = ["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat", "save_settings"];
type Cmd = { cmd: string; [k: string]: unknown };
const sent = async (): Promise<Cmd[]> => ((await ctl({ op: "lastCmds" })).cmds as Cmd[])
  .filter(c => !QUIET.includes(c.cmd)).map(({ req_id: _, ...c }) => c as Cmd);
const speeds = (page: Page) => page.locator('[data-strip="speeds"]');
const feed = (page: Page) => speeds(page).getByRole("slider", { name: "Feed override", exact: true });
const feedRowText = (page: Page) => speeds(page).locator(".rateRow")
  .filter({ has: page.getByRole("slider", { name: "Feed override", exact: true }) }).locator(".rateValue");
const raiseFeed = (page: Page) => speeds(page).getByRole("button", { name: "Raise feed override", exact: true });
const resetFeed = (page: Page) => speeds(page).getByRole("button", { name: "Reset feed override to 100 %", exact: true });

const OFF = "Feed override off (M49/M50 P0) — M48 or M50 turns it on";
const UNREAD = "Feed override not read yet — wait for the status";
/** The explainers of the feed row's locked −, + and reset with that reason. */
const feedWhy = (page: Page, reason: string) => speeds(page).getByRole("button",
  { name: `Why is this unavailable? ${reason}`, exact: true });

async function open(page: Page) {
  await openLayout(page, XYZ, DESKTOP);
  await ctl({ op: "status_delta", data: { feed_override: 1, feed_override_enabled: true, spindle_override: 1,
    spindle_override_enabled: true, rapid_override: 1 } });
  await settleLayout(page);
  await feed(page).scrollIntoViewIfNeeded();
  await expect(feed(page)).toBeEnabled();
  await expect(feed(page)).toHaveValue("100");
  await ctl({ op: "clearCmds" });
}

/** The thumb's centre at the slider's present value (client px): the press
 *  lands ON the thumb, where an operator grabs it. */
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

/** Everything handed over before a marker: the reset's own command closes the
 *  list, so "nothing else" is read after a signal, never after a fixed wait. */
async function sentBeforeReset(page: Page): Promise<Cmd[]> {
  await resetFeed(page).click();
  await expect.poll(async () => (await sent()).at(-1)).toEqual(expect.objectContaining({ cmd: "set_feed_override", scale: 1 }));
  return (await sent()).slice(0, -1);
}

/** The feed override commands alone (a window blur also stops the jogs). */
const overrides = async (): Promise<Cmd[]> => (await sent()).filter(c => c.cmd === "set_feed_override");
const scales = async () => (await overrides()).map(c => c.scale);
const spindleRowText = (page: Page) => speeds(page).locator(".rateRow")
  .filter({ has: page.getByRole("slider", { name: "Spindle override", exact: true }) }).locator(".rateValue");

test("a mouse drag back to its start sends nothing and leaves the row to the status: the next status shows, + steps from it", async ({ page }) => {
  await open(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  await expect(s, "the drag moved the value").not.toHaveValue("100");
  await page.mouse.move(p.x, p.y, { steps: 5 });
  await expect(s, "back at the start").toHaveValue("100");
  await page.mouse.up();
  expect(await sentBeforeReset(page), "a drag back to its start hands nothing over").toEqual([]);
  await ctl({ op: "status_delta", data: { feed_override: 0.65 } });
  await expect(feedRowText(page), "the row follows the next status").toHaveText("65 %");
  await expect(s).toHaveValue("65");
  await ctl({ op: "clearCmds" });
  await raiseFeed(page).click();
  await expect.poll(sent, "+ steps from the status, not from the drag").toEqual([
    expect.objectContaining({ cmd: "set_feed_override", scale: 0.7 })]);
});

for (const reopen of ["after", "before"] as const) {
  test(`a lock during a mouse drag hands nothing over — not at the lock, not at the release (reopened ${reopen} the release)`, async ({ page }) => {
    await open(page);
    const s = feed(page);
    const p = await thumbCentre(s);
    await page.mouse.move(p.x, p.y);
    await page.mouse.down();
    await page.mouse.move(p.x + 50, p.y, { steps: 5 });
    await expect(s, "the drag moved the value").not.toHaveValue("100");
    await ctl({ op: "status_delta", data: { feed_override_enabled: false } });
    await expect(s).toBeDisabled();
    if (reopen === "before") {
      await ctl({ op: "status_delta", data: { feed_override_enabled: true } });
      await expect(s).toBeEnabled();
      await page.mouse.move(p.x + 60, p.y, { steps: 3 });
      await page.mouse.up();
    } else {
      await page.mouse.up();
      await ctl({ op: "status_delta", data: { feed_override_enabled: true } });
      await expect(s).toBeEnabled();
    }
    await expect(feedRowText(page), "the row shows the status").toHaveText("100 %");
    await expect(s).toHaveValue("100");
    expect(await sentBeforeReset(page), "the locked drag hands nothing over").toEqual([]);
  });
}

test("a mouse drag that changes the value hands it over once at the release", async ({ page }) => {
  await open(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  const v = Number(await s.inputValue());
  expect(v).toBeGreaterThan(100);
  await expect(feedRowText(page), "the row follows the drag").toHaveText(`${v} %`);
  expect(await sent(), "nothing during the drag").toEqual([]);
  await page.mouse.up();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: v / 100 })]);
});

// Codex R729 MT-I185 rest: a range key while the mouse holds the slider
// stepped the DOM value and fired `change` at once — 1.65 handed over with
// the button down, then the drag's end (1.40) a second time. The pointer owns
// the interaction until its release: the key steps nothing, nothing goes out
// before the release, then the drag's value once.
test("a range key while the mouse holds the slider steps nothing; the release hands over only the drag's value", async ({ page }) => {
  await open(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  const v = Number(await s.inputValue());
  expect(v).toBeGreaterThan(100);
  for (const key of ["ArrowRight", "ArrowUp", "PageUp", "End", "Home"]) await page.keyboard.press(key);
  await expect(s, "the keys stepped nothing").toHaveValue(String(v));
  await page.mouse.move(p.x + 30, p.y, { steps: 3 });
  const w = Number(await s.inputValue());
  expect(w, "the drag goes on").toBeLessThan(v);
  expect(await sent(), "nothing while the button is down").toEqual([]);
  await page.mouse.up();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: w / 100 })]);
  // without a pointer the keyboard keeps the slider
  await ctl({ op: "status_delta", data: { feed_override: w / 100 } });
  await expect(s).toHaveValue(String(w));
  await ctl({ op: "clearCmds" });
  await page.keyboard.press("ArrowRight");
  await expect.poll(sent, "a key alone steps and hands over").toEqual([
    expect.objectContaining({ cmd: "set_feed_override", scale: (w + 5) / 100 })]);
});

// Codex R729 MT-I187: a locked row's 100 % looked open while its − / slider /
// + were dimmed, and its click went nowhere. It is locked with the row and
// says why; once the row opens again it sends exactly one 1.0.
test("a locked override row's 100 % is dimmed with the row's reason and sends nothing; reopened it sends one 1.0", async ({ page }) => {
  await open(page);
  await ctl({ op: "status_delta", data: { feed_override: 0.65 } });
  await expect(feedRowText(page)).toHaveText("65 %");
  await ctl({ op: "status_delta", data: { feed_override_enabled: false } });
  await expect(feed(page)).toBeDisabled();
  await expect(resetFeed(page)).toBeDisabled();
  const why = feedWhy(page, OFF);
  await expect(why).toHaveCount(3);   // −, + and the reset
  await why.last().click();
  await expect(page.locator(".btnHint")).toHaveText(OFF);
  await ctl({ op: "status_delta", data: { feed_override_enabled: true } });
  await expect(resetFeed(page)).toBeEnabled();
  expect(await sent(), "the locked reset sent nothing").toEqual([]);
  await resetFeed(page).click();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1 })]);
});

// Codex R730 MT-I189: the lock's reason comes from the RAW status value and
// its flag — never the shown (pending) value. "Off" with its way back only
// for a reported value whose flag reads false; a missing value or an unread
// flag says "not read yet" (a pending 100 % used to make a dropped factor
// read "off").
test("a locked feed row says off only for a reported value with its flag false; a missing flag or value says not read yet, also over a pending reset", async ({ page }) => {
  await open(page);
  await ctl({ op: "status_delta", data: { feed_override: 0.65, feed_override_enabled: null } });
  await expect(feedRowText(page)).toHaveText("65 %");
  await expect(feedWhy(page, UNREAD), "0.65 / no flag").toHaveCount(3);
  await expect(feedWhy(page, OFF)).toHaveCount(0);
  await ctl({ op: "status_delta", data: { feed_override_enabled: false } });
  await expect(feedWhy(page, OFF), "0.65 / false").toHaveCount(3);
  await ctl({ op: "status_delta", data: { feed_override_enabled: true } });
  await expect(resetFeed(page)).toBeEnabled();
  await ctl({ op: "clearCmds" });
  await resetFeed(page).click();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1 })]);
  await expect(feedRowText(page), "the reset pending").toHaveText("100 %");
  // the factor drops before the echo: locked, and not read — never "off"
  await ctl({ op: "status_delta", data: { feed_override: null } });
  // the reason and the still pending 100 % read in ONE frame (Codex R731):
  // the reason alone could also turn right after the hold ran out
  await expect.poll(() => page.evaluate(([unread, off]) => {
    const strip = document.querySelector('[data-strip="speeds"]')!;
    const row = [...strip.querySelectorAll(".rateRow")].find(r => r.querySelector('input[aria-label="Feed override"]'))!;
    const n = (reason: string) => strip.querySelectorAll(`[aria-label="Why is this unavailable? ${reason}"]`).length;
    return { text: row.querySelector(".rateValue")!.textContent, unread: n(unread), off: n(off) };
  }, [UNREAD, OFF] as const), { message: "the factor gone over a pending reset", intervals: [20] })
    .toEqual({ text: "100 %", unread: 3, off: 0 });
});

// R735 (Codex R734 MT-I193): the browser's slider takes no part in a mouse
// press on a rate row — no native `input` or `change` reaches the element,
// so nothing the browser does on its own (a focus change mid-drag, a release
// on another page) can hand a value over. The press focuses the slider like
// the native one did: a key after the release steps without another click.
// A click on the bar leaves the value (the row's drag is relative, like the
// finger's).
test("the browser's slider takes no part in a mouse press: no native input or change, the press focuses, a click on the bar sends nothing", async ({ page }) => {
  await open(page);
  const s = feed(page);
  await s.evaluate(el => {
    const w = window as unknown as { __native?: string[] };
    w.__native = [];
    for (const t of ["input", "change"]) el.addEventListener(t, () => w.__native!.push(t));
  });
  const native = () => page.evaluate(() => (window as unknown as { __native?: string[] }).__native);
  const b = (await s.boundingBox())!;
  await page.mouse.click(b.x + b.width * 0.9, b.y + b.height / 2);
  await expect(s, "the press focused the slider").toBeFocused();
  await expect(s, "a click on the bar leaves the value").toHaveValue("100");
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  const v = Number(await s.inputValue());
  expect(v).toBeGreaterThan(100);
  await page.mouse.up();
  await expect.poll(scales, "the drag's value, once").toEqual([v / 100]);
  await page.keyboard.press("ArrowRight");
  await expect.poll(scales, "a key after the release, no click needed").toEqual([v / 100, (v + 5) / 100]);
  expect(await native(), "no native input or change at all").toEqual([]);
});

// Codex R731 MT-I190: Tab during a held mouse drag fired `change` BEFORE the
// focus left (the native drag) — Chromium handed 1.30 over at Tab and 1.10
// at the release, Firefox 1.25 at Tab. A pointer press hands over only at
// its own release; a focus loss ends it as a cancel. Read at a signal: Tab lands on + (the
// next control), Enter there sends its step — anything the Tab handed over
// would stand BEFORE it on the same connection.
test("Tab during a held mouse drag hands nothing over — not at the Tab, not at the release", async ({ page }) => {
  await open(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  await expect(s, "the drag moved the value").not.toHaveValue("100");
  await page.keyboard.press("Tab");
  await expect(raiseFeed(page), "Tab went on to +").toBeFocused();
  await expect(feedRowText(page), "the focus loss dropped the draft").toHaveText("100 %");
  await page.keyboard.press("Enter");
  await expect.poll(sent).toContainEqual(expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 }));
  expect(await sent(), "nothing before +'s step: the Tab handed nothing over").toEqual([
    expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 })]);
  await page.mouse.move(p.x + 20, p.y, { steps: 3 });
  await page.mouse.up();
  expect(await sentBeforeReset(page), "the release of the dead press handed nothing over").toEqual([
    expect.objectContaining({ cmd: "set_feed_override", scale: 1.05 })]);
});

// The other way a press dies: the window loses the focus (another window,
// another page) and the release goes elsewhere — never seen. Simulated: the
// window's `blur`, and the release swallowed before the slider's listener
// (a capture listener registered first). A drag back to its start fired no
// `change`; the row follows the next status, and an arrow key steps from it
// without a helper click (it used to show 100 and refuse the key).
test("a press whose focus left and whose release was lost: the row follows the status and a key steps from it", async ({ page }) => {
  await open(page);
  const s = feed(page);
  await page.evaluate(() => {
    const w = window as unknown as { __loseRelease?: boolean };
    window.addEventListener("pointerup", e => { if (w.__loseRelease) { w.__loseRelease = false; e.stopImmediatePropagation(); } }, true);
  });
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  await expect(s).not.toHaveValue("100");
  await page.mouse.move(p.x, p.y, { steps: 5 });
  await expect(s, "back at the start: no change").toHaveValue("100");
  await page.evaluate(() => window.dispatchEvent(new Event("blur")));
  await page.evaluate(() => { (window as unknown as { __loseRelease?: boolean }).__loseRelease = true; });
  await page.mouse.up();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __loseRelease?: boolean }).__loseRelease)).toBe(false);
  await ctl({ op: "status_delta", data: { feed_override: 0.65 } });
  await expect(feedRowText(page), "the row follows the status").toHaveText("65 %");
  await s.focus();
  await page.keyboard.press("ArrowRight");
  // the window's blur also stops the jogs (the app's focus-loss stop): only
  // the override commands count here
  await expect.poll(scales, "the key steps from the status").toEqual([0.7]);
  // the dead record of the lost release blocks no new press: a fresh drag
  // hands over once, a key after it once more (Codex R732)
  await ctl({ op: "status_delta", data: { feed_override: 0.7 } });
  await expect(feedRowText(page)).toHaveText("70 %");
  const q = await thumbCentre(s);
  await page.mouse.move(q.x, q.y);
  await page.mouse.down();
  await page.mouse.move(q.x + 40, q.y, { steps: 4 });
  const w = Number(await s.inputValue());
  expect(w).toBeGreaterThan(70);
  await page.mouse.up();
  await expect.poll(scales, "the fresh drag, once").toEqual([0.7, w / 100]);
  await page.keyboard.press("ArrowRight");
  await expect.poll(scales, "and a key from it").toEqual([0.7, w / 100, (w + 5) / 100]);
});

// Codex R735 Q735-3: the leading mouse moving with its main button up shows
// that its release was lost — the drag ends as a cancel, also while the
// browser still holds the capture (a REAL such move makes Chromium release
// the capture first, so the slider's own rule is held here with a move of
// the mouse's own id, `buttons: 0`, dispatched under the held capture).
test("a move of the leading mouse with its button up ends the drag as a cancel, its capture still held: the release hands nothing over", async ({ page }) => {
  await open(page);
  const s = feed(page);
  await s.evaluate(el => el.addEventListener("pointerdown", e => {
    (window as unknown as { __mouseId?: number }).__mouseId = (e as PointerEvent).pointerId;
  }, { once: true }));
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  await expect(s, "the drag moved the value").not.toHaveValue("100");
  const held = await s.evaluate((el, at) => {
    const id = (window as unknown as { __mouseId: number }).__mouseId;
    const before = el.hasPointerCapture(id);
    el.dispatchEvent(new PointerEvent("pointermove", { pointerId: id, pointerType: "mouse", buttons: 0,
      clientX: at.x, clientY: at.y, bubbles: true }));
    return before && el.hasPointerCapture(id);
  }, { x: p.x + 60, y: p.y });
  expect(held, "the capture was and is still held").toBe(true);
  await expect(feedRowText(page), "the drag ended as a cancel").toHaveText("100 %");
  await page.mouse.move(p.x + 70, p.y, { steps: 3 });
  await page.mouse.up();
  expect(await sentBeforeReset(page), "the release hands nothing over").toEqual([]);
});

// Codex R732 MT-I190 rest: a key used to END a dead press (Tab during the
// drag killed it) and start a key interaction — the drag, still pressed,
// then handed over at its release (Chromium: Shift alone → 1.10; ArrowRight
// → 1.05 and 1.10). A held slider's range key is its own step now, never the
// native path, and a dead press stays dead until its release. The end is
// read at a signal: an arrow key after the release steps exactly once.
for (const key of ["Shift", "ArrowRight"] as const) {
  test(`a dead mouse drag stays dead after a key (${key}): only the keys step, the release hands nothing over`, async ({ page }) => {
    await open(page);
    const s = feed(page);
    const p = await thumbCentre(s);
    await page.mouse.move(p.x, p.y);
    await page.mouse.down();
    await page.mouse.move(p.x + 50, p.y, { steps: 5 });
    await expect(s, "the drag moved the value").not.toHaveValue("100");
    await page.keyboard.press("Tab");
    await expect(raiseFeed(page), "Tab went on to +").toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(s, "back on the slider").toBeFocused();
    await page.keyboard.press(key);
    if (key === "ArrowRight") await expect.poll(scales, "the key steps from the row's value").toEqual([1.05]);
    await page.mouse.move(p.x + 60, p.y, { steps: 3 });
    await page.mouse.up();
    // the signal: a key after the release steps once from the row's value
    await page.keyboard.press(key === "ArrowRight" ? "ArrowLeft" : "ArrowRight");
    await expect.poll(scales, "only the keys handed over — the dead drag nothing").toEqual(key === "ArrowRight" ? [1.05, 1] : [1.05]);
    await expect(feedRowText(page)).toHaveText(key === "ArrowRight" ? "100 %" : "105 %");
  });
}

// Codex R732 MT-I191: a drag back to its start compared its value (100)
// with the row's value only — a status that changed during the drag (65)
// made the release hand 1.00 over and the next arrow 1.05. The start is
// where the thumb stood at the press: a drag back to it hands nothing over,
// the row follows the status. The status is adopted BEFORE the release (the
// row shows the draft then): a second row's value in the same frame says so.
test("a mouse drag back to its start hands nothing over when the status changed meanwhile: the row shows it, a key steps from it", async ({ page }) => {
  await open(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  await expect(s, "the drag moved the value").not.toHaveValue("100");
  await page.mouse.move(p.x, p.y, { steps: 5 });
  await expect(s, "back at the start").toHaveValue("100");
  await ctl({ op: "status_delta", data: { feed_override: 0.65, spindle_override: 0.8 } });
  await expect(spindleRowText(page), "the status frame was adopted").toHaveText("80 %");
  await expect(feedRowText(page), "the draft still shows while the button is down").toHaveText("100 %");
  await page.mouse.up();
  await expect(feedRowText(page), "the row follows the status").toHaveText("65 %");
  await s.focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(scales, "nothing at the release; the key from the status").toEqual([0.7]);
});

// The counter-check: a drag that ENDS away from its start hands its value
// over exactly once, also over a status that changed during it.
test("a mouse drag that ends away from its start hands its value over once, also when the status changed meanwhile", async ({ page }) => {
  await open(page);
  const s = feed(page);
  const p = await thumbCentre(s);
  await page.mouse.move(p.x, p.y);
  await page.mouse.down();
  await page.mouse.move(p.x + 50, p.y, { steps: 5 });
  const v = Number(await s.inputValue());
  expect(v).toBeGreaterThan(100);
  await ctl({ op: "status_delta", data: { feed_override: 0.65, spindle_override: 0.8 } });
  await expect(spindleRowText(page), "the status frame was adopted").toHaveText("80 %");
  await page.mouse.up();
  await expect.poll(scales, "the drag's value, once").toEqual([v / 100]);
  await s.focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(scales, "the key steps from the value handed over").toEqual([v / 100, (v + 5) / 100]);
});
