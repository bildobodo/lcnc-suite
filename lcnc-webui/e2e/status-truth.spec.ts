// What the page may still do while the status it SHOWS is not the machine's any
// more (status truth stage 1, plan v5; Codex R805–R807). `withholdStatus` is
// the gateway's silence with the connection up; a frozen display is an element
// whose text nothing changes any more — every other part of the page goes on.
import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";
import { GATE_NAMES, type Permissions } from "../src/permissions";

const perms = (over: Partial<Permissions> = {}): Permissions => ({ ...Object.fromEntries(GATE_NAMES.map(k => [k, true])) as Permissions,
  pause: false, resume: false, toolChangeConfirm: false, ...over });
type Sent = { cmd: string; axis?: number; lease?: number };
const NOISE = ["hello", "client_diag", "tab_visibility", "get_tool_table", "heartbeat", "settings_flush"];
const sent = async (): Promise<Sent[]> => (((await ctl({ op: "lastCmds" })) as { cmds?: Sent[] }).cmds ?? []).filter(c => !NOISE.includes(c.cmd));
const names = async () => (await sent()).map(c => c.cmd);
const strip = (page: Page, control: string) => page.locator(`.strip [data-control="${control}"]`);
const silence = (on: boolean) => ctl({ op: "withholdStatus", on });
const OLD = /^Status \d+ s old — values not current/;

async function open(page: Page, data: Record<string, unknown> = {}, over: Partial<Permissions> = {}) {
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "status_delta", armed: true, data: { homed: true, homed_joints: [true, true, true], permissions: perms(over), permission_reasons: {}, ...data } });
  await expect(page.locator(".pill.armed")).toHaveCount(1);
  await ctl({ op: "clearCmds" });
}
const old = (page: Page) => expect(page.locator(".statusBanner")).toContainText(OLD, { timeout: 8_000 });

test("silence: the page says so, closes what acts, and every new status opens it again", async ({ page }) => {
  await open(page);
  const x = page.locator(".hudWork[data-pos-axis='0']");
  const figures = await x.textContent();
  await silence(true);
  await old(page);
  await expect(x, "the last figures stay readable, muted").toHaveText(figures!);
  await expect(page.locator(".hudGrid")).toHaveClass(/hudOld/);
  await expect(strip(page, "spindleFwd")).toBeDisabled();
  await strip(page, "machineOn").click();
  expect(await names(), "Power goes one way only").toEqual(["machine_off"]);
  // the gateway says why nothing comes: the same line, with what to do
  await ctl({ op: "raw", frame: { type: "status_stopped", part: "poll_and_serialize", why: "no answer" } });
  await expect(page.locator(".statusBanner")).toContainText("Status stopped — restart the suite");
  await silence(false);
  await expect(page.locator(".statusBanner")).not.toContainText("s old");
  await expect(page.locator(".statusBanner")).not.toContainText("Status stopped");
  await expect(strip(page, "spindleFwd")).toBeEnabled();
});

test("a cycle that stands before the page's first status is said, and its first status ends it", async ({ page }) => {
  await silence(true);
  await page.goto(MOCK);
  await expect(page.locator(".pill", { hasText: "WS connected" }).first()).toHaveClass(/ok/);
  await ctl({ op: "raw", frame: { type: "status_stopped", at: 100, part: "poll_and_serialize", why: "no answer" } });
  const banner = page.locator(".statusBanner");
  await expect(banner).toContainText("Status stopped — restart the suite");
  await expect(strip(page, "spindleFwd")).toBeDisabled();
  // a frame from before the standstill, held up in a send: it stays
  await ctl({ op: "status_delta", data: {}, envelope: { trip_basis: { t_pub: 99 } } });
  await silence(false);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await expect(page.locator(".hudWork[data-pos-axis='0']")).not.toHaveText("");
  await expect(banner).toContainText("Status stopped");
  await ctl({ op: "status_delta", data: {}, envelope: { trip_basis: { t_pub: 101 } } });
  await expect(page.locator(".statusBanner")).not.toContainText("Status stopped");
});

test("an old E-Stop picture: the key stops, never resets; Power never switches on", async ({ page }) => {
  await open(page, { is_estop: true, is_enabled: false, estop: 1, enabled: false });
  const key = strip(page, "estop");
  await expect(key).toHaveAttribute("aria-label", "Reset E-Stop");
  await silence(true);
  await old(page);
  await expect(key).not.toHaveAttribute("aria-label", "Reset E-Stop");
  await key.click();
  await strip(page, "machineOn").click();
  expect(await names()).toEqual(["estop", "machine_off"]);
});

test("a key press over the gap: neither Reset nor Power on", async ({ page }) => {
  await open(page, { is_estop: true, is_enabled: false, estop: 1, enabled: false });
  const key = strip(page, "estop"), power = strip(page, "machineOn");
  // a page is armed before this picture: a press begun on "E-Stop" would stop, and say nothing
  await isReset(page);
  for (const control of [key, power]) {
    await control.focus();
    await page.keyboard.down("Space");
    await silence(true); await old(page);
    await silence(false);
    await expect(page.locator(".statusBanner")).not.toContainText("s old");
    await page.keyboard.up("Space");
    await expect(page.locator("[data-btn-hint]"), "and the key says so").toHaveText("Status interrupted — press again");
  }
  // the marker: a whole press on the same way, received after both
  await key.focus(); await page.keyboard.press("Space");
  await expect.poll(names).toEqual(["estop_reset"]);
});

// Codex R808 MT-I287: the words must not wait for an animation frame either
for (const [when, change] of [["at rest", false], ["in the middle of a change", true]] as const)
  test(`no animation frame runs any more (${when}): the banner says it, the old word is gone, the keys stop`, async ({ page }) => {
    await open(page);
    const words = page.locator(".statusBanner .bannerContent");
    await expect(words).toHaveText("IDLE");
    const at = async (control: string) => { const b = (await strip(page, control).boundingBox())!; return [b.x + b.width / 2, b.y + b.height / 2] as const; };
    const keys = [await at("estop"), await at("machineOn")];
    if (change) {
      await ctl({ op: "status_delta", data: { is_estop: true, is_enabled: false, estop: 1, enabled: false } });
      await expect(words).toContainText("E-STOP");
    }
    await page.evaluate(() => {
      const held: FrameRequestCallback[] = [], run = window.requestAnimationFrame.bind(window);
      window.requestAnimationFrame = cb => held.push(cb);
      (window as unknown as { __run: () => void }).__run = () => { window.requestAnimationFrame = run; for (const cb of held.splice(0)) run(cb); };
    });
    await expect(words).toHaveText(OLD, { timeout: 8_000 });
    for (const [x, y] of keys) await page.mouse.click(x, y);
    await expect.poll(names).toEqual(["estop", "machine_off"]);
    await page.evaluate(() => (window as unknown as { __run: () => void }).__run());
    await expect(words).not.toContainText("s old");
  });

// Codex R808 MT-I288: each key keeps what its own press began as
const ON = { is_estop: false, is_enabled: true, estop: 0, enabled: true };
const OFF = { is_estop: false, is_enabled: false, estop: 0, enabled: false };
const ESTOP = { is_estop: true, is_enabled: false, estop: 1, enabled: false };
const isReset = (page: Page) => expect(strip(page, "estop")).toHaveAttribute("aria-label", "Reset E-Stop");
const status = (data: Record<string, unknown>) => ctl({ op: "status_delta", data });
const hint = (page: Page) => page.locator("[data-btn-hint]");

test("a key pressed on E-Stop never lets go as Reset", async ({ page }) => {
  await open(page, ON);
  await strip(page, "estop").focus();
  await page.keyboard.down("Space");
  await page.keyboard.press("Shift");
  await status(ESTOP); await isReset(page);
  await page.keyboard.up("Space");
  await expect.poll(names).toEqual(["estop"]);
  // pressed while LinuxCNC did not answer, let go on Reset
  await ctl({ op: "raw", frame: { type: "status_error", error: "no answer" } });
  await expect(strip(page, "estop")).not.toHaveAttribute("aria-label", "Reset E-Stop");
  await page.keyboard.down("Space");
  await status(ESTOP); await isReset(page);
  await page.keyboard.up("Space");
  await expect.poll(names).toEqual(["estop", "estop"]);
});

test("another key let go meanwhile ends no press: Reset over an error stays refused", async ({ page }) => {
  await open(page, ESTOP);
  await isReset(page);
  await strip(page, "estop").focus();
  await page.keyboard.down("Space");
  await page.keyboard.press("Shift");
  await ctl({ op: "raw", frame: { type: "status_error", error: "no answer" } });
  await expect(strip(page, "estop")).not.toHaveAttribute("aria-label", "Reset E-Stop");
  await status(ESTOP); await isReset(page);
  await page.keyboard.up("Space");
  await expect(hint(page)).toHaveText("Status interrupted — press again");
  await page.keyboard.press("Space");
  await expect.poll(names, "the whole press alone").toEqual(["estop_reset"]);
});

test("Power off stays off under a held key, its repeats included", async ({ page }) => {
  const power = strip(page, "machineOn"), shown = power.locator(".stable-width > span:not(.alt)");
  await open(page, ON);
  await power.focus();
  await page.keyboard.down("Space");
  await page.keyboard.press("Shift");
  await status(OFF); await expect(shown).toHaveText("Power on");
  await page.keyboard.up("Space");
  await expect.poll(names).toEqual(["machine_off"]);
  await status(ON); await expect(shown).toHaveText("Power off");
  await page.keyboard.down("Enter");
  await expect.poll(names).toEqual(["machine_off", "machine_off"]);
  await status(OFF); await expect(shown).toHaveText("Power on");
  await expect(strip(page, "arm"), "no command settles any more: a repeat would go out").toBeEnabled();
  await page.keyboard.down("Enter"); await page.keyboard.down("Enter");
  await page.keyboard.up("Enter");
  await page.keyboard.press("Enter");
  await expect.poll(names, "the new press alone").toEqual(["machine_off", "machine_off", "machine_on"]);
});

test("the stops reach the gateway from a picture that says there is nothing to stop", async ({ page }) => {
  await open(page, { paused: true, spindle_speed: 0, spindle_direction: 0 }, { resume: true, spindleStop: false });
  const pause = page.locator(".ctrlBtn[data-control='resume'], .ctrlBtn[data-control='pause']");
  await expect(pause).toHaveAttribute("data-control", "resume");
  await silence(true); await old(page);
  await expect(pause).toHaveAttribute("data-control", "pause");
  await pause.click();
  await strip(page, "spindleStop").click();
  await expect.poll(names).toEqual(["cycle_pause", "spindle_stop"]);
});

// ── A jog hangs on the figures on screen ──
const jog = (page: Page, name: string) => page.locator('[data-strip="jog"]').getByRole("button", { name, exact: true });
const press = async (page: Page, name: string) => { await jog(page, name).hover(); await page.mouse.down(); };
const move = (x: number) => ctl({ op: "status_delta", data: { work_pos: [x, 0, 0, 0, 0, 0, 0, 0, 0] } });
/** Nothing changes this element's figures any more — a frozen part of the page. */
const freeze = (page: Page, sel: string) => page.locator(sel).evaluate(el => {
  const shown = el instanceof HTMLInputElement ? el.value : el.textContent;
  Object.defineProperty(el, el instanceof HTMLInputElement ? "value" : "textContent", { get: () => shown, set: () => {} });
});
const started = async () => { await expect.poll(async () => (await names()).filter(c => c === "jog_cont").length).toBe(1); };
const ended = async () => { await expect.poll(names).toEqual(["jog_cont", "jog_lease_end"]); };

test("silence under a held jog ends it; a new press is refused until a status comes", async ({ page }) => {
  await open(page);
  await press(page, "X+"); await started();
  await silence(true); await ended();
  await page.mouse.up();
  // the pointer still stands on the key: open yet (the send refuses) or already
  // dimmed (its gate says why) — either way nothing goes out
  await page.mouse.down();
  await page.mouse.up();
  await expect(page.locator("[data-btn-hint]")).toHaveText(/not current/);
  await old(page);
  await page.mouse.down();
  await page.mouse.up();
  await expect(page.locator("[data-btn-hint]")).toHaveText(/not current/);
  expect(await names()).toEqual(["jog_cont", "jog_lease_end"]);
});

for (const [what, sel] of [["the viewer's card", ".hudWork[data-pos-axis='0']"], ["Setup's field", "input.setupInput[data-pos-axis='0']"]] as const)
  test(`${what} freezes while the axis moves: the jog ends, whatever the other one shows`, async ({ page }) => {
    await open(page);
    await press(page, "X+"); await started();
    await freeze(page, sel);
    await move(1.5);
    await ended();
    await expect(page.locator("[data-btn-hint]")).toHaveText("Jog stopped — position display not current, press again");
    await page.mouse.up();
  });

/** From now on, in ms: the longest time the page's X stood still, and the
 *  longest its own 20 ms tick did not come — the whole page stood. */
interface Stood { x: number; page: number }
const stood = (page: Page) => page.locator(".hudWork[data-pos-axis='0']").evaluate(el => {
  const w = window as unknown as { __stood: () => Stood };
  const longest = () => {
    let last = performance.now(), most = 0;
    return { came: () => { const now = performance.now(); most = Math.max(most, now - last); last = now; },
      most: () => Math.max(most, performance.now() - last) };
  };
  const x = longest(), tick = longest();
  new MutationObserver(x.came).observe(el, { childList: true, characterData: true, subtree: true });
  setInterval(tick.came, 20);
  w.__stood = () => ({ x: x.most(), page: tick.most() });
});
/** The page has run for a second without standing. The viewer's first frames,
 *  drawn in software here, hold it up to 1.6 s with no script running, often
 *  only after its first picture (measured 2026-12-29: 56 of 56 rounds under
 *  load; two without WebGL). */
const runs = (page: Page) => page.evaluate(() => new Promise<void>(done => {
  let last = performance.now(), since = last;
  const tick = setInterval(() => {
    const now = performance.now();
    if (now - last > 200) since = now;
    last = now;
    if (now - since > 1000) { clearInterval(tick); done(); }
  }, 20);
}));
const stoodFor = (page: Page) => page.evaluate(() => (window as unknown as { __stood: () => Stood }).__stood());

test("a moving axis on a live display: held for six seconds, nothing ends it", async ({ page }, info) => {
  // Values that stop coming for half a second end the jog, rightly (the CI's
  // did, 2026-12-28), and so does a page that stands as a whole, as it does
  // while the viewer draws its first frames: the hold waits for those (`runs`),
  // and a round in which it stands all the same had no live display and is held
  // again. A display that stands while the page's own tick runs fails at once,
  // a page that stands in every round at the third — and every round sends one
  // start and one end, nothing else.
  test.setTimeout(60_000);
  for (let round = 1; ; round++) {
    await open(page);
    await runs(page);
    await press(page, "X+"); await started();
    await stood(page);
    const until = Date.now() + 6_000;
    let fed = 0;
    for (let x = 0, last = Date.now(); Date.now() < until; x += 0.137) {
      await move(x);
      fed = Math.max(fed, Date.now() - last); last = Date.now();
    }
    const sent = await names(), still = await stoodFor(page);
    await page.mouse.up(); await ended();
    if (fed > 250 || still.page > 250) {
      info.annotations.push({ type: "round without a live display", description: `${round}: no value for ${fed} ms, longest gap of the page's tick ${Math.round(still.page)} ms, X ${Math.round(still.x)} ms` });
      // the excuse covers the time nothing came or the page stood, no more
      expect(still.x, "X stood longer than the values or the page did").toBeLessThan(Math.max(fed, still.page) + 450);
      expect([["jog_cont"], ["jog_cont", "jog_lease_end"]]).toContainEqual(sent);
      expect(round, "three rounds, none with values that kept coming to a page that ran").toBeLessThan(3);
      continue;
    }
    expect(still.x, "the X on screen follows what it is fed").toBeLessThan(450);
    expect(sent).toEqual(["jog_cont"]);
    return;
  }
});

// Codex R808 MT-I291: what a finger zoom leaves on screen
test("the page zoomed past the figures: no jog starts, a held one ends", async ({ page }) => {
  await open(page);
  const cdp = await page.context().newCDPSession(page);
  const zoom = (f: number) => cdp.send("Emulation.setPageScaleFactor", { pageScaleFactor: f });
  await page.evaluate(() => { (document.activeElement as HTMLElement | null)?.blur(); });
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { keyboard: { jogEnabled: true }, viewer: { layers: { hud: false } } } } });
  await expect(page.locator(".hudCard")).toBeHidden();
  await expect.poll(async () => { await page.keyboard.press("ArrowRight"); return (await names()).length; }).toBeGreaterThan(1);
  await ctl({ op: "clearCmds" });
  await page.keyboard.down("ArrowRight"); await started();
  await zoom(4);
  await ended();
  await page.keyboard.up("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await zoom(1);
  await page.keyboard.down("ArrowRight");
  await expect.poll(names, "zoomed: nothing; whole again: one").toEqual(["jog_cont", "jog_lease_end", "jog_cont"]);
  await page.keyboard.up("ArrowRight");
});

test("no figure on screen, no jog: the card off and Setup scrolled out — either one back is enough", async ({ page }) => {
  await open(page);
  const card = page.locator(".hudCard");
  await card.evaluate(e => { (e as HTMLElement).style.visibility = "hidden"; });
  await page.locator(".setupContent").evaluate(e => { (e as HTMLElement).style.transform = "translateX(5000px)"; });
  await press(page, "X+");
  await expect(page.locator("[data-btn-hint]")).toHaveText("Position not shown — show the DRO, press again");
  await page.mouse.up();
  expect(await names()).toEqual([]);
  await card.evaluate(e => { (e as HTMLElement).style.visibility = ""; });
  await press(page, "X+"); await started();
  await card.evaluate(e => { (e as HTMLElement).style.visibility = "hidden"; });
  await ended();
  await page.mouse.up();
});
