import { test, expect, type Page, type Locator } from "./test";
import { holdMouse, installHoldClock, onPageClock } from "./holdClock";
import { ctl, MOCK } from "./ctl";
import { Folder, serve, rev } from "./macroFolder";
import { fulfillText, publishFile, routeText, sourceOf } from "./programFixture";

// Design wave D6 (operator decision 2026-09-25, UI-D02 / N95): starting
// motion is a HOLD, like every other motion button —
//
//   - Start, Step and Resume fire on a complete hold only; a tap sends
//     nothing and says so at the control. Pause and Abort stay taps.
//   - Start with a selected line only OPENS the Run-from-line dialog (no
//     motion, a tap); the dialog's action is the hold, bound to the program
//     and the line.
//   - A macro without parameters runs on a hold bound to its command: a
//     command saved by another client during the hold cancels it, and the
//     next hold runs exactly the visible command once.
//   - A macro with parameters opens its dialog on a tap; Enter in a field
//     moves on and never executes; Execute is a hold bound to the values;
//     the send checks the button's own class (`probe`, not `ready`).
//
// The worker's own mock (e2e/test.ts): its state is this test's alone, reset
// and checked before every test.

const PERMS_ALL = {
  idle: true, jog: true, override: true, ready: true, run: true, pause: false,
  resume: false, step: true, abort: true, spindleStop: true, probe: true, zero: true,
  machineFrame: true, probeCycle: true, toolMeasure: true, goZero: true, planeFrame: true,
  touchoff: true, touchoffRotary: true, twpCapture: true,
  surfaceComp: true, surfaceScan: true, safety: true, setup: true, sourceWrite: true, toolTableWrite: true, armed: true, always: true,
  // button gates D
  programLoad: true, modeManual: true, modeCoord: true, parameterRead: true, g30Write: true, spindleManual: true, armEnable: true, estopReset: true,
};
const PROGRAM = "(program A)\nG0 X0\nG1 X10 F100\nG1 Y10\nM2\n";
/** The macro files on the bar: park (no parameters, a hold) and face_top
 *  (parameters, a dialog) — macroFolder.ts; the earlier settings macros were
 *  dropped 2026-10-02. */
const BAR = { macros: { macros: [] }, macroBar: { bar: ["park", "face_top"] } };
const HOLD_MS = 700;   // > HOLD_FIRE_MS (500)

// What the TEST's actions sent: the page's own frames and reads drop out, as in
// g30.spec / toolsetter-setup.spec — ToolStrip reads the table 300 ms after the
// connect and on a tool change, on its own schedule; on a slow runner such a
// read landed 32 ms after a test's clearCmds (CI 43630215898, its replay log).
const PAGE_OWN = ["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat"];
async function sent(): Promise<{ cmd?: string; text?: string; line?: number }[]> {
  const r = await ctl({ op: "lastCmds" }) as { cmds?: { cmd?: string; text?: string; line?: number }[] };
  return (r.cmds ?? []).filter(c => !PAGE_OWN.includes(c.cmd ?? ""));
}
const count = async (cmd: string) => (await sent()).filter(c => c.cmd === cmd).length;

// The fingerprint GET /gcode names for the text it serves (Codex R17 XZ-07).
const WITH_M600 = "(program M)\nT5 M600\nG90 G54 G0 X10 Y20\nG1 X11 F100\nG1 X12\nM2\n";
// the fingerprints the gateway names (programFixture: the bytes' sha256)
const SOURCE_A = sourceOf(PROGRAM), SOURCE_M = sourceOf(WITH_M600);

async function ready(page: Page, settings: Record<string, unknown> = {}, folder?: Folder) {
  // every hold here runs on the page's clock (holdClock.ts, hold after a stall)
  await installHoldClock(page);
  await ctl({ op: "reset" });
  await page.setViewportSize({ width: 1600, height: 1000 });
  if (folder) await serve(page, folder);
  await routeText(page, PROGRAM);
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await ctl({ op: "status_delta", data: { active_file: "/A.ngc", homed: [1, 1, 1], permissions: PERMS_ALL } });
  await ctl({ op: "raw", frame: { type: "settings_init", settings } });
  await publishFile("/A.ngc", 700, PROGRAM);
  await expect(page.locator(".codeLine").first()).toContainText("(program A)");
  await ctl({ op: "clearCmds" });
}

/** Press with the mouse for `ms`, then release — a tap or a hold. */
async function press(page: Page, target: Locator, ms: number) {
  // a gate change re-renders the button (its .btnTip wrapper): wait for a box
  await expect(target).toBeVisible();
  let box = await target.boundingBox();
  for (let i = 0; !box && i < 40; i++) { await page.waitForTimeout(50); box = await target.boundingBox(); }
  if (!box) throw new Error("press: the control has no box");
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await holdMouse(page, ms);
}

test.afterEach(async () => { await ctl({ op: "reset" }); });

test("Start, Step and Resume fire on a complete hold only — a tap says why; Pause stays a tap", async ({ page }) => {
  await ready(page);
  const start = page.getByRole("button", { name: "Start", exact: true });
  await press(page, start, 120);
  await expect(page.locator("[data-btn-hint]")).toHaveText("Hold to activate");
  await page.waitForTimeout(300);
  expect(await count("cycle_start"), "a tap starts nothing").toBe(0);
  await press(page, start, HOLD_MS);
  await expect.poll(() => count("cycle_start")).toBe(1);

  const step = page.getByRole("button", { name: "Step", exact: true });
  await press(page, step, 120);
  await page.waitForTimeout(300);
  expect(await count("auto_step")).toBe(0);
  await press(page, step, HOLD_MS);
  await expect.poll(() => count("auto_step")).toBe(1);

  // Running: Pause is a tap. Paused: Resume is a hold.
  await ctl({ op: "status_delta", data: { permissions: { ...PERMS_ALL, pause: true, run: false } } });
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await expect.poll(() => count("cycle_pause")).toBe(1);
  await ctl({ op: "status_delta", data: { paused: true, permissions: { ...PERMS_ALL, pause: false, resume: true, run: false } } });
  const resume = page.getByRole("button", { name: "Resume", exact: true });
  await press(page, resume, 120);
  await page.waitForTimeout(300);
  expect(await count("cycle_resume")).toBe(0);
  await press(page, resume, HOLD_MS);
  await expect.poll(() => count("cycle_resume")).toBe(1);
});

test("Run from line: Start only opens the dialog on a tap; the dialog's action is a hold bound to the program and the line", async ({ page }) => {
  await ready(page, { machine: { runFromLine: true, rflSpindleDir: "off" } });
  await page.locator(".codeLine").nth(2).click();
  const start = page.getByRole("button", { name: "Start L3", exact: true });
  await start.click();
  const dialog = page.getByRole("dialog", { name: "Run from Line 3", exact: true });
  await expect(dialog).toBeVisible();
  const run = dialog.getByRole("button", { name: "Run from Line 3", exact: true });
  await press(page, run, 120);
  await page.waitForTimeout(300);
  expect(await count("auto_run"), "a tap on the action runs nothing").toBe(0);
  await press(page, run, HOLD_MS);
  // Bound to what the dialog showed (Codex R16/R17 XZ-07): the gateway
  // refuses an auto_run whose program, text revision or text is no longer
  // the loaded one.
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "auto_run")
    .map(c => [c.line, (c as { file?: string }).file, (c as { version?: number }).version,
      (c as { source?: string }).source])).toEqual([[3, "/A.ngc", 700, SOURCE_A]]);
});

test("Run from line with a pre-measurement is ONE auto_run carrying the toolsetter's values and its program — nothing waits in the browser (Codex R16 XZ-07)", async ({ page }) => {
  await ready(page, { machine: { runFromLine: true, rflSpindleDir: "off" },
    toolsetter: { touchX: 0, touchY: 0, touchZ: -300, fastFeed: 200, slowFeed: 20, traverseFeed: 500,
                  maxZTravel: 180, retractDist: 2, spindleZeroHeight: 180 } });
  await routeText(page, WITH_M600);
  await publishFile("/A.ngc", 701, WITH_M600);
  await expect(page.locator(".codeLine").first()).toContainText("(program M)");
  await ctl({ op: "clearCmds" });
  await page.locator(".codeLine").nth(4).click();
  await page.getByRole("button", { name: "Start L5", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Run from Line 5", exact: true });
  await press(page, dialog.getByRole("button", { name: "Measure T5 + Run from Line 5", exact: true }), HOLD_MS);
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toEqual(["auto_run"]);
  const [run] = await sent() as { [k: string]: unknown }[];
  expect(run).toMatchObject({ line: 5, pre_tool: 5, file: "/A.ngc", version: 701, source: SOURCE_M, entry_x: 11, entry_y: 20 });
  expect(run.probe_vars).toMatchObject({ "3102": -300, "3004": 200 });
  // Another program arriving now changes nothing that was sent.
  await ctl({ op: "status_delta", data: { active_file: "/B.ngc" } });
  await publishFile("/B.ngc", 702);
  await page.waitForTimeout(400);
  expect((await sent()).map(c => c.cmd)).toEqual(["auto_run"]);
});

// ── A new revision of the SAME program (UI-DI05) ──
// The holds were keyed to the path alone: a re-published /A.ngc during a
// hold ran the confirmed action on the new program, and Run from line sent
// the OLD text's entry position. The arrival of the revision cancels a
// running hold even while its text is still being fetched; until the text
// has landed Start, Step and the Run-from-line action wait.
// Each later revision names itself on line 1 and starts at X20.
const programV = (v: string) => `(program A${v})\nG0 X20\nG1 X10 F100\nG1 Y10\nM2\n`;

/** Serve the program text per version (`v=`), the new one late. */
async function serveRevisions(page: Page, late: Record<string, number>) {
  await page.route("**/gcode?*", async route => {
    const v = new URL(route.request().url()).searchParams.get("v") ?? "";
    if (late[v] !== undefined) await new Promise(r => setTimeout(r, late[v]));
    await fulfillText(route, { contentType: "text/plain", body: Number(v) > 700 ? programV(v) : PROGRAM });
  });
}
/** Hold `target`; `during` runs 100 ms in; true when the hold was cancelled. */
async function holdWhile(page: Page, target: Locator, during: () => Promise<void>) {
  await expect(target).toBeVisible();   // read the geometry after the signal: shown
  // ONE read of the element that is there NOW: a re-render between the
  // visibility check and a separate boundingBox() left that null under load
  // (round gate 2026-11-21, 1 of 1010 — passed 3/3 alone)
  const box = await target.evaluate(el => { const r = el.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height }; });
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await onPageClock(page, async () => {
    await page.mouse.down();
    await page.clock.runFor(100);
    await during();
    await page.clock.runFor(HOLD_MS);
    await page.mouse.up();
  });
}
const republish = (version: number) =>
  publishFile("/A.ngc", version, version > 700 ? programV(String(version)) : PROGRAM);

test("a new revision of the same program cancels a Start, Step or Resume hold — at its arrival, the text still loading", async ({ page }) => {
  await ready(page);
  await serveRevisions(page, { "701": 1500, "702": 1500, "703": 1500 });
  const hint = page.locator("[data-btn-hint]");
  const cases: [string, string, number, () => Promise<void>][] = [
    ["Start", "cycle_start", 701, async () => {}],
    ["Step", "auto_step", 702, async () => {}],
    ["Resume", "cycle_resume", 703, async () => {
      await ctl({ op: "status_delta", data: { paused: true, permissions: { ...PERMS_ALL, pause: false, resume: true, run: false } } });
    }],
  ];
  for (const [name, cmd, version, prepare] of cases) {
    await prepare();
    const btn = page.getByRole("button", { name, exact: true });
    await holdWhile(page, btn, () => republish(version));
    await expect(hint, `${name}: the hold says it was cancelled`).toBeVisible();
    await page.waitForTimeout(200);
    expect(await count(cmd), `${name}: a new revision mid-hold runs nothing`).toBe(0);
    // The text lands; a complete hold now runs exactly once.
    await expect(page.locator(".codeLine").first()).toContainText(`(program A${version})`, { timeout: 5000 });
    await press(page, btn, HOLD_MS);
    await expect.poll(() => count(cmd), `${name}: the next complete hold`).toBe(1);
  }
});

test("while a revision's text is still loading, Start and Step wait — a hold there runs nothing", async ({ page }) => {
  await ready(page);
  await serveRevisions(page, { "701": 2500 });
  await republish(701);
  const start = page.getByRole("button", { name: "Start", exact: true });
  await press(page, start, HOLD_MS);
  await page.waitForTimeout(200);
  expect(await count("cycle_start"), "a hold on the stale text").toBe(0);
  await expect(page.locator(".codeLine").first()).toContainText("(program A701)", { timeout: 5000 });
  await press(page, start, HOLD_MS);
  await expect.poll(() => count("cycle_start")).toBe(1);
});

test("Run from line: a new revision cancels the action's hold, closes the dialog when the text changed, and the next run carries the new entry", async ({ page }) => {
  await ready(page, { machine: { runFromLine: true, rflSpindleDir: "off" } });
  await serveRevisions(page, { "701": 1500 });
  await page.locator(".codeLine").nth(2).click();
  await page.getByRole("button", { name: "Start L3", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Run from Line 3", exact: true });
  const run = dialog.getByRole("button", { name: "Run from Line 3", exact: true });
  await holdWhile(page, run, () => republish(701));
  await page.waitForTimeout(200);
  expect(await count("auto_run"), "a new revision mid-hold runs nothing").toBe(0);
  // The new text differs: a line of the old text is not a line of the new.
  await expect(page.locator(".codeLine").first()).toContainText("(program A701)", { timeout: 5000 });
  await expect(dialog, "the dialog of the old text closes").toHaveCount(0);
  await expect(page.getByRole("button", { name: "Start", exact: true }), "the selection is gone").toBeVisible();
  await page.locator(".codeLine").nth(2).click();
  await page.getByRole("button", { name: "Start L3", exact: true }).click();
  await press(page, page.getByRole("dialog", { name: "Run from Line 3", exact: true })
    .getByRole("button", { name: "Run from Line 3", exact: true }), HOLD_MS);
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "auto_run")
    .map(c => [c.line, (c as { entry_x?: number }).entry_x])).toEqual([[3, 20]]);
});

// Codex R783 MT-I262: what is confirmed is what was read — settings saved
// elsewhere while the dialog is open wait for its next opening.
test("Run from line: new presets from elsewhere change nothing in the open dialog, and it saves none back", async ({ page }) => {
  const machine = { runFromLine: true, rflSpindleDir: "forward", rflSpindleRpm: 8000, rflSafeZ: true };
  await ready(page, { machine });
  const open = async () => {
    await page.locator(".codeLine").nth(2).click();
    await page.getByRole("button", { name: "Start L3", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Run from Line 3", exact: true });
    return { dialog, dir: (n: string) => dialog.getByRole("radio", { name: n, exact: true }),
             rpm: dialog.getByLabel("Spindle Speed", { exact: true }), safeZ: dialog.getByRole("checkbox") };
  };
  const first = await open();
  await expect(first.rpm).toHaveValue("8000");
  await ctl({ op: "foreignSave", section: "machine",
              data: { ...machine, rflSpindleDir: "reverse", rflSpindleRpm: 4000, rflSafeZ: false } });
  await page.waitForTimeout(300);
  await expect(first.dir("Fwd")).toBeChecked();
  await expect(first.rpm).toHaveValue("8000");
  await expect(first.safeZ).toBeChecked();
  await press(page, first.dialog.getByRole("button", { name: "Run from Line 3", exact: true }), HOLD_MS);
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "auto_run"))
    .toEqual([expect.objectContaining({ line: 3, spindle_dir: "forward", spindle_speed: 8000, safe_z: true })]);
  await page.clock.runFor(1000);
  expect(await count("save_settings"), "the other one's safe Z stays").toBe(0);
  const second = await open();
  await expect(second.dir("Rev")).toBeChecked();
  await expect(second.rpm).toHaveValue("4000");
  await expect(second.safeZ).not.toBeChecked();
  // a choice is for this run: cancelled, the next opening has the held ones again
  await second.safeZ.click({ force: true });
  await second.dir("Fwd").click({ force: true });
  await second.dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("button", { name: "Start L3", exact: true }).click();   // the line is still the selected one
  const third = second;
  await expect(third.dir("Rev")).toBeChecked();
  await expect(third.safeZ).not.toBeChecked();
  // ... and run with another choice, no setting is saved
  await third.safeZ.click({ force: true });
  await ctl({ op: "clearCmds" });
  await press(page, third.dialog.getByRole("button", { name: "Run from Line 3", exact: true }), HOLD_MS);
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "auto_run"))
    .toEqual([expect.objectContaining({ spindle_dir: "reverse", spindle_speed: 4000, safe_z: true })]);
  await page.clock.runFor(1000);
  expect(await count("save_settings")).toBe(0);
});

// Codex R794 MT794-01: before the connection's first settings nothing held is
// known — Start says so, no press falls back to a plain start, and only a new
// press opens the dialog, on what was read.
test("Run from line: Start waits for the connection's settings; nothing opens or starts by itself", async ({ page }) => {
  const machine = { runFromLine: true, rflSpindleDir: "forward", rflSpindleRpm: 8000, rflSafeZ: false };
  await ready(page, { machine });
  await page.locator(".codeLine").nth(2).click();
  const start = page.getByRole("button", { name: "Start L3", exact: true });
  const dialog = page.getByRole("dialog", { name: "Run from Line 3", exact: true });
  await start.click();
  await expect(dialog).toBeVisible();
  // the connection ends and comes back; its settings are held back
  await ctl({ op: "settingsOnHello", on: false });
  await ctl({ op: "clearCmds" });
  await ctl({ op: "shutdownClose" });
  await expect(dialog, "an open one closes").toHaveCount(0);
  await expect.poll(async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd: string }[]).some(c => c.cmd === "hello"), { timeout: 20_000 }).toBe(true);
  await expect(start, "connected again, its settings not read").toBeVisible();
  await ctl({ op: "clearCmds" });
  await expect(start).toBeDisabled();
  await start.click({ force: true });
  await expect(page.locator("[data-btn-hint]")).toHaveText(/Settings not read yet — wait/);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { machine: { ...machine, rflSpindleDir: "reverse", rflSpindleRpm: 6000, rflSafeZ: true } } } });
  await expect(start).toBeEnabled();
  await page.clock.runFor(1000);
  await expect(dialog, "never by itself").toHaveCount(0);
  expect((await sent()).filter(c => ["auto_run", "cycle_start"].includes(c.cmd!))).toEqual([]);
  await start.click();
  await expect(dialog.getByRole("radio", { name: "Rev", exact: true })).toBeChecked();
  await expect(dialog.getByLabel("Spindle Speed", { exact: true })).toHaveValue("6000");
  await expect(dialog.getByRole("checkbox")).toBeChecked();
  // ... and they are what is sent, once; nothing is saved
  await press(page, dialog.getByRole("button", { name: "Run from Line 3", exact: true }), HOLD_MS);
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "auto_run"))
    .toEqual([expect.objectContaining({ line: 3, spindle_dir: "reverse", spindle_speed: 6000, safe_z: true })]);
  await page.clock.runFor(1000);
  expect(await count("auto_run")).toBe(1);
  expect(await count("save_settings")).toBe(0);
});

// Codex R795 MT-I280: with safe Z off only the dialog's own move to the start
// position retracts (the gateway adds it: test_command_dispatch). An X/Y move
// that stands ON the start line is the program's — nothing is asked before it.
test("Run from line, safe Z off: the job names an entry for a position before the line, and none for a move on it", async ({ page }) => {
  await ready(page, { machine: { runFromLine: true, rflSpindleDir: "off", rflSpindleRpm: 0, rflSafeZ: false } });
  const text = "(program Z)\nG90\nG0 X20 Y10\nG1 X30 F100\nM2\n";
  await routeText(page, text);
  await publishFile("/A.ngc", 701, text);
  await expect(page.locator(".codeLine").first()).toContainText("(program Z)");
  const job = async (line: number) => {
    await ctl({ op: "clearCmds" });
    await page.locator(".codeLine").nth(line - 1).click();
    await page.getByRole("button", { name: `Start L${line}`, exact: true }).click();
    const dialog = page.getByRole("dialog", { name: `Run from Line ${line}`, exact: true });
    await expect(dialog.getByRole("checkbox")).not.toBeChecked();
    const position = await dialog.getByText("Start Position", { exact: true }).count();
    await press(page, dialog.getByRole("button", { name: `Run from Line ${line}`, exact: true }), HOLD_MS);
    await expect.poll(() => count("auto_run")).toBe(1);
    return { position, sent: (await sent()).find(c => c.cmd === "auto_run")! };
  };
  const on = await job(3);
  expect(on.position, "the dialog names no move of its own").toBe(0);
  for (const key of ["safe_z", "entry_x", "entry_y"]) expect(on.sent, "the program's own move").not.toHaveProperty(key);
  const after = await job(4);
  expect(after.position).toBe(1);
  expect(after.sent).toMatchObject({ line: 4, entry_x: 20, entry_y: 10 });
  expect(after.sent, "the gateway adds the retract").not.toHaveProperty("safe_z");
});

test("a line selection belongs to its program: another program clears it", async ({ page }) => {
  await ready(page, { machine: { runFromLine: true, rflSpindleDir: "off" } });
  await page.locator(".codeLine").nth(2).click();
  await expect(page.getByRole("button", { name: "Start L3", exact: true })).toBeVisible();
  await ctl({ op: "status_delta", data: { active_file: "/B.ngc" } });
  await expect(page.getByRole("button", { name: "Start", exact: true }), "B's Start is no run from A's line").toBeVisible();
});

// ── Two independent option groups, two native names (UI-DI07) ──
// The Run-from-line dialog's spindle preset and Settings' DEFAULT preset
// shared the native radio name `rflSpindleDir`: mounting Settings (any
// section) unchecked the dialog's choice while its model still held it —
// the sent preset and the visible one disagreed.
const PRESETS = [["reverse", "Rev"], ["off", "Stop"], ["forward", "Fwd"]] as const;
const checkedIn = (group: Locator) => group.locator("label").filter({ has: group.page().locator("input:checked") });

test("the Run-from-line preset and Settings' default preset never uncheck each other — both orders, every value", async ({ page }) => {
  await ready(page, { machine: { runFromLine: true, rflSpindleDir: "forward", rflSpindleRpm: 8000 } });
  const runGroup = page.getByRole("radiogroup", { name: "Spindle preset", exact: true });
  const defaultGroup = page.getByRole("radiogroup", { name: "Default Spindle Preset", exact: true });
  for (const [value, label] of PRESETS) {
    for (const order of ["dialog first", "settings first"]) {
      await ctl({ op: "clearCmds" });
      if (order === "settings first") {
        // Settings mounted and closed before the dialog opens.
        await page.getByRole("button", { name: "Settings", exact: true }).click();
        await page.getByRole("button", { name: "Close settings", exact: true }).click();
      }
      await page.locator(".codeLine").nth(2).click();
      await page.getByRole("button", { name: "Start L3", exact: true }).click();
      await runGroup.getByText(label, { exact: true }).click();
      await expect(checkedIn(runGroup)).toHaveText(label);
      // Settings over the dialog, on a section other than Machine, then Machine.
      await page.getByRole("button", { name: "Settings", exact: true }).click();
      const sections = page.getByRole("tablist", { name: "Settings sections", exact: true });
      await sections.getByRole("tab", { name: "Display", exact: true }).click();
      await expect(checkedIn(runGroup), `${order}, ${label}: under Settings`).toHaveText(label);
      await sections.getByRole("tab", { name: "Machine", exact: true }).click();
      await expect(checkedIn(defaultGroup), "Settings shows the saved default").toHaveText("Fwd");
      await expect(checkedIn(runGroup), `${order}, ${label}: beside the default group`).toHaveText(label);
      await page.getByRole("button", { name: "Close settings", exact: true }).click();
      await expect(checkedIn(runGroup), `${order}, ${label}: after Settings`).toHaveText(label);
      // The visible choice is the sent one.
      await press(page, page.getByRole("dialog", { name: "Run from Line 3", exact: true })
        .getByRole("button", { name: "Run from Line 3", exact: true }), HOLD_MS);
      await expect.poll(async () => (await sent()).filter(c => c.cmd === "auto_run")
        .map(c => (c as { spindle_dir?: string }).spindle_dir ?? "off")).toEqual([value]);
    }
  }
});

// (A macro without parameters on a hold, a revision saved during the hold:
// macros.spec "another client's save during a bar hold cancels it".)

// ── Package 5, stage A: the bar moves with the orientation ──
// Portrait puts the macro bar in the viewer column, landscape under the
// content: an orientation change mounts a NEW bar. A hold in progress ends
// with the old button — nothing runs, the next full hold runs once; a
// focused macro keeps its focus on the same macro (by its id); an open
// parameter dialog returns to the new button when it closes.
test("an orientation change mid-hold runs nothing; the focus and an open dialog's return follow the macro", async ({ page }) => {
  // the hold's 500 ms run on the test's clock: it stands while the bar
  // moves — under load the new layout took longer than the hold, which then
  // ran on the old button: the case was gone (the parallel measurement,
  // 2026-11-03). A hold that outlives its button fires in the runFor below.
  await installHoldClock(page);
  await ready(page, BAR, new Folder());
  const PORTRAIT = { width: 1000, height: 1400 }, LANDSCAPE = { width: 1600, height: 1000 };
  const park = () => page.locator(".macroBar").getByRole("button", { name: "Park", exact: true });
  // read its box once it is there — a box read before the bar rendered is
  // null (the compensation package's round gate, run 1, under full load)
  await expect(park()).toBeVisible();
  const box = (await park().boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  // a second ahead: the page's clock started at this machine's time and runs
  // with it — `page time + 50 ms` was in the past by its arrival under load
  await page.clock.pauseAt(Date.now() + 1_000);
  await page.mouse.down();
  await page.setViewportSize(PORTRAIT);
  await expect(page.locator(".viewerColumn .macroBar"), "the bar moved into the viewer column").toBeVisible();
  // the finger stays the whole hold time (a release before it is a tap,
  // which ends any hold): a hold that outlived its button fires here
  await page.clock.runFor(HOLD_MS);
  await page.mouse.up();
  await page.clock.resume();
  await page.waitForTimeout(300);
  expect(await count("run_macro"), "the hold ended with its button").toBe(0);
  await press(page, park(), HOLD_MS);
  await expect.poll(() => count("run_macro"), { message: "a full hold on the new button runs once" }).toBe(1);
  // the focus follows the macro, not a position — on the enabled button: the
  // run's busy latch disables it for its cooldown, and focus() on a disabled
  // button does nothing (the full gate met it there, 2026-10-13)
  await expect(park(), "the run's busy latch is over").toBeEnabled();
  await park().focus();
  await expect(park()).toBeFocused();
  await page.setViewportSize(LANDSCAPE);
  await expect(page.locator(".viewerColumn .macroBar")).toHaveCount(0);
  await expect(park(), "focus on the same macro in the new bar").toBeFocused();
  // an open parameter dialog returns to the new button
  const face = () => page.locator(".macroBar").getByRole("button", { name: "Face top", exact: true });
  await face().click();
  const dialog = page.getByRole("dialog", { name: "Face top" });
  await expect(dialog).toBeVisible();
  await page.setViewportSize(PORTRAIT);
  await expect(page.locator(".viewerColumn .macroBar")).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(face(), "the dialog returned to the new Face top").toBeFocused();
  expect(await count("run_macro"), "nothing else ran").toBe(1);
});

// ── The parameter dialog follows its macro file (UI-DI08) ──
// The dialog reads its file live by name — a new revision, a new parameter
// set or the file's deletion cancels the Execute hold; entered values stay,
// a new parameter shows its default, and the next complete hold runs exactly
// the visible revision with the visible values once.
const runs = async () => (await sent()).filter(c => c.cmd === "run_macro") as { name?: string; revision?: string; args?: number[] }[];
/** A value through the field's keypad, the operator's way. */
async function enterValue(page: Page, field: Locator, value: string) {
  await field.click();
  await page.keyboard.press("Control+A");
  await page.keyboard.type(value);
  await page.keyboard.press("Enter");
  await expect(field).toHaveValue(value);
}
test("a macro revision saved during the dialog's Execute hold cancels it; the next hold runs the visible revision once", async ({ page }) => {
  const folder = new Folder();
  await ready(page, BAR, folder);
  const hint = page.locator("[data-btn-hint]");
  const dialog = page.getByRole("dialog");
  const execute = dialog.getByRole("button", { name: "Execute", exact: true });
  const face = folder.files.get("face_top")!;
  const meta = face.meta as { title: string; params: Record<string, unknown>[] };
  const changed = (version: number) => ctl({ op: "raw", frame: { type: "macros_changed", version } });

  // 1. A new revision (and title) of the same file.
  await page.locator(".macroBar").getByRole("button", { name: "Face top", exact: true }).click();
  await holdWhile(page, execute, async () => {
    folder.touch("face_top", face.text.replace("(MACRO Face top)", "(MACRO Face deep)"));
    face.meta = { ...meta, title: "Face deep" };
    await changed(2);
  });
  await expect(hint).toHaveText("Selection changed — hold again");
  expect(await runs(), "the old revision did not run").toEqual([]);
  await expect(page.getByRole("dialog", { name: "Face deep", exact: true })).toBeVisible();
  await press(page, execute, HOLD_MS);
  await expect.poll(runs).toEqual([expect.objectContaining({ name: "face_top", revision: rev(face.text), args: [0.5, 600] })]);

  // 2. A new parameter: the entered value stays, the new one shows its default.
  await ctl({ op: "clearCmds" });
  await page.locator(".macroBar").getByRole("button", { name: "Face deep", exact: true }).click();
  const feed = dialog.getByLabel("Feed", { exact: true });
  await enterValue(page, feed, "250");
  await holdWhile(page, execute, async () => {
    folder.touch("face_top", face.text.replace("(PARAM 2 feed", '(PARAM 3 clear "Clearance Z" length 5 min=1 max=100)\n(PARAM 2 feed'));
    face.meta = { ...face.meta, params: [...meta.params,
      { n: 3, key: "clear", label: "Clearance Z", unit: "length", default: 5, min: 1, max: 100, integer: false }] };
    await changed(3);
  });
  expect(await runs(), "a new parameter set cancels").toEqual([]);
  await expect(feed, "the entered value stays").toHaveValue("250");
  await expect(dialog.getByLabel("Clearance Z", { exact: true }), "the new parameter's default").toHaveValue("5");
  await press(page, execute, HOLD_MS);
  await expect.poll(runs).toEqual([expect.objectContaining({ name: "face_top", revision: rev(face.text), args: [0.5, 250, 5] })]);

  // 3. The file deleted: the hold ends, nothing runs, the dialog says so.
  await ctl({ op: "clearCmds" });
  await page.locator(".macroBar").getByRole("button", { name: "Face deep", exact: true }).click();
  await holdWhile(page, execute, async () => {
    folder.files.delete("face_top");
    await changed(4);
  });
  await page.waitForTimeout(200);
  expect(await runs(), "a deleted macro runs nothing").toEqual([]);
  await expect(dialog.getByRole("alert")).toContainText("removed");
  await expect(execute).toBeDisabled();
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(dialog).toHaveCount(0);
});

test("a macro with parameters opens on a tap; Enter opens a field's keypad and never executes; Execute is a hold bound to the values", async ({ page }) => {
  const folder = new Folder();
  await ready(page, BAR, folder);
  await page.locator(".macroBar").getByRole("button", { name: "Face top", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Face top", exact: true });
  await expect(dialog).toBeVisible();
  const depth = dialog.getByLabel("Depth", { exact: true });
  const feed = dialog.getByLabel("Feed", { exact: true });
  // A macro's parameters are numbers: Enter opens the field's keypad (the
  // number-field contract), Enter there applies and hands the focus back.
  await depth.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".nkStrip")).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page.locator(".nkStrip")).toHaveCount(0);
  await expect(depth).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(feed).toBeFocused();
  const execute = dialog.getByRole("button", { name: "Execute", exact: true });
  await execute.focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Space");
  await page.waitForTimeout(300);
  expect(await count("run_macro"), "Enter and Space never execute").toBe(0);
  await expect(dialog).toBeVisible();
  // The hold runs the entered values (a value changed during a hold re-keys
  // it: useMacros.test.ts — a number field takes values only through its
  // keypad, which no pointer holding Execute can reach).
  await enterValue(page, feed, "300");
  await press(page, execute, 120);
  expect(await count("run_macro"), "a tap runs nothing").toBe(0);
  await press(page, execute, HOLD_MS);
  await expect.poll(runs).toEqual([expect.objectContaining({ name: "face_top", revision: rev(folder.files.get("face_top")!.text), args: [0.5, 300] })]);
  // The send checks the button's class: probe closed (ready open) → dimmed.
  await ctl({ op: "status_delta", data: { permissions: { ...PERMS_ALL, probe: false } } });
  await expect(page.locator(".macroBar").getByRole("button", { name: "Park", exact: true })).toBeDisabled();
});

// Codex R795 Q795-1: "Start L3" opens a dialog; the space bar and the pad
// have none, and a plain start would run the program from its top.
/** Run from line on, both ways to a direct Cycle Start: the space bar with
 *  nothing focused and a pad's A button. */
async function directStarts(page: Page) {
  await page.addInitScript(() => {
    const pad = { id: "Test Pad (Vendor: 045e Product: 028e)", index: 0, connected: true, mapping: "standard", timestamp: 0,
                  axes: [0, 0, 0, 0], buttons: Array.from({ length: 17 }, () => ({ pressed: false, touched: false, value: 0 })) };
    (window as unknown as { __pad: typeof pad }).__pad = pad;
    Object.defineProperty(navigator, "getGamepads", { value: () => [pad, null, null, null] });
  });
  const machine = { runFromLine: true };
  const settings = { machine, keyboard: { buttonsEnabled: true }, gamepad: { buttonsEnabled: true } };
  await ready(page, settings);
  await page.clock.runFor(200);
  const padA = async (on: boolean) => {
    await page.evaluate((v) => {
      const b = (window as unknown as { __pad: { buttons: { pressed: boolean; value: number }[] } }).__pad.buttons[0]!;
      b.pressed = v; b.value = v ? 1 : 0;   // A: Start by default
    }, on);
    await page.clock.runFor(100);
  };
  const line = (n: number) => page.locator(".codeLine").nth(n - 1);
  const ways = {
    space: async () => { await page.keyboard.press("Space"); await page.clock.runFor(100); },
    pad: async () => { await padA(true); await padA(false); },
  };
  const starts = async () => (await sent()).filter(c => ["cycle_start", "auto_run", "cycle_resume", "cycle_pause"].includes(c.cmd!)).map(c => c.cmd);
  const blurred = () => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  return { settings, line, ways, starts, blurred };
}

test("a selected line: the space bar and the gamepad start nothing and say so once per press", async ({ page }) => {
  test.setTimeout(60_000);
  const { settings, line, ways, starts, blurred } = await directStarts(page);
  const said = (n: number) => `Line ${n} selected — press Start L${n} or deselect it`;
  // both ways, with the button open and while it waits for the settings; every
  // press with a line of its own, so its note is told from the one before
  // without waiting for that to go (a jump of the page's clock made the shown
  // status old, and an old one refuses the press silently — status truth)
  let n = 1;
  for (const waiting of [false, true]) {
    if (waiting) {
      await ctl({ op: "settingsOnHello", on: false });
      await ctl({ op: "clearCmds" });
      await ctl({ op: "shutdownClose" });
      await expect.poll(async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd: string }[]).some(c => c.cmd === "hello"), { timeout: 20_000 }).toBe(true);
      await expect(page.getByRole("button", { name: `Start L${n}`, exact: true })).toBeDisabled();
    }
    for (const [name, go] of Object.entries(ways)) {
      await line(++n).click();
      const start = page.getByRole("button", { name: `Start L${n}`, exact: true });
      await (waiting ? expect(start).toBeDisabled() : expect(start).toBeEnabled());
      const note = page.locator(".statusBanner").getByText(said(n), { exact: true });
      await expect(note).toHaveCount(0);
      await blurred();
      await ctl({ op: "clearCmds" });
      await go();
      await expect(note, `${name}, waiting ${waiting}`).toBeVisible();
      expect(await starts(), `${name}, waiting ${waiting}`).toEqual([]);
      await expect(page.getByRole("dialog")).toHaveCount(0);
    }
  }
  await ctl({ op: "raw", frame: { type: "settings_init", settings } });
  await expect(page.getByRole("button", { name: `Start L${n}`, exact: true })).toBeEnabled();
  await page.clock.runFor(1000);
  expect(await starts(), "never by itself").toEqual([]);
  await expect(page.getByRole("button", { name: "Messages (0)", exact: true }), "none unread").toBeVisible();
  await page.getByRole("button", { name: "Messages (0)", exact: true }).click();
  expect(n, "four presses, lines 2 to 5").toBe(5);
  for (let i = 2; i <= n; i++) await expect(page.locator("td.msgText").filter({ hasText: said(i) }), "one per press").toHaveCount(1);
});

test("a selected line: a pause still resumes and a run still pauses; deselected, on line 1 or with the mode off they start", async ({ page }) => {
  test.setTimeout(60_000);
  const { settings, line, ways, starts, blurred } = await directStarts(page);
  await line(3).click();
  await expect(page.getByRole("button", { name: "Start L3", exact: true })).toBeEnabled();
  // paused and running keep their meaning with the line selected
  await ctl({ op: "status_delta", data: { paused: true, permissions: { ...PERMS_ALL, resume: true, run: false } } });
  await expect(page.getByRole("button", { name: "Resume", exact: true })).toBeEnabled();
  for (const go of Object.values(ways)) { await blurred(); await go(); await page.clock.runFor(400); }   // past the 200 ms repeat guard
  await expect.poll(starts).toEqual(["cycle_resume", "cycle_resume"]);
  await ctl({ op: "clearCmds" });
  await ctl({ op: "status_delta", data: { paused: false, permissions: { ...PERMS_ALL, pause: true, run: false } } });
  await expect(page.getByRole("button", { name: "Pause", exact: true })).toBeEnabled();
  await blurred();
  await ways.space();
  await expect.poll(starts).toEqual(["cycle_pause"]);
  await ctl({ op: "status_delta", data: { permissions: PERMS_ALL } });
  // deselected, line 1, and the mode off: a plain start from both
  const normal = page.getByRole("button", { name: "Start", exact: true });
  for (const [what, set] of [
    ["deselected", () => line(3).click()],
    ["line 1", () => line(1).click()],
    ["the mode off", async () => { await line(3).click(); await ctl({ op: "raw", frame: { type: "settings_init", settings: { ...settings, machine: { runFromLine: false } } } }); }],
  ] as const) {
    await set();
    for (const [name, go] of Object.entries(ways)) {
      // the attempt before is over: a program ran and ended
      await ctl({ op: "clearCmds" });
      await expect(normal).toBeEnabled();
      await blurred();
      await go();
      await expect.poll(starts, { message: `${what}, ${name}` }).toEqual(["cycle_start"]);
      await page.clock.runFor(1500);
    }
  }
});
