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


for (const [axis, letter] of [[0, "X"], [1, "Y"], [2, "Z"]] as const) {
  for (const away of [-1, 1] as const) {
    test(`R592 ${letter} away ${away}: exactly that direction amber, clears with state`, async ({page}) => {
      const name = `${letter}${away > 0 ? "+" : "-"}`;
      await open(page, {limit_state:[{...X_PAST_MIN,axis,letter,joint:axis,away,side:away>0?"min":"max"}]});
      await expect(btn(page,name)).toBeEnabled();
      await expect(btn(page,name)).toHaveClass(/\bwarn\b/);
      await expect(strip(page).locator("button.warn")).toHaveCount(1);
      await ctl({op:"status_delta",data:{limit_state:[]}});
      await expect(strip(page).locator("button.warn")).toHaveCount(0);
      await expect(btn(page,name)).toBeEnabled();
    });
  }
}
