// The start question's spec fixture (start-ask.spec.ts, start-cost.spec.ts):
// the page at idle with program A published, the mock's sent commands, the
// press helpers. The mock answers a start like the gateway (mock-gateway.mjs
// `startPolicy`).
import { expect, type Page, type Locator } from "./test";
import { installHoldClock, onPageClock } from "./holdClock";
import { ctl, MOCK } from "./ctl";
import { publishFile, routeText } from "./programFixture";

export const PERMS_ALL = {
  idle: true, jog: true, override: true, ready: true, run: true, pause: false,
  resume: false, step: true, abort: true, spindleStop: true, probe: true, zero: true,
  machineFrame: true, probeCycle: true, toolMeasure: true, goZero: true, planeFrame: true,
  touchoff: true, touchoffRotary: true, twpCapture: true,
  surfaceComp: true, surfaceScan: true, safety: true, setup: true, sourceWrite: true, toolTableWrite: true, armed: true, always: true,
  programLoad: true, modeManual: true, modeCoord: true, parameterRead: true, g30Write: true, spindleManual: true, armEnable: true, estopReset: true,
};
export const PROGRAM = "(program A)\nG0 X0\nG1 X10 F100\nG1 Y10\nM2\n";
export const HOLD_MS = 700;   // > HOLD_FIRE_MS (500)
export const ASK = { reason: "check_running", verified: true, why: null, offers: ["continue", "unchecked"] };

export const PAGE_OWN = ["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat"];
export type Sent = { cmd?: string; attempt?: number; consent?: { ask_id: number; kind: string }; check?: Record<string, unknown>; line?: number };
export async function sent(): Promise<Sent[]> {
  const r = await ctl({ op: "lastCmds" }) as { cmds?: Sent[] };
  return (r.cmds ?? []).filter(c => !PAGE_OWN.includes(c.cmd ?? ""));
}
export const starts = async (cmd = "cycle_start") => (await sent()).filter(c => c.cmd === cmd);

export async function ready(page: Page, settings: Record<string, unknown> = {}, realClock = false) {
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

export async function pointAt(page: Page, target: Locator) {
  await expect(target).toBeVisible();
  let box = await target.boundingBox();
  for (let i = 0; !box && i < 40; i++) { await page.waitForTimeout(50); box = await target.boundingBox(); }
  if (!box) throw new Error("pointAt: the control has no box");
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
}

/** A complete hold on `target` (down, the hold time on the page's clock, up). */
export async function hold(page: Page, target: Locator) {
  await pointAt(page, target);
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(HOLD_MS);
    await page.mouse.up();
  });
}

export const dialog = (page: Page) => page.locator("[data-start-ask]");
export const startBtn = (page: Page) => page.getByRole("button", { name: "Start", exact: true });
