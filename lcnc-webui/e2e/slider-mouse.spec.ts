import { test, expect, type Page, type Locator } from "./test";
import { ctl } from "./ctl";
import { PROFILES, VIEWPORTS, openLayout, settleLayout } from "./layout-fixtures";

// A rate row's slider under the MOUSE (speeds S1–S3, Codex R728 MT-I183 /
// MT-I184, Fable F1): the native input keeps the mouse, but the row holds
// what it drags only for the drag — a drag that ends without a change leaves
// the row to the status again, and a lock during the drag sends nothing, not
// at the lock (Chromium fires `change` at the input it disables) and not at
// the release, also when the lock lifts before the release. Outcomes only —
// what was handed over and what the row shows next — never the browser's
// event order. Mouse and keyboard only: this file runs in the Firefox core
// too (no touch call here — e2e/test.ts throws on one under BiDi).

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
 *  lands ON the thumb, so the native input does not jump. */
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
  const why = speeds(page).getByRole("button",
    { name: "Why is this unavailable? Feed override off (M49/M50 P0) — M48 or M50 turns it on", exact: true });
  await expect(why).toHaveCount(3);   // −, + and the reset
  await why.last().click();
  await expect(page.locator(".btnHint")).toHaveText("Feed override off (M49/M50 P0) — M48 or M50 turns it on");
  await ctl({ op: "status_delta", data: { feed_override_enabled: true } });
  await expect(resetFeed(page)).toBeEnabled();
  expect(await sent(), "the locked reset sent nothing").toEqual([]);
  await resetFeed(page).click();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_feed_override", scale: 1 })]);
});
