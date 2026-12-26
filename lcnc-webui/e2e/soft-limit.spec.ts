// SL — the safe move-off from a soft limit (plan SL v1–v5, Codex R539–R544):
// the gateway publishes `limit_state` and `move_off`; the strip, the keyboard
// and the gamepad follow ONE rule from them. While an axis is past a soft
// limit only its away direction starts; while a move-off record lives no
// start does — and a held gesture's own release, stop and reversal still go
// out (Codex R542 (c): the client must never block its own stop).
import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";
import { GATE_NAMES, type Permissions } from "../src/permissions";

function perms(over: Partial<Permissions> = {}): Permissions {
  const p = Object.fromEntries(GATE_NAMES.map((k) => [k, true])) as Permissions;
  p.pause = false; p.resume = false; p.toolChangeConfirm = false;
  return { ...p, ...over };
}

const X_PAST_MIN = { axis: 0, letter: "X", joint: 0, kind: "past", side: "min", away: 1, windows: ["joint", "axis"],
  overshoot: 0.4, reason: "X past its min limit — jog X+ to move off" };
const RUNNING = { axis: 0, letter: "X", sign: 1, kind: "held", phase: "running", result: null,
  reason: "Move-off running — release first" };
const HOMED = { homed: true, homed_joints: [true, true, true] };

type Sent = { cmd?: string; axis?: number; lease?: number; stop?: number[]; axes?: { axis: number }[] };
const NOISE = ["heartbeat", "jog_lease_renew", "hello", "tab_visibility"];
const sent = async (): Promise<Sent[]> => (((await ctl({ op: "lastCmds" })) as { cmds?: Sent[] }).cmds ?? [])
  .filter((c) => !NOISE.includes(c.cmd ?? ""));
const jogCmds = async () => (await sent()).filter((c) => c.cmd?.startsWith("jog_")).map((c) => [c.cmd, c.axis ?? null]);

async function open(page: Page, data: Record<string, unknown>, settings: Record<string, unknown> = {}) {
  await ctl({ op: "reset" });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await ctl({ op: "quiet", on: true });
  await ctl({ op: "raw", frame: { type: "settings_init", settings: {
    keyboard: { jogEnabled: true, buttonsEnabled: true }, ...settings } } });
  await ctl({ op: "status_delta", armed: true, data: { ...HOMED, permissions: perms(), permission_reasons: {}, ...data } });
  await expect(page.locator(".pill.armed")).toHaveCount(1);
  await ctl({ op: "clearCmds" });
}

const strip = (page: Page) => page.locator('[data-strip="jog"]');
const btn = (page: Page, name: string) => strip(page).getByRole("button", { name, exact: true });
const tipOf = (page: Page, name: string) =>
  strip(page).locator(".btnTip", { has: page.getByRole("button", { name, exact: true }) });

test("an axis past its soft limit: only its away direction is open, every other start says why; the banner names it", async ({ page }) => {
  await open(page, { limit_state: [X_PAST_MIN] });
  await expect(btn(page, "X+")).toBeEnabled();
  await expect(btn(page, "X-")).toBeDisabled();
  await expect(tipOf(page, "X-")).toHaveAttribute("title", X_PAST_MIN.reason);
  // the one admitted start is amber (M6) — the others keep their look
  await expect(btn(page, "X+")).toHaveClass(/\bwarn\b/);
  await expect(btn(page, "X-")).not.toHaveClass(/\bwarn\b/);
  await expect(btn(page, "Z+")).not.toHaveClass(/\bwarn\b/);
  for (const name of ["Y+", "Y-", "Z+", "Z-"]) {
    await expect(btn(page, name), name).toBeDisabled();
    await expect(tipOf(page, name), name).toHaveAttribute("title", "Move X off its limit first");
  }
  // the diagonals: closed — an X− diagonal says its X part's own reason
  // (toward the limit), an X+ diagonal its Y part's ("Move X off …")
  for (const cell of [0, 2, 6, 8]) {
    await expect(strip(page).locator(".xyGrid > *").nth(cell))
      .toHaveAttribute("title", /^(X past its min limit — jog X\+ to move off|Move X off its limit first)$/);
  }
  await expect(page.locator(".statusBanner")).toContainText("X 0.40 mm past its min limit — jog X+");
});

test("a living move-off record closes every start — the state already cleared too", async ({ page }) => {
  await open(page, { limit_state: [], move_off: RUNNING });
  for (const name of ["X+", "X-", "Y+", "Z-"]) {
    await expect(btn(page, name), name).toBeDisabled();
    await expect(tipOf(page, name), name).toHaveAttribute("title", RUNNING.reason);
  }
});

test("unknown limits (null) close every homed jog; none ([]) opens them all", async ({ page }) => {
  await open(page, { limit_state: null });
  await expect(btn(page, "X+")).toBeDisabled();
  await expect(tipOf(page, "X+")).toHaveAttribute("title", "Axis limits unread — wait for status");
  await ctl({ op: "status_delta", data: { limit_state: [] } });
  for (const name of ["X+", "X-", "Y+", "Z-"]) await expect(btn(page, name), name).toBeEnabled();
});

test("the keyboard follows the same rule: the toward key sends nothing, the away key jogs", async ({ page }) => {
  await open(page, { limit_state: [X_PAST_MIN] });
  // the data's own sign first: the pill is the arm (taken on arrival), the
  // limit state comes with the next frame — a key pressed between the two
  // acted on the older status (merge gate 2026-12-07 run 2: X- and Y+ jogged)
  await expect(btn(page, "X-")).toBeDisabled();
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur?.());
  await page.keyboard.down("ArrowLeft");    // X-: toward the violated limit
  await page.keyboard.up("ArrowLeft");
  await page.keyboard.down("ArrowUp");      // Y+: another axis
  await page.keyboard.up("ArrowUp");
  await page.waitForTimeout(300);
  expect(await jogCmds()).toEqual([]);
  await page.keyboard.down("ArrowRight");   // X+: away
  await page.keyboard.up("ArrowRight");
  await expect.poll(jogCmds).toEqual([["jog_cont", 0], ["jog_lease_end", null]]);
});

test("a held stick after the move-off record appeared: its reversal STOP and its release still go out, no new start (Codex R542 (c))", async ({ page }) => {
  await page.addInitScript(() => {
    const pad = { id: "Xbox 360 Controller (STANDARD GAMEPAD Vendor: 045e Product: 028e)", index: 0, connected: true,
      mapping: "standard", timestamp: 0, axes: [0, 0, 0, 0],
      buttons: Array.from({ length: 17 }, () => ({ pressed: false, touched: false, value: 0 })) };
    (window as unknown as { __pad: typeof pad }).__pad = pad;
    Object.defineProperty(navigator, "getGamepads", { value: () => [pad, null, null, null] });
  });
  const stick = (x: number, y = 0) => page.evaluate(([vx, vy]) => {
    const a = (window as unknown as { __pad: { axes: number[] } }).__pad.axes;
    a[0] = vx; a[1] = vy;
  }, [x, y]);
  await open(page, { limit_state: [X_PAST_MIN] }, { gamepad: { jogEnabled: true, mapping: { btn_rt: "none" } } });
  // the limit state is there (above, the keyboard's case): a stick deflected
  // while no jog may start is spent until it is back at rest — by design
  await expect(btn(page, "X-")).toBeDisabled();
  await expect(btn(page, "X+")).toBeEnabled();
  await stick(1);                                   // X+: the move-off starts
  await expect.poll(async () => (await sent()).filter((c) => c.cmd === "jog_cont").length).toBe(1);
  const L = (await sent()).find((c) => c.cmd === "jog_cont")!.lease;
  // the gateway took it: the record lives, the state is gone
  await ctl({ op: "status_delta", data: { limit_state: [], move_off: RUNNING } });
  await expect(btn(page, "X+")).toBeDisabled();
  await stick(-1);                                  // a reversal: its STOP goes out, no new jog
  await expect.poll(async () => (await sent()).filter((c) => c.cmd === "jog_change"))
    .toEqual([expect.objectContaining({ cmd: "jog_change", lease: L, stop: [0], axes: [] })]);
  await stick(0);                                   // neutral: the lease ends
  await expect.poll(async () => (await sent()).filter((c) => c.cmd === "jog_lease_end").length).toBe(1);
  await ctl({ op: "clearCmds" });
  await stick(0, -1);                               // a fresh deflection on Y while the record lives
  await page.waitForTimeout(400);
  expect((await sent()).filter((c) => c.cmd === "jog_cont")).toEqual([]);
});

// Codex R545 MT-I75: the move-off record published DURING a press must not
// disable the held button — a disabled button swallows the press's captured
// pointermove, so sliding off no longer stopped (MachineBtn also moves it into
// its .btnTip wrapper). The held button stays live until its release; sliding
// off ends the lease at once; the refusal shows after it.
const Z_PAST_MAX = { axis: 2, letter: "Z", joint: 2, kind: "past", side: "max", away: -1, windows: ["joint", "axis"],
  overshoot: 0.05, reason: "Z past its max limit — jog Z- to move off" };
for (const [name, state, axis, sign] of [["X+", X_PAST_MIN, 0, 1], ["Z-", Z_PAST_MAX, 2, -1]] as const) {
  test(`a held ${name} keeps its element when the move-off record appears: sliding off ends its lease (Codex R545 MT-I75)`, async ({ page }) => {
    await open(page, { limit_state: [state] });
    const button = btn(page, name);
    await expect(button).toBeEnabled();
    await button.evaluate((el) => { (window as unknown as { __held: Element }).__held = el; });
    const b = (await button.boundingBox())!;
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await page.mouse.down();
    try {
      await expect.poll(async () => (await sent()).filter((c) => c.cmd === "jog_cont").length).toBe(1);
      await ctl({ op: "status_delta", data: { limit_state: [],
        move_off: { ...RUNNING, axis, letter: state.letter, sign } } });
      // the other buttons follow the record at once; the held one stays put
      await expect(btn(page, name === "X+" ? "Y+" : "Z+")).toBeDisabled();
      // soft: a red run goes on to the slide-off, the property that matters
      expect.soft(await page.evaluate(() => (window as unknown as { __held: Element }).__held.isConnected)).toBe(true);
      await expect.soft(button).toBeEnabled({ timeout: 500 });
      await page.mouse.move(b.x + b.width + 150, b.y - 100, { steps: 5 });
      await expect.poll(async () => (await sent()).filter((c) => c.cmd === "jog_lease_end").length,
        { timeout: 1200, message: "slide-off ends the held pointer before its release" }).toBe(1);
    } finally {
      await page.mouse.up();
    }
    // released: the record's refusal now shows at the button too
    await expect(button).toBeDisabled();
    await expect(tipOf(page, name)).toHaveAttribute("title", RUNNING.reason);
    expect((await sent()).filter((c) => c.cmd === "jog_lease_end").length).toBe(1);
  });
}
