import { test, expect, type Page, type Locator } from "./test";
import { installHoldClock, onPageClock } from "./holdClock";
import { ctl, MOCK } from "./ctl";
import { publishFile, routeText } from "./programFixture";

// The start question (start message, plans v2 + v3, Codex R502–R505). A start
// from idle — Start, Step, Run from line; the button, Space and the gamepad —
// is ONE attempt from its send: the gateway answers ok, an error, or `ask`.
//
//   - The question opens only once the press that caused it has ended
//     (heldThroughPress): the hold fires with the finger still down.
//   - A press while a start is on its way sends nothing; Cancel sends
//     nothing; the next press is a new attempt and asks again.
//   - The dialog's action is a HOLD that sends the consent once.
//   - An Abort voids the open question (R505 S1/S3): the dialog closes, a
//     hold it was running sends nothing.
//   - No reply: the outcome is unknown, said, never retried.
//   - Run from line: an entry ask naming the frozen job is answered with
//     `unchecked` at once; the sequence's own status ends the attempt — also
//     when it comes BEFORE the `accepted` reply (R504 point 6).
//
// The mock answers a start like the gateway (mock-gateway.mjs `startPolicy`).

const PERMS_ALL = {
  idle: true, jog: true, override: true, ready: true, run: true, pause: false,
  resume: false, step: true, abort: true, spindleStop: true, probe: true, zero: true,
  machineFrame: true, goZero: true, planeFrame: true,
  touchoff: true, touchoffRotary: true, twpCapture: true,
  surfaceComp: true, safety: true, setup: true, sourceWrite: true, toolTableWrite: true, armed: true, always: true,
  programLoad: true, modeManual: true, modeCoord: true, parameterRead: true, g30Write: true, spindleManual: true, armEnable: true, estopReset: true,
};
const PROGRAM = "(program A)\nG0 X0\nG1 X10 F100\nG1 Y10\nM2\n";
const HOLD_MS = 700;   // > HOLD_FIRE_MS (500)
const ASK = { reason: "check_running", verified: true, why: null, offers: ["continue", "unchecked"] };

const PAGE_OWN = ["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat"];
type Sent = { cmd?: string; attempt?: number; consent?: { ask_id: number; kind: string }; check?: Record<string, unknown>; line?: number };
async function sent(): Promise<Sent[]> {
  const r = await ctl({ op: "lastCmds" }) as { cmds?: Sent[] };
  return (r.cmds ?? []).filter(c => !PAGE_OWN.includes(c.cmd ?? ""));
}
const starts = async (cmd = "cycle_start") => (await sent()).filter(c => c.cmd === cmd);

async function ready(page: Page, settings: Record<string, unknown> = {}, realClock = false) {
  if (!realClock) await installHoldClock(page);
  await ctl({ op: "reset" });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await routeText(page, PROGRAM);
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await ctl({ op: "status_delta", data: { active_file: "/A.ngc", homed: [1, 1, 1], permissions: PERMS_ALL } });
  await ctl({ op: "raw", frame: { type: "settings_init", settings } });
  await publishFile("/A.ngc", 700, PROGRAM);
  await expect(page.locator(".codeLine").first()).toContainText("(program A)");
  await ctl({ op: "clearCmds" });
}

async function pointAt(page: Page, target: Locator) {
  await expect(target).toBeVisible();
  let box = await target.boundingBox();
  for (let i = 0; !box && i < 40; i++) { await page.waitForTimeout(50); box = await target.boundingBox(); }
  if (!box) throw new Error("pointAt: the control has no box");
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
}

/** A complete hold on `target` (down, the hold time on the page's clock, up). */
async function hold(page: Page, target: Locator) {
  await pointAt(page, target);
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(HOLD_MS);
    await page.mouse.up();
  });
}

const dialog = (page: Page) => page.locator("[data-start-ask]");
const startBtn = (page: Page) => page.getByRole("button", { name: "Start", exact: true });

test.afterEach(async () => { await ctl({ op: "reset" }); });

test("the question opens only after the press ends; Cancel sends nothing; the next press asks again", async ({ page }) => {
  await ready(page);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await pointAt(page, startBtn(page));
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(HOLD_MS);
    // the hold fired with the finger down: the ask is back, the dialog waits
    await expect.poll(async () => (await starts()).length).toBe(1);
    await page.clock.runFor(300);
    await expect(dialog(page)).toHaveCount(0);
    await page.mouse.up();
  });
  await expect(dialog(page)).toBeVisible();
  const first = (await starts())[0]!;
  expect(first.attempt).toBe(1);
  expect(first.check?.calc, "the page's claim of its own check rides every start").toBeTruthy();
  expect(first.consent, "the first send carries no consent").toBeUndefined();

  await dialog(page).getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(dialog(page)).toHaveCount(0);
  await page.waitForTimeout(300);
  expect((await starts()).length, "Cancel sends nothing").toBe(1);

  await hold(page, startBtn(page));
  await expect(dialog(page)).toBeVisible();
  const two = await starts();
  expect(two.map(c => [c.attempt, c.consent ?? null])).toEqual([[1, null], [2, null]]);
});

test("the dialog's action is a hold that sends the consent of exactly this ask once", async ({ page }) => {
  await ready(page);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await hold(page, startBtn(page));
  await expect(dialog(page)).toBeVisible();
  const action = dialog(page).locator("[data-start-action]");
  await pointAt(page, action);
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(120);
    await page.mouse.up();
  });
  await page.waitForTimeout(300);
  expect((await starts()).length, "a tap on the action sends nothing").toBe(1);
  await hold(page, action);
  await expect(dialog(page)).toHaveCount(0);
  const all = await starts();
  expect(all.length).toBe(2);
  expect(all[1]!.attempt, "the same attempt confirms").toBe(1);
  expect(all[1]!.consent).toEqual({ ask_id: expect.any(Number), kind: "continue" });
});

test("an E-Stop (Escape) or another client's Abort voids the open question: the dialog closes, nothing is sent after it", async ({ page }) => {
  // the dialog is a modal flow: the panel's Abort lies behind it — the
  // operator's way is E-Stop (Escape, the strip), and another client's
  // Abort reaches every connection's ask at the gateway (R505 S1/S3)
  await ready(page);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await hold(page, startBtn(page));
  await expect(dialog(page)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog(page)).toHaveCount(0);
  await page.waitForTimeout(300);
  expect((await starts()).length, "nothing after the void").toBe(1);
  expect((await sent()).some(c => c.cmd === "estop"), "Escape is E-Stop").toBe(true);
  // the next press is a new attempt; another client's Abort voids it too
  await hold(page, startBtn(page));
  await expect(dialog(page)).toBeVisible();
  // another device presses Abort (a second app page on the same gateway)
  const other = await page.context().newPage();
  await other.goto(MOCK);
  await expect(other.locator("input.setupInput").first()).toBeVisible();
  await other.getByRole("button", { name: "Abort", exact: true }).first().click();
  await other.close();
  await expect(dialog(page)).toHaveCount(0);
  await page.waitForTimeout(300);
  expect((await starts()).map(c => c.attempt)).toEqual([1, 2]);
});

test("a press while a start is on its way sends nothing; the late ok ends it", async ({ page }) => {
  await ready(page);
  // the reply 6 s late (real time): the second press lands while the first
  // start is surely on its way, however loaded the runner is
  await ctl({ op: "startPolicy", policy: { delayMs: 6000 } });
  await hold(page, startBtn(page));
  await expect.poll(async () => (await starts()).length).toBe(1);
  await hold(page, startBtn(page));
  await page.waitForTimeout(300);
  expect((await starts()).length, "the second press found a start on its way").toBe(1);
  // the late ok ends the attempt: the next press is a new one
  await ctl({ op: "startPolicy", policy: {} });
  await expect.poll(async () => {
    await hold(page, startBtn(page));
    return (await starts()).map(c => c.attempt);
  }, { timeout: 15_000, intervals: [1000] }).toEqual([1, 2]);
  await expect(dialog(page)).toHaveCount(0);
});

test("no reply: the outcome is unknown, said once, never retried", async ({ page }) => {
  await ready(page);
  await ctl({ op: "startPolicy", policy: { silent: true } });
  await hold(page, startBtn(page));
  await expect.poll(async () => (await starts()).length).toBe(1);
  await onPageClock(page, async () => { await page.clock.runFor(10_500); });
  await page.getByRole("button", { name: /messages/i }).first().click().catch(() => { /* the count names it */ });
  await expect(page.getByText("Start sent — no reply; see the machine state").first()).toBeVisible();
  await page.waitForTimeout(300);
  expect((await starts()).length, "never retried").toBe(1);
});

test("Space held through the question: one start, the dialog after the key's release", async ({ page }) => {
  await ready(page);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  await page.locator("body").click({ position: { x: 5, y: 5 } }).catch(() => { /* focus the document */ });
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.down("Space");
  // auto-repeat: the held key repeats its keydown — never a second start
  for (let i = 0; i < 3; i++) await page.evaluate(() => document.dispatchEvent(
    new KeyboardEvent("keydown", { key: " ", code: "Space", repeat: true, bubbles: true })));
  await expect.poll(async () => (await starts()).length).toBe(1);
  await page.waitForTimeout(300);
  expect((await starts()).length).toBe(1);
  await page.keyboard.up("Space");
  await expect(dialog(page)).toBeVisible();
});

test("Run from line: the entry ask for the frozen job is answered with `unchecked`; its sequence's status ends the attempt even before the reply", async ({ page }) => {
  await ready(page, { machine: { runFromLine: true, rflSpindleDir: "off" } });
  await ctl({ op: "startPolicy", policy: { ask: { reason: "run_from_line", verified: true, why: null, offers: ["unchecked"] },
                                           sequence: true, sequenceStatus: "before" } });
  await page.locator(".codeLine").nth(2).click();
  await page.getByRole("button", { name: "Start L3", exact: true }).click();
  const rfl = page.locator(".dialog").filter({ hasText: /Run from line/i }).first();
  await expect(rfl).toBeVisible();
  const go = rfl.getByRole("button", { name: /^Run from Line/ }).first();
  await hold(page, go);
  await expect.poll(async () => (await starts("auto_run")).length).toBe(2);
  const [ask, consent] = await starts("auto_run");
  expect(ask!.consent).toBeUndefined();
  expect(consent!.consent?.kind).toBe("unchecked");
  expect(consent!.attempt).toBe(ask!.attempt);
  expect(consent!.line).toBe(ask!.line);
  await expect(dialog(page), "no second question for the run from line").toHaveCount(0);
});

test("the cost on the main thread: the start gesture and the dialog opening (the longest task, measured)", async ({ page }, info) => {
  // Real time on purpose (no page clock: it fakes performance.now). A
  // MessageChannel loop records the longest gap between two of its turns —
  // the longest task that ran in between. Three windows: idle (the
  // baseline), the hold through the send and the reply, the question's
  // dialog opening on the release.
  await ready(page, {}, true);
  await ctl({ op: "startPolicy", policy: { ask: ASK } });
  const arm = () => page.evaluate(() => {
    const w = window as unknown as { __gap: { max: number; last: number; on: boolean } };
    w.__gap = { max: 0, last: performance.now(), on: true };
    const ch = new MessageChannel();
    ch.port1.onmessage = () => {
      const now = performance.now();
      w.__gap.max = Math.max(w.__gap.max, now - w.__gap.last);
      w.__gap.last = now;
      if (w.__gap.on) ch.port2.postMessage(0);
    };
    ch.port2.postMessage(0);
  });
  const read = () => page.evaluate(() => {
    const w = window as unknown as { __gap: { max: number; on: boolean } };
    w.__gap.on = false;
    return Math.round(w.__gap.max * 10) / 10;
  });
  await arm();
  await page.waitForTimeout(1500);
  const idle = await read();
  await pointAt(page, startBtn(page));
  await arm();
  await page.mouse.down();
  await page.waitForTimeout(HOLD_MS);
  await expect.poll(async () => (await starts()).length).toBe(1);
  const gesture = await read();
  await arm();
  await page.mouse.up();
  await expect(dialog(page)).toBeVisible();
  await page.waitForTimeout(300);
  const opening = await read();
  info.annotations.push({ type: "longest task ms", description: JSON.stringify({ idle, gesture, opening }) });
  console.log(`[start-cost] longest task ms: idle ${idle}, hold+send+reply ${gesture}, dialog opening ${opening}`);
  expect(gesture, "the gesture computes nothing heavy").toBeLessThan(200);
  expect(opening, "the dialog opens without a long task").toBeLessThan(200);
});
