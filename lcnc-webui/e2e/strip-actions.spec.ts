import { test, expect, type Page, type Locator } from "./test";
import { holdMouse, installHoldClock, onPageClock } from "./holdClock";
import { ctl } from "./ctl";
import { PROFILES, VIEWPORTS, openLayout, setLayoutState, settleLayout } from "./layout-fixtures";

// What the strip's machine controls send (the function inventory's open
// statements, test strategy step 2): a slider sends its own factor, the
// coolant and the program switches their value against the REPORTED state
// (the display follows the status, never the click), the spindle its
// preselected speed on a hold, ± a command only while it turns, Home All on
// a hold. A tap on a hold control sends nothing.
//
// The worker's own mock (e2e/test.ts): its state is this test's alone, reset
// and checked before every test.

const DESKTOP = VIEWPORTS.find(v => v.name === "desktop")!;
const XYZ = PROFILES[0]!;
const QUIET = ["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat", "save_settings"];
type Cmd = { cmd: string; [k: string]: unknown };
// what the command says — its transport id (req_id) is no part of it
const sent = async (): Promise<Cmd[]> => ((await ctl({ op: "lastCmds" })).cmds as Cmd[])
  .filter(c => !QUIET.includes(c.cmd)).map(({ req_id: _, ...c }) => c as Cmd);
const strip = (page: Page, name: string) => page.locator(`[data-strip="${name}"]`);

async function open(page: Page, status: Record<string, unknown> = {}) {
  // every hold here runs on the page's clock (holdClock.ts, hold after a stall)
  await installHoldClock(page);
  await openLayout(page, XYZ, DESKTOP);
  if (Object.keys(status).length) await ctl({ op: "status_delta", data: status });
  await settleLayout(page);
  await ctl({ op: "clearCmds" });
}

/** Press with the mouse for `ms`, then release — a tap or a hold (HOLD_FIRE_MS 500). */
async function press(page: Page, target: Locator, ms: number) {
  await expect(target).toBeEnabled();
  await target.scrollIntoViewIfNeeded();
  const box = (await target.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await holdMouse(page, ms);
}
const HOLD_MS = 700, TAP_MS = 80;

test("each override slider sends its own factor; its 100 % button sends 1.0", async ({ page }) => {
  await open(page, { feed_override: 1, feed_override_enabled: true, spindle_override: 1,
    spindle_override_enabled: true, rapid_override: 1 });
  const cases = [
    { name: "Feed", cmd: "set_feed_override", to: "50", scale: 0.5 },
    { name: "Spindle", cmd: "set_spindle_override", to: "75", scale: 0.75 },
    { name: "Rapid", cmd: "set_rapid_override", to: "50", scale: 0.5 },
  ];
  for (const c of cases) {
    await ctl({ op: "clearCmds" });
    const slider = strip(page, "overrides").getByRole("slider", { name: `${c.name} override`, exact: true });
    await expect(slider, c.name).toBeEnabled();
    await slider.fill(c.to);
    await expect.poll(sent, c.name).toEqual([expect.objectContaining({ cmd: c.cmd, scale: c.scale })]);
    await ctl({ op: "clearCmds" });
    await strip(page, "overrides").getByRole("button", { name: `Reset ${c.name.toLowerCase()} override to 100 %`, exact: true }).click();
    await expect.poll(sent, `${c.name}: 100 %`).toEqual([expect.objectContaining({ cmd: c.cmd, scale: 1 })]);
  }
});

test("Flood and Mist send on against the reported off, off against the reported on — the switch shows the status", async ({ page }) => {
  await open(page, { flood: false, mist: false });
  for (const [name, field] of [["Flood", "flood"], ["Mist", "mist"]] as const) {
    const sw = strip(page, "spindle").getByRole("checkbox", { name, exact: true });
    await expect(sw, name).not.toBeChecked();
    await expect(sw).toBeEnabled();
    await sw.click();
    await expect.poll(sent, `${name}: on`).toEqual([{ cmd: `${field}_on` }]);
    await expect(sw, `${name}: not on before the status says so`).not.toBeChecked();
    await ctl({ op: "status_delta", data: { [field]: true } });
    await expect(sw, `${name}: on once reported`).toBeChecked();
    await ctl({ op: "clearCmds" });
    await expect(sw).toBeEnabled();
    await sw.click();
    await expect.poll(sent, `${name}: off`).toEqual([{ cmd: `${field}_off` }]);
    await expect(sw, `${name}: still on until reported`).toBeChecked();
    await ctl({ op: "status_delta", data: { [field]: false } });
    await expect(sw).not.toBeChecked();
    await ctl({ op: "clearCmds" });
  }
});

test("M01 and /BD send the opposite of the reported switch; the switch shows the status", async ({ page }) => {
  await open(page, { optional_stop: false, block_delete: true });
  const program = page.locator(".sidePane");
  const trigger = program.getByRole("button", { name: /^More program actions/ });
  await trigger.click();
  const panel = page.locator(`[id="${await trigger.getAttribute("aria-controls")}"]`);
  const m01 = panel.getByRole("checkbox", { name: "M01", exact: true });
  const bd = panel.getByRole("checkbox", { name: "/BD", exact: true });
  await expect(m01).not.toBeChecked();
  await expect(bd).toBeChecked();
  await m01.click();
  await expect.poll(sent).toEqual([{ cmd: "set_optional_stop", value: true }]);
  await expect(m01, "not on before the status says so").not.toBeChecked();
  await ctl({ op: "clearCmds" });
  await bd.click();
  await expect.poll(sent).toEqual([{ cmd: "set_block_delete", value: false }]);
  await expect(bd, "still on until reported").toBeChecked();
  await ctl({ op: "status_delta", data: { optional_stop: true, block_delete: false } });
  await expect(m01).toBeChecked();
  await expect(bd).not.toBeChecked();
  // and back: each switch in its other direction, against the new report (Codex R278 FI-I13)
  await ctl({ op: "clearCmds" });
  await m01.click();
  await expect.poll(sent).toEqual([{ cmd: "set_optional_stop", value: false }]);
  await expect(m01, "still on until reported").toBeChecked();
  await ctl({ op: "clearCmds" });
  await bd.click();
  await expect.poll(sent).toEqual([{ cmd: "set_block_delete", value: true }]);
  await expect(bd, "not on before the status says so").not.toBeChecked();
  await ctl({ op: "status_delta", data: { optional_stop: false, block_delete: true } });
  await expect(m01).not.toBeChecked();
  await expect(bd).toBeChecked();
});

test("Fwd and Rev send the preselected speed on a hold — a tap sends nothing", async ({ page }) => {
  await open(page, { spindle_direction: 0 });
  const sp = strip(page, "spindle");
  const fwd = sp.getByRole("button", { name: "Fwd", exact: true });
  const rev = sp.getByRole("button", { name: "Rev", exact: true });
  await expect(sp.locator("input.spRpmInput")).toHaveValue("1000");
  await press(page, fwd, TAP_MS);
  await press(page, rev, TAP_MS);
  await page.waitForTimeout(300);
  expect(await sent(), "a tap sends nothing").toEqual([]);
  // each direction sends the field's value, typed on the keypad — not the
  // start value (Codex R278 FI-I14)
  for (const [btn, cmd, rpm] of [[fwd, "spindle_forward", "1700"], [rev, "spindle_reverse", "1300"]] as const) {
    await preselect(page, rpm);
    await ctl({ op: "clearCmds" });
    await press(page, btn, HOLD_MS);
    await expect.poll(sent, cmd).toEqual([{ cmd, speed: Number(rpm) }]);
  }
});

/** The RPM preselection through its keypad, as the operator enters it. */
async function preselect(page: Page, rpm: string) {
  await strip(page, "spindle").locator("input.spRpmInput").click();
  const pad = page.locator(".nkStrip");
  for (const d of rpm) await pad.getByRole("button", { name: d, exact: true }).click();
  await expect(pad.locator(".nkExpr")).toHaveText(rpm);
  await pad.getByRole("button", { name: "Apply", exact: true }).click();
  await expect(strip(page, "spindle").locator("input.spRpmInput")).toHaveValue(rpm);
}

test("± move the preselection while the spindle stands, and send increase / decrease while it turns", async ({ page }) => {
  await open(page, { spindle_direction: 0 });
  const sp = strip(page, "spindle");
  const plus = sp.getByRole("button", { name: "Increase spindle speed", exact: true });
  const minus = sp.getByRole("button", { name: "Decrease spindle speed", exact: true });
  const rpm = sp.locator("input.spRpmInput");
  await plus.click();
  await expect(rpm, "standing: + raises the preselection by the increment").toHaveValue("1100");
  await minus.click();
  await minus.click();
  await expect(rpm).toHaveValue("900");
  expect(await sent(), "standing: nothing sent").toEqual([]);
  await ctl({ op: "status_delta", data: { spindle_direction: 1, spindle_speed: 900 } });
  await expect(sp.getByRole("button", { name: "Stop", exact: true })).toBeEnabled();
  await plus.click();
  await expect.poll(sent).toEqual([{ cmd: "spindle_increase" }]);
  await ctl({ op: "clearCmds" });
  await expect(minus).toBeEnabled();
  await minus.click();
  await expect.poll(sent).toEqual([{ cmd: "spindle_decrease" }]);
});

// F4 (machine day 2026-11-21): LinuxCNC reports the commanded speed NEGATIVE
// in reverse (sim 2026-12-09: Rev 1000 → −1000, + → −1100); the field, the
// head and the draft read its magnitude — rpmPreselect.ts.
test("in reverse the RPM field and the head follow the commanded speed's magnitude; a draft stands until taken (F4)", async ({ page }) => {
  await open(page, { spindle_direction: 0 });
  const sp = strip(page, "spindle");
  const rpm = sp.locator("input.spRpmInput");
  const head = sp.locator(".spNow");
  await ctl({ op: "status_delta", data: { spindle_direction: -1, spindle_speed: -1000 } });
  await expect(rpm).toHaveValue("1000");
  await expect(head).toContainText("1000 rpm");
  await ctl({ op: "status_delta", data: { spindle_speed: -1100 } });
  await expect(rpm, "+ in reverse: the field follows").toHaveValue("1100");
  await expect(head).toContainText("1100 rpm");
  await expect(head, "no sign in the head").not.toContainText(/[-−]/);
  // the running speed entered again is no draft: the next step mirrors
  await preselect(page, "1100");
  await ctl({ op: "status_delta", data: { spindle_speed: -1200 } });
  await expect(rpm, "the running speed was no draft").toHaveValue("1200");
  // a draft stands until the controller takes it (BG-27), then the field follows again
  await preselect(page, "1500");
  await ctl({ op: "status_delta", data: { spindle_speed: -1300 } });
  await expect(head).toContainText("1300 rpm");
  await expect(rpm, "the draft stands").toHaveValue("1500");
  await ctl({ op: "status_delta", data: { spindle_speed: -1500 } });
  await expect(head, "the controller took the draft").toContainText("1500 rpm");   // one frame each: never merged
  await ctl({ op: "status_delta", data: { spindle_speed: -1600 } });
  await expect(rpm, "taken: the field follows again").toHaveValue("1600");
});

// F4: the 200 ms latch dropped every second tap of a quick rhythm. Each tap is
// one step; the taps run on the PAGE's clock, 100 ms apart — the clock fixes
// the rhythm, so a latch shows as missing commands, never as a slow runner.
for (const dir of [1, -1] as const) {
  test(`± while turning: every tap of a quick rhythm is sent, + and − alike (${dir > 0 ? "Fwd" : "Rev"}, F4)`, async ({ page }) => {
    await open(page, { spindle_direction: dir, spindle_speed: dir * 1000 });
    const sp = strip(page, "spindle");
    const plus = sp.getByRole("button", { name: "Increase spindle speed", exact: true });
    const minus = sp.getByRole("button", { name: "Decrease spindle speed", exact: true });
    await expect(plus).toBeEnabled();
    await expect(minus).toBeEnabled();
    await plus.scrollIntoViewIfNeeded();
    const at = async (l: Locator) => { const b = (await l.boundingBox())!; return { x: b.x + b.width / 2, y: b.y + b.height / 2 }; };
    const p = await at(plus), m = await at(minus);
    const seq = [p, p, m, p, m, p, p];
    const times: number[] = [];
    await onPageClock(page, async () => {
      for (const c of seq) {
        times.push(await page.evaluate(() => Date.now()));
        await page.mouse.click(c.x, c.y);   // no locator: no wait for the button to be enabled again
        await page.clock.runFor(100);
      }
    });
    expect(times.slice(1).map((t, i) => t - times[i]!), "the taps 100 ms apart on the page's clock").toEqual(seq.slice(1).map(() => 100));
    await expect.poll(sent).toEqual(seq.map(c => ({ cmd: c === p ? "spindle_increase" : "spindle_decrease" })));
  });
}

// F4: + / − have no cooldown of their own, so a held key's repeat — which
// repeats the activation of a focused button — is filtered at the two buttons
// (each its own @keydown, so each is held here).
for (const [sign, name, cmd] of [["+", "Increase spindle speed", "spindle_increase"],
                                 ["−", "Decrease spindle speed", "spindle_decrease"]] as const) {
  test(`a held Enter or Space on the focused ${sign} steps once, a new press steps again — never Cycle Start (F4)`, async ({ page }) => {
    await open(page, { spindle_direction: 1, spindle_speed: 1000 });
    const btn = strip(page, "spindle").getByRole("button", { name, exact: true });
    await expect(btn).toBeEnabled();
    for (const key of ["Enter", "Space"]) {
      await ctl({ op: "clearCmds" });
      await btn.focus();
      for (let i = 0; i < 5; i++) await page.keyboard.down(key);   // the 2nd … 5th are repeats
      await page.keyboard.up(key);
      await expect.poll(sent, `${sign} ${key} held: one step`).toEqual([{ cmd }]);
      await page.keyboard.press(key);
      await expect.poll(sent, `${sign} ${key}: a new press steps again`).toEqual([{ cmd }, { cmd }]);
      await page.waitForTimeout(200);
      expect(await sent(), `${sign} ${key}: nothing else (Cycle Start)`).toEqual([{ cmd }, { cmd }]);
    }
  });
}

// What stays (F4, Codex R623): another command's latch still holds ± — a Fwd
// just sent — and a closed spindleManual sends nothing.
test("± right after a Fwd wait for its latch; a closed spindleManual sends nothing (F4)", async ({ page }) => {
  // turning in reverse, so + sends a command (standing it only moves the preselection)
  await open(page, { spindle_direction: -1, spindle_speed: -1000 });
  const sp = strip(page, "spindle");
  const fwd = sp.getByRole("button", { name: "Fwd", exact: true });
  const plus = sp.getByRole("button", { name: "Increase spindle speed", exact: true });
  await expect(sp.locator("input.spRpmInput")).toHaveValue("1000");
  await plus.scrollIntoViewIfNeeded();
  const pb = (await plus.boundingBox())!;
  const fb = (await fwd.boundingBox())!;
  await onPageClock(page, async () => {
    await page.mouse.move(fb.x + fb.width / 2, fb.y + fb.height / 2);
    await page.mouse.down();
    await page.clock.runFor(550);          // the hold fires at 500 ms: its 200 ms latch runs to 700
    await page.mouse.up();
    await page.mouse.click(pb.x + pb.width / 2, pb.y + pb.height / 2);   // inside the Fwd's latch
    await page.clock.runFor(300);          // the latch is over
    await page.mouse.click(pb.x + pb.width / 2, pb.y + pb.height / 2);
  });
  await expect.poll(sent).toEqual([{ cmd: "spindle_forward", speed: 1000 }, { cmd: "spindle_increase" }]);
  // spindleManual closed: + sends nothing
  const snap = (await ctl({ op: "snapshot" })) as { snapshot: { connect: { status: { data: { permissions: Record<string, boolean> } } } } };
  await ctl({ op: "clearCmds" });
  await ctl({ op: "status_delta", data: { permissions: { ...snap.snapshot.connect.status.data.permissions, spindleManual: false } } });
  await expect(plus).toBeDisabled();
  await page.mouse.click(pb.x + pb.width / 2, pb.y + pb.height / 2);
  await page.waitForTimeout(300);
  expect(await sent(), "spindleManual closed: nothing").toEqual([]);
});

test("Home All sends home_all on a hold — a tap sends nothing", async ({ page }) => {
  await open(page);
  await setLayoutState(page, XYZ, "unhomed");
  await ctl({ op: "clearCmds" });
  const home = strip(page, "setup").getByRole("button", { name: "Home All", exact: true });
  await press(page, home, TAP_MS);
  await page.waitForTimeout(300);
  expect(await sent(), "a tap sends nothing").toEqual([]);
  await press(page, home, HOLD_MS);
  await expect.poll(sent).toEqual([{ cmd: "home_all" }]);
});

// Home / Unhome per AXIS (package 3a F-HOME.S2b; operator Q349-1, Q363-4): the
// press sends the AXIS, the gateway names the joint; the state is read at the
// axis' joint (status home_axes), never at the axis index; a closed axis says
// the gateway's reason at the button.
test("Home per axis sends the axis and reads its homed state at the joint the gateway names", async ({ page }) => {
  // joint order Y X Z: axis X is joint 1, axis Y joint 0 — joint 1 homed only
  await open(page, {
    homed: false, homed_joints: [false, true, false],
    home_axes: [{ letter: "X", joint: 1, home: null, unhome: null }, { letter: "Y", joint: 0, home: null, unhome: null },
                { letter: "Z", joint: 2, home: null, unhome: null }],
  });
  const setup = strip(page, "setup");
  await expect(setup.getByRole("button", { name: "Unhome X", exact: true }), "X's joint (1) is homed").toBeVisible();
  await expect(setup.getByRole("button", { name: "Home Y", exact: true }), "Y's joint (0) is not").toBeVisible();
  await press(page, setup.getByRole("button", { name: "Home Y", exact: true }), HOLD_MS);
  await expect.poll(sent).toEqual([{ cmd: "home", axis: 1 }]);
  await ctl({ op: "clearCmds" });
  await press(page, setup.getByRole("button", { name: "Unhome X", exact: true }), HOLD_MS);
  await expect.poll(sent).toEqual([{ cmd: "unhome", axis: 0 }]);
});

test("a home group closes Home per axis with its reason; Unhome and Home All stay open", async ({ page }) => {
  const GROUP = "Homes X Y Z together (HOME_SEQUENCE -1) — Home All";
  await open(page, {
    homed: false, homed_joints: [false, false, true],
    home_axes: ["X", "Y", "Z"].map((letter, joint) => ({ letter, joint, home: GROUP, unhome: null })),
  });
  const setup = strip(page, "setup");
  const homeX = setup.getByRole("button", { name: "Home X", exact: true });
  await expect(homeX).toBeDisabled();
  // the wrapper carrying the reason (a has-locator is queried inside the wrapper: page-rooted)
  await expect(setup.locator(".btnTip", { has: page.getByRole("button", { name: "Home X", exact: true }) }))
    .toHaveAttribute("title", GROUP);
  await expect(setup.getByRole("button", { name: "Unhome Z", exact: true }), "Unhome has no group rule").toBeEnabled();
  await expect(setup.getByRole("button", { name: "Home All", exact: true })).toBeEnabled();
});
