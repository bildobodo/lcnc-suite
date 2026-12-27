import { test, expect, type Locator, type Page } from "./test";
import { ctl } from "./ctl";
import { HOLD_MS, PERMS_ALL } from "./startAskFixture";
import { PROFILES, VIEWPORTS, openLayout, settleLayout } from "./layout-fixtures";

// Surface compensation shows what the status reports (Codex R265, the function
// inventory's F-COMP S1/S2): an unread pin is "—", never OFF; an unread method
// checks nothing, never Cubic; a requested method is pending until the status
// shows it — the reported one stays checked, and "Not confirmed" after 5 s.

const DESKTOP = VIEWPORTS.find(v => v.name === "desktop")!;
const sent = async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd: string; [k: string]: unknown }[])
  .filter(c => c.cmd === "set_compensation_method" || c.cmd === "set_compensation");
// by role and name, as the operator meets them (a native radio or a choice)
const method = (page: Page, name: string) => page.locator(".sidePane").getByRole("radio", { name, exact: true });
const stepTab = (page: Page, name: string) => page.locator(".sidePane").getByRole("tablist", { name: "Surface map steps" }).getByRole("tab", { name });
/** The state as the Cut step's picture says it. */
const state = (page: Page) => page.locator(".sidePane .guideScene .tag .big");
const turn = (page: Page, to: "On" | "Off") => page.locator(".sidePane").getByRole("button", { name: to === "On" ? "Enable" : "Disable", exact: true });
/** Method, Show Surface and Reload Data stand behind More. */
const openMore = (page: Page) => page.locator(".sidePane").getByRole("button", { name: "More surface map settings" }).click();

async function open(page: Page, status: Record<string, unknown>) {
  await openLayout(page, PROFILES[0]!, DESKTOP);
  await settleLayout(page);
  const side = page.locator(".sidePane");
  await side.getByRole("tab", { name: "Probing", exact: true }).click();
  await side.getByRole("tab", { name: "Surface", exact: true }).click();
  await ctl({ op: "status_delta", data: { active_file: "", program_id: null, ...status } });
  await stepTab(page, "Cut").click();
  await ctl({ op: "clearCmds" });
}

test("unread pins are never OFF or Cubic: the state reads —, no method is checked, the switch is not on", async ({ page }) => {
  await open(page, { eoffset_enabled: null, comp_method: null });
  await expect(state(page)).toHaveText("—");
  await expect(turn(page, "On"), "nothing to switch from an unread state").toBeDisabled();
  await expect(turn(page, "Off")).toHaveCount(0);
  await openMore(page);
  for (const m of ["Nearest", "Linear", "Cubic"]) await expect(method(page, m), m).not.toBeChecked();
});

test("the reported state: ON with its method checked, OFF once the status says so", async ({ page }) => {
  await open(page, { eoffset_enabled: true, comp_method: 1 });
  await expect(state(page)).toHaveText("ON");
  await expect(turn(page, "Off")).toBeEnabled();
  await expect(turn(page, "On")).toHaveCount(0);
  await openMore(page);
  await expect(method(page, "Linear")).toBeChecked();
  await ctl({ op: "status_delta", data: { eoffset_enabled: false } });
  await expect(state(page)).toHaveText("OFF");
});

test("a chosen method is sent once and pending; the reported one stays checked, 'Not confirmed' after 5 s", async ({ page }) => {
  await open(page, { eoffset_enabled: false, comp_method: 1 });
  await openMore(page);
  const cubic = method(page, "Cubic");
  await cubic.click();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_compensation_method", method: 2 })]);
  await expect(cubic, "not checked before the status shows it").not.toBeChecked();
  await expect(method(page, "Linear")).toBeChecked();
  await expect(cubic).toHaveAttribute("aria-busy", "true");
  await expect(page.locator(".btnHint")).toHaveText("Not confirmed — the machine shows Linear", { timeout: 7000 });
  await expect(cubic).not.toBeChecked();
  await expect(method(page, "Linear")).toBeChecked();
  // the status confirms a later choice
  await cubic.click();
  await ctl({ op: "status_delta", data: { comp_method: 2 } });
  await expect(cubic).toBeChecked();
  await expect(cubic).not.toHaveAttribute("aria-busy", "true");
});

// Surface map stage 1: only a complete scan's map may be switched on, and the
// dialog says what changed since its scan — nothing in the usual case.
test.use({ timezoneId: "Europe/Zurich" });
const MAP = { id: 77, at: Date.UTC(2026, 11, 25, 16, 5) / 1000, points: 25, fixture: 1, zero_z: -30, z: [-0.12, 0.38],
              corners: [[0, 0], [100, 0], [100, 100], [0, 100]], earlier: false };
const setMap = (surface_map: unknown) => ctl({ op: "status_delta", data: {}, envelope: { surface_map } });
const zero = (g5x_index: number, z: number) =>
  ({ g5x_index, g5x_offset: [0, 0, z, 0, 0, 0, 0, 0, 0], g92_offset: Array(9).fill(0) });

test("a switch that is not answered: the note offers Off, whatever the pin says", async ({ page }) => {
  // an ON on its way closes what starts a program or an MDI line; the way out of it stays open
  await open(page, { eoffset_enabled: false, comp_method: 1, permissions: { ...PERMS_ALL, ready: false, probe: false, surfaceComp: false, surfaceScan: false } });
  const off = page.locator(".sidePane").getByRole("button", { name: "Disable", exact: true });
  await expect(off).toHaveCount(0);
  await ctl({ op: "status_delta", data: {}, envelope: { comp_unanswered: true } });
  await expect(page.locator(".sidePane").getByText("Compensation does not answer", { exact: true })).toBeVisible();
  await off.click();
  await page.getByRole("dialog").getByRole("button", { name: "Disable", exact: true }).click();
  await expect.poll(sent).toEqual([{ cmd: "set_compensation", enable: false, req_id: expect.anything() }]);
  await ctl({ op: "status_delta", data: {}, envelope: { comp_unanswered: false } });
  await expect(off).toHaveCount(0);
});

test("no complete map: the switch stays closed, and points of another file say why", async ({ page }) => {
  await open(page, { eoffset_enabled: false, comp_method: 1 });
  const toggle = turn(page, "On");
  await setMap(MAP);
  await expect(toggle).toBeEnabled();
  const why = page.locator(".sidePane").getByText("No complete map — scan first", { exact: true });
  // points without a map: a file no complete scan made (the panel's own read)
  const reads = async () => (((await ctl({ op: "lastCmds" })).cmds ?? []) as { cmd: string; req_id?: string }[]).filter(c => c.cmd === "get_probe_results");
  await openMore(page);
  await page.locator(".sidePane").getByRole("button", { name: "Reload Data" }).click();
  await expect.poll(async () => (await reads()).length).toBeGreaterThan(0);
  await expect.poll(async () => {
    await ctl({ op: "raw", frame: { type: "reply", cmd: "get_probe_results", req_id: (await reads()).at(-1)!.req_id, ok: true,
                                    points: [[0, 0, 0], [10, 0, 0.1], [0, 10, 0.2]] } });
    await setMap(null);
    return why.count();
  }).toBe(1);
  await setMap(MAP);
  await expect(why).toHaveCount(0);
  await setMap(null);
  await expect(toggle).toBeDisabled();
  await expect(why).toBeVisible();
  // on is on: OFF never waits for a map
  await ctl({ op: "status_delta", data: { eoffset_enabled: true } });
  await expect(turn(page, "Off")).toBeEnabled();
});

test("the switch-on dialog: nothing to say after a fresh scan; a moved zero, another fixture, an old map each get their line", async ({ page }) => {
  await open(page, { eoffset_enabled: false, comp_method: 1, ...zero(1, -30) });
  await setMap(MAP);
  await turn(page, "On").click();
  const dialog = page.getByRole("dialog", { name: "Enable surface compensation?" });
  const notes = dialog.locator(".statusNote");
  await expect(dialog).toBeVisible();
  await expect(notes).toHaveCount(0);
  await ctl({ op: "status_delta", data: zero(1, -30.2) });
  await expect(notes).toHaveText(["Z zero moved −0.200 mm since the scan — the height follows it."]);
  await ctl({ op: "status_delta", data: zero(2, -50) });
  await expect(notes).toHaveText(["Scanned in G54 — the height follows G55's Z zero."]);
  await setMap({ ...MAP, earlier: true });
  await expect(notes).toHaveText([
    "Map from 25.12. 17:05, before the last homing or restart — is the part still in place?",
    "Scanned in G54 — the height follows G55's Z zero."]);
  expect(await sent()).toEqual([]);
  await dialog.getByRole("button", { name: "Enable", exact: true }).click();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_compensation", enable: true, map: 77, earlier: true })]);
});

test("a map scanned while the dialog is open: the dialog keeps speaking of its own map, and its ON names that one", async ({ page }) => {
  await open(page, { eoffset_enabled: false, comp_method: 1, ...zero(1, -30) });
  await setMap({ ...MAP, earlier: true });
  await turn(page, "On").click();
  const dialog = page.getByRole("dialog", { name: "Enable surface compensation?" });
  const notes = dialog.locator(".statusNote");
  await expect(notes).toHaveCount(1);
  await setMap({ ...MAP, id: 78 });
  // the zero moves after it: seen in the dialog, so the new map was there too
  await ctl({ op: "status_delta", data: zero(1, -30.2) });
  await expect(notes).toHaveCount(2);
  await expect(notes.first()).toContainText("before the last homing or restart");
  await dialog.getByRole("button", { name: "Enable", exact: true }).click();
  await expect.poll(sent).toEqual([expect.objectContaining({ cmd: "set_compensation", enable: true, map: 77, earlier: true })]);
});

// Surface map stage 2: a tool is never measured with the compensation in Z.
// The measuring routine stops and asks before the change and after the
// measurement; the end of a program asks once. The gateway switches, sees it
// on the machine and goes on — the page only answers.
const ask = (comp_ask: unknown, more: Record<string, unknown> = {}) =>
  ctl({ op: "status_delta", data: { permissions: { ...PERMS_ALL, compAnswer: comp_ask !== null } }, envelope: { comp_ask }, ...more });
const answers = async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd: string; [k: string]: unknown }[]).filter(c => c.cmd === "comp_answer");

const hold = async (page: Page, b: Locator) => { await b.hover(); await page.mouse.down(); await page.waitForTimeout(HOLD_MS); await page.mouse.up(); };

test("a tool to measure: the question names the tool and Z's way, one press answers once", async ({ page }) => {
  await open(page, { eoffset_enabled: true, comp_method: 1, eoffset_z: -0.412 });
  await ask({ id: 7, kind: "measure", tool: 5 });
  const d = page.getByRole("dialog", { name: "Compensation off to measure T5?", exact: true });
  await expect(d.locator("[data-move]")).toHaveText(/Off: Z\s*0\.412 mm/);
  await expect(d.locator("[data-move]").getByRole("img", { name: "up", exact: true })).toBeVisible();
  await ctl({ op: "status_delta", data: { eoffset_z: null } });
  await expect(d.locator("[data-move]")).toHaveText(/Off: Z\s*moves by an unknown amount/);
  await ctl({ op: "replyFor", cmd: "comp_answer", reply: "silent" });
  const go = d.getByRole("button", { name: "Off and continue", exact: true });
  await go.click();       // what sends the program on is a hold, like Resume
  await page.waitForTimeout(300);
  expect(await answers()).toEqual([]);
  await hold(page, go);
  await expect(d.getByRole("button", { name: "Switching off…", exact: true })).toBeDisabled();
  await expect.poll(answers).toEqual([expect.objectContaining({ cmd: "comp_answer", ask: 7, choice: "off" })]);
  // Abort stays open while the switch is awaited
  await expect(d.getByRole("button", { name: "Abort", exact: true })).toBeEnabled();
  await ask(null);
  await expect(d).toHaveCount(0);
});

test("measured: on again or go on without; a refusal stands in the window", async ({ page }) => {
  await open(page, { eoffset_enabled: false, comp_method: 1, eoffset_z: 0 });
  await ask({ id: 8, kind: "again", tool: 5 });
  const d = page.getByRole("dialog", { name: "Compensation on again?", exact: true });
  await expect(d).toContainText("T5 is measured. Z moves onto the map.");
  await ctl({ op: "replyFor", cmd: "comp_answer", reply: { ok: false, error: "Compensation did not switch on — try again" } });
  await hold(page, d.getByRole("button", { name: "On and continue", exact: true }));
  await expect(d.getByRole("alert")).toHaveText("Compensation did not switch on — try again");
  await hold(page, d.getByRole("button", { name: "Continue without", exact: true }));
  await expect.poll(async () => (await answers()).map(a => [a.ask, a.choice])).toEqual([[8, "on"], [8, "without"]]);
  // the next question starts clean
  await ask({ id: 9, kind: "again", tool: 6 });
  await expect(d).toContainText("T6 is measured.");
  await expect(d.getByRole("alert")).toHaveCount(0);
});

test("after the program: off or keep, only where armed; the window goes with the question", async ({ page }) => {
  await open(page, { eoffset_enabled: true, comp_method: 1, eoffset_z: 0.2 });
  await ask({ id: 10, kind: "end", tool: null });
  const d = page.getByRole("dialog", { name: "Keep the compensation on?", exact: true });
  await expect(d.locator("[data-move]").getByRole("img", { name: "down", exact: true })).toBeVisible();
  await expect(d.getByRole("button", { name: "Abort", exact: true })).toHaveCount(0);
  await d.getByRole("button", { name: "Keep on", exact: true }).click();
  await expect.poll(async () => (await answers()).map(a => [a.ask, a.choice])).toEqual([[10, "keep"]]);
  await ctl({ op: "status_delta", armed: false, data: {} });
  await expect(d, "an observer is not asked").toHaveCount(0);
  await ctl({ op: "status_delta", armed: true, data: {} });
  await expect(d).toBeVisible();
  await ask(null);
  await expect(d).toHaveCount(0);
});

test("stopped during a measurement: on again or left off, by a tap", async ({ page }) => {
  await open(page, { eoffset_enabled: false, comp_method: 1, eoffset_z: 0 });
  await ask({ id: 11, kind: "back", tool: 5 });
  const d = page.getByRole("dialog", { name: "Compensation on again?", exact: true });
  await expect(d).toContainText("Off since measuring T5. On: Z moves onto the map.");
  await expect(d.getByRole("button", { name: "Abort", exact: true })).toHaveCount(0);
  await d.getByRole("button", { name: "Switch on", exact: true }).click();
  await expect.poll(async () => (await answers()).map(a => [a.ask, a.choice])).toEqual([[11, "on"]]);
  await d.getByRole("button", { name: "Leave off", exact: true }).click();
  await expect.poll(async () => (await answers()).map(a => [a.ask, a.choice])).toEqual([[11, "on"], [11, "without"]]);
});

test("where the tool can tilt no ON is offered: measured, or stopped in between, there is only the way without", async ({ page }) => {
  await open(page, { eoffset_enabled: false, comp_method: 1, eoffset_z: 0 });
  await ctl({ op: "status_delta", data: { can_tilt: true } });      // (such a machine has no Cut step to open)
  const d = page.getByRole("dialog", { name: "Compensation stays off", exact: true });
  await ask({ id: 21, kind: "again", tool: 5 });
  await expect(d).toContainText("T5 is measured.");
  await expect(d).not.toContainText("map");
  await expect(d.getByRole("button", { name: /^(On|Switch on)/ })).toHaveCount(0);
  await hold(page, d.getByRole("button", { name: "Continue without", exact: true }));
  await ask({ id: 22, kind: "back", tool: 5 });
  await expect(d).toContainText("Off since measuring T5.");
  await expect(d).not.toContainText("map");
  await expect(d.getByRole("button", { name: /^(On|Switch on)/ })).toHaveCount(0);
  await d.getByRole("button", { name: "Leave off", exact: true }).click();
  await expect.poll(async () => (await answers()).map(a => [a.ask, a.choice])).toEqual([[21, "without"], [22, "without"]]);
});
