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
  await silence(false);
  await expect(page.locator(".statusBanner")).not.toContainText("s old");
  await expect(strip(page, "spindleFwd")).toBeEnabled();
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

test("a moving axis on a live display: held for six seconds, nothing ends it", async ({ page }) => {
  await open(page);
  await press(page, "X+"); await started();
  const until = Date.now() + 6_000;
  for (let x = 0; Date.now() < until; x += 0.137) await move(x);
  expect(await names()).toEqual(["jog_cont"]);
  await page.mouse.up(); await ended();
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
