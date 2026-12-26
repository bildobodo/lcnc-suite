// Settings › Devices (settings split, operator 2026-11-07, plan Codex
// R335–R337; M8 device list, operator 2026-12-06, plan Codex R622–R626): ONE
// list like the tool table, THIS device always its first row in one of three
// states — saved, unsaved (no profile: the defaults act, "Save device" makes
// it), unbound (why); this device's simulation and name need no arm; another
// device's change does — a connected one's too —, its delete is never offered
// while it is connected; every device setting is greyed with its reason until
// the device is saved (Settings, Show Surface, the macro bar's cells); the
// save binds every tab of the browser, moves nothing (navigation, camera
// card); the bootstrap migrates no device section without a profile and
// adopts only what the server took.
import { test, expect, type Page } from "./test";
import { ctl, loaded, MOCK } from "./ctl";
import { Folder, serve } from "./macroFolder";

const OTHER_ONLINE = { id: "dev-panel", name: "Panel", created: null, last_seen: "2026-11-07T20:00:00",
  last_address: "10.0.0.5", simulation: false, simulation_rev: 2, online: true, tabs: 1, this: false };
const OTHER_OFFLINE = { id: "dev-laptop", name: "", created: null, last_seen: "2026-11-01T08:30:00",
  last_address: "10.0.0.9", simulation: true, simulation_rev: 4, online: false, tabs: 0, this: false };
const SAVE_REASON = "Save this device to adjust it";
/** A connected tab the gateway bound to no device (defaults.ts DEVICE_NOT_BOUND_REASON). */
const NOT_BOUND_REASON = "Device not bound — reload the page";

async function ready(page: Page, settings?: Record<string, unknown>, device?: { id: string | null; name: string },
                     opts: { unsaved?: boolean } = {}) {
  await ctl({ op: "reset" });
  await ctl({ op: "devices", devices: [OTHER_ONLINE, OTHER_OFFLINE] });
  if (opts.unsaved) await ctl({ op: "deviceMode", mode: "unsaved" });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await loaded(page, () => page.goto(MOCK));     // the bootstrap cases reload it
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  if (settings || device) await ctl({ op: "raw", frame: { type: "settings_init", settings: settings ?? {}, ...(device ? { device } : {}) } });
  await ctl({ op: "clearCmds" });
}

async function disarm() {
  await ctl({ op: "status_delta", armed: false, data: {} });
}

function settingsDialog(page: Page) {
  return page.getByRole("dialog", { name: "Settings", exact: true });
}

async function openSettings(page: Page, tab: string) {
  if (!(await settingsDialog(page).isVisible())) await page.getByTitle("Settings", { exact: true }).click();
  const settings = settingsDialog(page);
  await expect(settings).toBeVisible();
  await settings.getByRole("tab", { name: tab, exact: true }).click();
  return settings;
}
const openDevices = (page: Page) => openSettings(page, "Devices");
const own = (root: ReturnType<Page["locator"]>) => root.locator('[data-device-row="this"]');

async function sent(): Promise<Record<string, any>[]> {
  const r = await ctl({ op: "lastCmds" }) as { cmds?: Record<string, any>[] };
  return r.cmds ?? [];
}

/** Save this unsaved device under `name` from the open Devices tab. */
async function saveDevice(settings: ReturnType<Page["locator"]>, name: string) {
  const row = own(settings);
  await row.getByRole("textbox", { name: "Name of this device" }).fill(name);
  await row.getByRole("button", { name: "Save device", exact: true }).click();
  await expect(row).toHaveAttribute("data-device-state", "saved");
}

test.afterEach(async () => { await ctl({ op: "reset" }); });

test("this device switches its own simulation without arm; it acts once the gateway holds it", async ({ page }) => {
  await ready(page, { simulation: { enabled: false } });
  await disarm();
  const settings = await openDevices(page);
  const sim = own(settings).getByRole("checkbox");
  await expect(sim).not.toBeChecked();
  await expect(sim).toBeEnabled();
  await sim.check({ force: true });
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "save_settings"))
    .toEqual([expect.objectContaining({ section: "simulation", data: { enabled: true }, base_rev: 0 })]);
  await expect(sim).toBeChecked();   // the mock echoes: the gateway holds it
});

// P2b-F1-4 (Codex R449, point 4): the switch's bar follows the SERVER in the
// dialog left open — never reopened: it ends when the gateway holds the switch
// (the switch itself unchanged), stays while the save goes unanswered, and a
// refused save is never shown as held. Before package 5c a note said it.
const ownBar = (settings: ReturnType<Page["locator"]>) => own(settings).locator(".toggleRow");
test("the switch's bar follows the gateway in the open dialog: changed, then held without reopening", async ({ page }) => {
  await ready(page, { simulation: { enabled: false } });
  await disarm();
  await ctl({ op: "settingsEcho", on: false });
  const settings = await openDevices(page);
  const sim = own(settings).getByRole("checkbox");
  await sim.check({ force: true });
  await expect(ownBar(settings)).toHaveClass(/fs-draft/);
  await expect(sim).toHaveAccessibleDescription(/Not saved yet/);
  // the same component instance throughout — never a re-mount that would read anew
  await settings.locator("[data-devices=list]").evaluate(el => { (el as HTMLElement).dataset.p2bf = "same"; });
  // the gateway holds it: its full blob reaches every client (the save's own reply aside)
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { simulation: { enabled: true } } } });
  await expect(ownBar(settings), "held: the bar ends in the open dialog").not.toHaveClass(/fs-/);
  await expect(settings.locator("[data-devices=list][data-p2bf=same]"), "not re-mounted").toHaveCount(1);
  await expect(sim).toBeChecked();
});

test("an unanswered save keeps the bar; a refused save is never shown as held", async ({ page }) => {
  await ready(page, { simulation: { enabled: false } });
  await disarm();
  await ctl({ op: "replies", replies: { save_settings: "silent" } });
  const settings = await openDevices(page);
  const sim = own(settings).getByRole("checkbox");
  await sim.check({ force: true });
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "save_settings").length).toBe(1);
  // an unrelated server change: the switch is still not held
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { simulation: { enabled: false } } } });
  await expect(ownBar(settings), "not held: the bar stays").toHaveClass(/fs-draft/);
  // refused as stale, carrying the server's state: OFF — the form shows it, nothing claims a hold
  const save = (await sent()).find(c => c.cmd === "save_settings") as { req_id?: string };
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id: save.req_id, ok: false, stale: true,
    error: "simulation changed elsewhere — reloaded", section: "simulation", data: { enabled: false }, rev: 9 } });
  await expect(sim).not.toBeChecked();
  await expect(ownBar(settings)).not.toHaveClass(/fs-/);
});

// Package 5c (Codex R792–R794): what became of a change to ANOTHER device is
// said once per device under the list, and outlives the dialog.
test("two other devices: each change its own line; Settings closed while one is on its way keeps its row closed", async ({ page }) => {
  await ready(page);
  await ctl({ op: "replies", replies: { save_settings: "silent" } });
  let settings = await openDevices(page);
  const box = (id: string) => settings.locator(`[data-device-row="${id}"]`).getByRole("checkbox");
  const line = (id: string) => settings.locator(`[data-device-msg="${id}"]`);
  await ctl({ op: "clearCmds" });
  await box("dev-panel").click({ force: true });
  await expect(box("dev-panel")).toBeDisabled();
  await expect(box("dev-panel"), "it shows what was read").not.toBeChecked();
  await page.getByRole("button", { name: "Close settings", exact: true }).click();
  await expect(settingsDialog(page)).toHaveCount(0);
  settings = await openDevices(page);
  await expect(box("dev-panel"), "still on its way").toBeDisabled();
  await expect(box("dev-laptop")).toBeEnabled();
  const [panel] = (await sent()).filter(c => c.cmd === "save_settings");
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id: panel!.req_id, ok: false, error: "No space left on device",
    section: "simulation", device: "dev-panel" } });
  await expect(line("dev-panel")).toHaveText("Panel: simulation on not saved — No space left on device");
  await expect(line("dev-panel")).toHaveClass(/error/);
  await expect(box("dev-panel")).toBeEnabled();
  await expect(box("dev-panel")).toHaveAccessibleDescription(/not saved/);
  // the other one's refusal for the arm is no red line, and leaves the first alone
  await ctl({ op: "replies", replies: { save_settings: { ok: false, error: "Not armed — press Arm", section: "simulation", device: "dev-laptop" } } });
  await box("dev-laptop").click({ force: true });
  await expect(line("dev-laptop")).toHaveText(/^\(no name\): simulation off not saved — Not armed/);
  await expect(line("dev-laptop")).toHaveClass(/warn/);
  await expect(line("dev-panel")).toHaveText(/No space left/);
  // its next change takes the old line away
  await ctl({ op: "replies", replies: {} });
  await ctl({ op: "devices", devices: [{ ...OTHER_ONLINE, simulation: true, simulation_rev: 3 }, OTHER_OFFLINE] });
  await box("dev-panel").click({ force: true });
  await expect(box("dev-panel")).toBeChecked();
  await expect(line("dev-panel")).toHaveCount(0);
  await expect(line("dev-laptop")).toHaveCount(1);
});

// MT622-03: a CONNECTED foreign device is only not deletable — its rename,
// reset and simulation keep their admission (armed).
test("another device: its simulation, rename and reset need arm — a connected one's too; a connected one is never deleted", async ({ page }) => {
  await ready(page);
  await disarm();
  const settings = await openDevices(page);
  const online = settings.locator('[data-device-row="dev-panel"]');
  const offline = settings.locator('[data-device-row="dev-laptop"]');
  await expect(online).toContainText("Online · 1 tab");
  await expect(offline).toContainText("2026-11-01 08:30");
  await expect(offline).toContainText("(no name)");
  await expect(settings).not.toContainText("never changed");
  // disarmed: another device's switch and actions are closed, the online one's too
  for (const row of [online, offline]) {
    await expect(row.getByRole("checkbox")).toBeDisabled();
    await expect(row.getByRole("button", { name: /^Rename / })).toBeDisabled();
    await expect(row.getByRole("button", { name: /^Reset / })).toBeDisabled();
  }
  // armed: rename, reset and the simulation of the CONNECTED device are reachable; its delete is not
  await ctl({ op: "status_delta", armed: true, data: {} });
  await expect(online.getByRole("checkbox")).toBeEnabled();
  await expect(online.getByRole("button", { name: "Rename Panel" })).toBeEnabled();
  await expect(online.getByRole("button", { name: "Reset Panel" })).toBeEnabled();
  await expect(online.getByRole("button", { name: "Delete Panel" })).toBeDisabled();
  await online.getByRole("button", { name: "Reset Panel" }).click();
  const resetAsk = page.getByRole("dialog", { name: "Reset Panel?" });
  await resetAsk.getByRole("button", { name: "Reset", exact: true }).click();
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "device_reset"))
    .toEqual([expect.objectContaining({ device: "dev-panel" })]);
  await expect(resetAsk, "the ask closes with the answer").toBeHidden();
  // the switch goes into THAT device's profile on the revision the list showed
  await expect(offline.getByRole("checkbox")).toBeEnabled();
  // a controlled switch: it shows what the list holds until the list is read again
  await offline.getByRole("checkbox").click({ force: true });
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "save_settings"))
    .toEqual([expect.objectContaining({ section: "simulation", data: { enabled: false }, base_rev: 4, device: "dev-laptop" })]);
  // the offline one: the ask, then the command naming it
  await offline.getByRole("button", { name: /^Delete / }).click();
  const ask = page.getByRole("dialog", { name: /^Delete / });
  await ask.getByRole("button", { name: "Delete", exact: true }).click();
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "device_delete"))
    .toEqual([expect.objectContaining({ device: "dev-laptop" })]);
});

test("this device is always the first row, in each of its three states", async ({ page }) => {
  // saved: its name, its address and tabs, rename and reset — no delete
  await ready(page);
  let settings = await openDevices(page);
  const rows = (root: ReturnType<Page["locator"]>) => root.locator("[data-devices=list] tbody tr");
  const first = rows(settings).first();
  await expect(first).toHaveAttribute("data-device-row", "this");
  await expect(first).toHaveAttribute("data-device-state", "saved");
  await expect(first.locator(".statusDot.ok")).toHaveCount(1);
  await expect(first).toContainText("This device");
  await expect(first).toContainText("(no name)");
  await expect(first).toContainText("127.0.0.1");
  await expect(first).toContainText("Online · 1 tab");
  await expect(first.getByRole("button", { name: "Rename this device" })).toBeEnabled();
  await expect(first.getByRole("button", { name: "Reset this device" })).toBeEnabled();
  await expect(first.getByRole("button", { name: /^Delete / })).toHaveCount(0);
  await expect(settings.locator('[data-device-row="dev-mock"]'), "never also among the others").toHaveCount(0);

  // unsaved: the name field, Save device, the hello's address, "Not saved"
  await ready(page, undefined, undefined, { unsaved: true });
  settings = await openDevices(page);
  const row = own(settings);
  await expect(rows(settings).first()).toHaveAttribute("data-device-row", "this");
  await expect(row).toHaveAttribute("data-device-state", "unsaved");
  await expect(row.getByRole("textbox", { name: "Name of this device" })).toBeEnabled();
  await expect(row.getByRole("button", { name: "Save device", exact: true })).toBeDisabled();   // no name yet
  await expect(row).toContainText("127.0.0.1");
  await expect(row).toContainText("Not saved");
  await expect(row.getByRole("checkbox")).toBeDisabled();
  await expect(row.getByRole("button", { name: /^(Rename|Reset) this device$/ })).toHaveCount(0);

  // unbound (no token the gateway could bind): the reason, no field, no button
  await ready(page, {}, { id: null, name: "" });
  settings = await openDevices(page);
  await expect(own(settings)).toHaveAttribute("data-device-state", "unbound");
  await expect(rows(settings).first()).toHaveAttribute("data-device-row", "this");
  await expect(own(settings).locator("[data-device-unbound]")).toHaveText(NOT_BOUND_REASON);
  await expect(own(settings).getByRole("textbox")).toHaveCount(0);
  await expect(own(settings).getByRole("button")).toHaveCount(0);
  await expect(settings, "never Save device where saving is impossible").not.toContainText(SAVE_REASON);
});

// This device's green dot stands in the middle of its mark column (.rowMark,
// operator 2026-12-13), touch too: the touch cells' 8 px padding left it 2 px
// right of centre (Codex R669 MT-I129).
test.describe("this device's dot in the middle of its mark column", () => {
  test.use({ hasTouch: true });
  for (const touch of [false, true]) test(touch ? "touch" : "desktop", async ({ page }) => {
    await ready(page);
    if (touch) {
      await page.touchscreen.tap(5, 400);
      await expect(page.locator("html")).toHaveClass(/touch-device/);
    }
    const settings = await openDevices(page);
    await expect(own(settings).locator("td.rowMark .statusDot.ok")).toBeVisible();
    const across = await own(settings).evaluate(tr => {
      const d = tr.querySelector("td.rowMark .statusDot")!.getBoundingClientRect(), c = tr.querySelector("td.rowMark")!.getBoundingClientRect();
      return (d.left + d.right) / 2 - (c.left + c.right) / 2;
    });
    expect(Math.abs(across), "the dot's centre − its column's").toBeLessThanOrEqual(0.5);
  });
});

test("an unbound tab saves no device setting and says why at the control", async ({ page }) => {
  await ready(page, {}, { id: null, name: "" });
  const settings = await openSettings(page, "Display");
  const dark = settings.getByRole("radio", { name: "Dark", exact: true });
  await expect(dark).toBeDisabled();
  const reset = settings.locator(".btnTip").filter({ hasText: "Reset Display" });
  await reset.click();
  await expect(page.locator("[data-btn-hint]")).toHaveText(NOT_BOUND_REASON);
  expect((await sent()).filter(c => c.cmd === "save_settings")).toEqual([]);
});

test("unsaved: every device setting is greyed with its reason; Save device opens them", async ({ page }) => {
  await ready(page, undefined, undefined, { unsaved: true });
  let settings = await openSettings(page, "Display");
  await expect(settings.getByRole("radio", { name: "Dark", exact: true })).toBeDisabled();
  const reset = settings.locator(".btnTip").filter({ hasText: "Reset Display" });
  await reset.click();
  await expect(page.locator("[data-btn-hint]")).toHaveText(SAVE_REASON);
  settings = await openSettings(page, "3D Viewer");
  await expect(settings.locator('[data-viewer-section="layers"]').getByRole("checkbox").first()).toBeDisabled();
  await expect(settings.locator('[data-viewer-section="view"]').getByRole("radio").first()).toBeDisabled();
  // the machine's sections are not the device's: not greyed by it
  settings = await openSettings(page, "Machine");
  await expect(settings.getByRole("radio").first()).toBeEnabled();
  expect((await sent()).filter(c => c.cmd === "save_settings"), "nothing saved").toEqual([]);

  settings = await openDevices(page);
  await saveDevice(settings, "  Bench  ");
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "device_save"))
    .toEqual([{ cmd: "device_save", name: "  Bench  ", req_id: expect.any(String) }]);
  await expect(own(settings)).toContainText("Bench");
  await expect(settings.locator("[data-devices=list] .statusNote.ok")).toHaveText("Device saved");
  settings = await openSettings(page, "Display");
  await expect(settings.getByRole("radio", { name: "Dark", exact: true })).toBeEnabled();
  await settings.getByText("Dark", { exact: true }).click();
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "save_settings").map(c => c.section)).toEqual(["display"]);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("Save device moves nothing: the side pane's tab stays where the operator put it", async ({ page }) => {
  await ready(page, undefined, undefined, { unsaved: true });
  const side = page.locator(".sidePane");
  await side.getByRole("tab", { name: "Offsets", exact: true }).click();   // the real navigation (requestTab)
  await expect(side.getByRole("tab", { name: "Offsets", exact: true })).toHaveAttribute("aria-selected", "true");
  const settings = await openDevices(page);
  await saveDevice(settings, "Bench");
  await settings.getByRole("button", { name: "Close settings", exact: true }).click();
  await expect(settingsDialog(page)).toBeHidden();
  await expect(side.getByRole("tab", { name: "Offsets", exact: true })).toHaveAttribute("aria-selected", "true");
});

test("a second tab of the browser is bound by the save — without a reload", async ({ page }) => {
  await ready(page, undefined, undefined, { unsaved: true });
  const second = await page.context().newPage();
  await second.setViewportSize({ width: 1600, height: 1000 });
  await second.goto(MOCK);
  await expect(second.locator("input.setupInput").first()).toBeVisible();
  const settings2 = await openDevices(second);
  await expect(own(settings2)).toHaveAttribute("data-device-state", "unsaved");
  const settings = await openDevices(page);
  await saveDevice(settings, "Bench");
  await expect(own(settings2), "the sibling tab is saved too").toHaveAttribute("data-device-state", "saved");
  await expect(own(settings2)).toContainText("Bench");
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "device_save").length, { message: "ONE save" }).toBe(1);
  // the second page goes with its context: closed on its own it sends its
  // page-hide telemetry without the HTTP record's id (browser-replay)
});

// Codex R628 MT-I103: the state stays `unbound` across the connection's end
// — a control kept MOUNTED across it explains with the reason of now, not
// the one it first read. The Macros tab's cells read the reason through a
// COMPUTED (MacrosPanel `deviceBlock`): the reader a non-reactive flag left
// stale (a template expression re-renders on the drop anyway).
test("a control kept across the connection's end: Device not bound, then Not connected yet", async ({ page }) => {
  const folder = new Folder();
  await serve(page, folder);
  await ready(page, { macroBar: { bar: ["park"] } }, { id: null, name: "" });   // connected, its own view names no profile
  await page.locator(".sidePane").getByRole("tab", { name: "Macros", exact: true }).click();
  const park = page.locator('[data-macro-row="park"]');
  await expect(park.getByRole("checkbox")).toBeDisabled();
  // the control's explanation: its accessible name and the hint a press shows
  const why = park.getByRole("button").filter({ has: page.getByRole("checkbox") });
  await expect(why).toHaveAttribute("aria-label", `Why is this unavailable? ${NOT_BOUND_REASON}`);
  await why.click();                                             // a press ON the switch (no label beside it)
  await expect(page.locator("[data-btn-hint]")).toHaveText(NOT_BOUND_REASON);
  // the connection ends and stays down: the same control, the reason of now
  await ctl({ op: "refuseWs", on: true });
  await ctl({ op: "shutdownClose" });
  await expect(why).toHaveAttribute("aria-label", "Why is this unavailable? Not connected yet");
  await why.click();
  await expect(page.locator("[data-btn-hint]")).toHaveText("Not connected yet");
  await ctl({ op: "refuseWs", on: false });
});

// Fable after R628: a press ON a greyed switch with no label beside it — the
// macro cell's On bar, this device's own simulation switch — explains it, by
// mouse and by touch. The press lands on the disabled input itself, which
// takes no click; the row around it carries the explanation.
test.describe("a press on a greyed switch without a label explains it", () => {
  test.use({ hasTouch: true });
  for (const how of ["mouse", "touch"] as const) {
    test(`${how}: the macro cell and this device's own switch`, async ({ page }) => {
      const folder = new Folder();
      await serve(page, folder);
      await ready(page, { macroBar: { bar: ["park"] } }, undefined, { unsaved: true });
      const press = async (target: ReturnType<Page["locator"]>) => {
        const b = (await target.boundingBox())!;
        const p = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
        if (how === "mouse") { await page.mouse.click(p.x, p.y); return; }
        const cdp = await page.context().newCDPSession(page);
        await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ ...p, id: 1 }] });
        await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
      };
      await page.locator(".sidePane").getByRole("tab", { name: "Macros", exact: true }).click();
      const cell = page.locator('[data-macro-row="park"]').getByRole("checkbox");
      await expect(cell).toBeDisabled();
      await press(cell);
      await expect(page.locator("[data-btn-hint]"), "the macro cell").toHaveText(SAVE_REASON);
      const settings = await openDevices(page);
      const sim = own(settings).getByRole("checkbox");
      await expect(sim).toBeDisabled();
      await press(sim);
      await expect(page.locator("[data-btn-hint]"), "this device's own switch").toHaveText(SAVE_REASON);
    });
  }
});

// Fable after Codex R629: EVERY control M8 greys explains a mouse press at its
// centre — the sweep found two silent kinds: a toggle's switch (a disabled
// input takes no click: style.css passes it to the label) and a colour field
// (MachineColor had no explanation: pointerdown, like MachineRadio). Display
// and 3D Viewer, every visible disabled control inside a local Gate.
test("unsaved: a mouse press on every greyed control in Display and 3D Viewer shows its reason", async ({ page }) => {
  test.setTimeout(120_000);
  await ready(page, undefined, undefined, { unsaved: true });
  const rows: { tab: string; what: string; hint: string | null }[] = [];
  for (const tab of ["Display", "3D Viewer"]) {
    const settings = await openSettings(page, tab);
    const els = settings.locator("fieldset[data-gate-local] :disabled:not(fieldset)");
    const n = await els.count();
    for (let i = 0; i < n; i++) {
      const el = els.nth(i);
      if (!(await el.isVisible())) continue;
      await el.scrollIntoViewIfNeeded();
      const b = (await el.boundingBox())!;
      const what = await el.evaluate(e => `${e.tagName.toLowerCase()}:${(e as HTMLInputElement).type ?? ""} ${(e.getAttribute("aria-label") ?? e.closest("label")?.textContent ?? e.textContent ?? "").trim().slice(0, 40)}`);
      await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
      const hint = page.locator("[data-btn-hint]");
      const shown = await hint.waitFor({ state: "visible", timeout: 1500 }).then(() => true, () => false);
      rows.push({ tab, what, hint: shown ? ((await hint.textContent()) ?? "").trim() : null });
    }
  }
  expect(rows.length, "the sweep pressed the greyed controls").toBeGreaterThan(40);
  expect(rows.filter(r => r.hint !== SAVE_REASON), "every greyed control explains a press").toEqual([]);
});

test("unsaved: Show Surface and the macro bar's cells are greyed — Run and Edit stay", async ({ page }) => {
  const folder = new Folder();
  await serve(page, folder);
  await ready(page, { macroBar: { bar: ["park", "gone"] } }, undefined, { unsaved: true });
  // Probing › Surface: the layer is this device's viewer setting
  const side = page.locator(".sidePane");
  await side.getByRole("tab", { name: "Probing", exact: true }).click();
  await side.getByRole("tab", { name: "Surface", exact: true }).click();
  await side.getByRole("button", { name: "More surface map settings" }).click();
  await expect(side.getByRole("checkbox", { name: "Show Surface" })).toBeDisabled();
  await expect(side.getByRole("radio", { name: "Linear", exact: true }), "the machine's choice is not the device's").toHaveCount(1);
  // Macros: On bar and the order closed; the row's Edit open; Remove from bar closed
  await side.getByRole("tab", { name: "Macros", exact: true }).click();
  const park = page.locator('[data-macro-row="park"]');
  await expect(park.getByRole("checkbox")).toBeDisabled();
  await expect(park.getByRole("button", { name: "Edit park" })).toBeEnabled();
  await expect(park.getByRole("button", { name: "Move park down in the bar order" })).toBeDisabled();   // enabled once saved
  const removeNote = page.locator(".statusNote", { hasText: "gone.ngc is on the bar" });
  await expect(removeNote.getByRole("button", { name: "Remove from bar" })).toBeDisabled();
  // the row still selects for Run
  await park.click();
  await expect(park).toHaveClass(/selectedRow/);
  // saved: the cells open
  const settings = await openDevices(page);
  await saveDevice(settings, "Bench");
  await settings.getByRole("button", { name: "Close settings", exact: true }).click();
  await expect(park.getByRole("checkbox")).toBeEnabled();
  await expect(park.getByRole("button", { name: "Move park down in the bar order" })).toBeEnabled();
});

// Package 5b (operator 2026-12-20): the viewer's gear is gone — Settings opens
// by the top button alone — and its place holds what the camera follows.
test("the camera's follow button: one press per mode, the device's own setting, closed until the device is saved", async ({ page }) => {
  await ready(page, { viewer: { trackingMode: "none" } });
  const button = page.locator('[data-control="viewerTrackMode"]');
  await expect(button).toHaveAccessibleName("Camera follows: None");
  await expect(page.getByTitle("Settings", { exact: true }), "one way into Settings").toHaveCount(1);
  for (const [name, mode] of [["Tool", "tool"], ["WCS", "wcs"], ["None", "none"], ["Tool", "tool"]] as const) {
    await button.click();
    await expect(button).toHaveAccessibleName(`Camera follows: ${name}`);
    await expect.poll(async () => (await sent()).filter(c => c.cmd === "save_settings" && c.section === "viewer").at(-1)?.data?.trackingMode).toBe(mode);
  }
  // Settings › 3D Viewer shows and writes the same setting
  const settings = await openSettings(page, "3D Viewer");
  const radio = (name: string) => settings.getByRole("radio", { name, exact: true });
  await expect(radio("Tool")).toBeChecked();
  await radio("WCS").check({ force: true });
  await settings.getByRole("button", { name: "Close settings", exact: true }).click();
  await expect(button).toHaveAccessibleName("Camera follows: WCS");
});

test("the camera's follow button on a device not saved: closed, with its reason", async ({ page }) => {
  await ready(page, { viewer: { trackingMode: "tool" } }, undefined, { unsaved: true });
  const button = page.locator('button[data-control="viewerTrackMode"]');
  await expect(button).toBeDisabled();
  await button.locator("xpath=..").click({ force: true });
  await expect(page.locator(".btnHint")).toHaveText(SAVE_REASON);
  expect((await sent()).filter(c => c.cmd === "save_settings")).toEqual([]);
});

/** The camera card's place in the viewer and its picture's size (camera.spec). */
const cardBox = (page: Page) => page.evaluate(() => {
  const card = document.querySelector(".cameraPip") as HTMLElement;
  const box = card.parentElement!.getBoundingClientRect(), r = card.getBoundingClientRect();
  const content = (card.querySelector(".pipContent") as HTMLElement).getBoundingClientRect();
  return { left: Math.round(r.left - box.left), top: Math.round(r.top - box.top), w: Math.round(r.width), h: Math.round(content.height) };
});
async function dragBy(page: Page, dx: number, dy: number) {
  const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  await page.mouse.move(h.x + 20, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(h.x + 20 + dx, h.y + h.height / 2 + dy, { steps: 8 });
  await page.mouse.up();
}
const cameraSaves = async () => (await sent()).filter(c => c.cmd === "save_settings" && c.section === "camera");

// The camera card belongs to the tab (operator 2026-12-08): unsaved, it works
// in the tab and stores nothing; Save device takes nothing from it — it stays
// as the tab has it, moved and open; the next own change stores it.
test("the camera card works unsaved, stays as the tab has it through Save device, and stores on its next change", async ({ page }) => {
  await ready(page, undefined, undefined, { unsaved: true });
  await page.getByRole("button", { name: "Show camera", exact: true }).click();
  const pip = page.locator(".cameraPip");
  await expect(pip).toBeVisible();
  await expect(pip).toHaveAttribute("data-settings-ready", "");
  await dragBy(page, -150, -100);
  const before = await cardBox(page);
  const settings = await openDevices(page);
  await saveDevice(settings, "Bench");
  await settings.getByRole("button", { name: "Close settings", exact: true }).click();
  await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
  await expect(pip, "the card stays open").toBeVisible();
  expect(await cardBox(page), "the card stays where the tab put it").toEqual(before);
  expect(await cameraSaves(), "nothing of the card was stored while unsaved, nor by the save").toEqual([]);
  await dragBy(page, 60, 40);
  await expect.poll(async () => (await cameraSaves()).length, { message: "the next own change stores the card" }).toBeGreaterThan(0);
});

test("this device's rename needs no arm", async ({ page }) => {
  await ready(page);
  await disarm();
  const settings = await openDevices(page);
  await own(settings).getByRole("button", { name: "Rename this device" }).click();
  const ask = page.getByRole("dialog", { name: "Rename this device?" });
  await ask.getByLabel("Name").fill("Machine panel");
  await ask.getByRole("button", { name: "Rename", exact: true }).click();
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "device_rename"))
    .toEqual([{ cmd: "device_rename", name: "Machine panel", req_id: expect.any(String) }]);
  await expect(settings.locator("[data-devices=list] .statusNote")).toHaveText("Name saved");
});

// Codex R338 SS-I01: a save into ANOTHER device's profile answers with THAT
// profile's state — ok or stale — and this device's own stays as it was.
test("switching another device's simulation leaves this one's own off — ok and stale alike", async ({ page }) => {
  await ready(page, { simulation: { enabled: false } });
  const settings = await openDevices(page);
  const offline = settings.locator('[data-device-row="dev-laptop"]');
  // stale for the other device, carrying ITS state: simulation on
  await ctl({ op: "replyFor", cmd: "save_settings",
              reply: { ok: false, stale: true, error: "simulation changed elsewhere — reloaded",
                       section: "simulation", device: "dev-laptop", data: { enabled: true }, rev: 9 } });
  await offline.getByRole("checkbox").click({ force: true });
  await expect(settings.locator("[data-devices=list] .statusNote")).toContainText("changed elsewhere");
  await ctl({ op: "replyFor", cmd: "save_settings", reply: null });
  await expect(own(settings).getByRole("checkbox"), "this device: still off").not.toBeChecked();
  await expect(page.getByRole("tab", { name: "Sim", exact: true })).toHaveCount(0);
  // and its own save still goes on its own revision
  await ctl({ op: "clearCmds" });
  await own(settings).getByRole("checkbox").check({ force: true });
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "save_settings"))
    .toEqual([expect.objectContaining({ section: "simulation", data: { enabled: true }, base_rev: 0 })]);
});

// Codex R783 MT-I266: saved, but the list read after it failed — the row
// still shows the old value and revision, so it stays closed until one is read.
test("another device's switch stays closed while the list after its save could not be read; Retry opens it on the new state", async ({ page }) => {
  await ready(page);
  const settings = await openDevices(page);
  const box = settings.locator('[data-device-row="dev-laptop"]').getByRole("checkbox");
  await page.route("**/devices*", r => r.abort("failed"));
  await ctl({ op: "clearCmds" });
  await box.click({ force: true });
  const list = settings.locator("[data-devices=list]");
  await expect(list.getByText(/Device list not read/)).toBeVisible();
  await expect(box).toBeDisabled();
  // the save's answer comes first, then the failed list — now one is there again, on what it made
  await ctl({ op: "devices", devices: [OTHER_ONLINE, { ...OTHER_OFFLINE, simulation: false, simulation_rev: 5 }] });
  await page.unroute("**/devices*");
  await list.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(box).toBeEnabled();
  await expect(box).not.toBeChecked();
  await expect(list.getByText(/Device list not read/)).toHaveCount(0);
  await box.click({ force: true });
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "save_settings").map(c => [c.data.enabled, c.base_rev]))
    .toEqual([[false, 4], [true, 5]]);
});

// SS-I02 rest: the device list takes an answer only for its LATEST read of
// the CURRENT binding — an older read landing late shows nothing.
test("a late device list from before a new binding never shows this device among the others", async ({ page }) => {
  let first = true;
  let release!: () => void, answered!: () => void;
  const held = new Promise<void>(res => { release = res; });
  const lateAnswered = new Promise<void>(res => { answered = res; });
  await page.route(/\/devices$/, async r => {
    if (first) {   // the read under the OLD binding: held, then answered with the old view
      first = false;
      await held;
      await r.fulfill({ json: { ok: true, devices: [{ ...OTHER_ONLINE, id: "dev-b", name: "Me now", this: false }] } });
      answered();
      return;
    }
    await r.fulfill({ json: { ok: true, devices: [{ ...OTHER_ONLINE, id: "dev-b", name: "Me now", this: true },
                                                 OTHER_OFFLINE] } });
  });
  await ready(page);
  const settings = await openDevices(page);
  // a new binding while the first read is out
  await ctl({ op: "raw", frame: { type: "settings_init", settings: {}, device: { id: "dev-b", name: "Me now" } } });
  await expect(settings.locator('[data-device-row="dev-laptop"]')).toBeVisible();
  release();          // now the old read answers, late
  await lateAnswered;
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  await expect(settings.locator('[data-device-row="dev-b"]'), "this device is never one of the others").toHaveCount(0);
  await expect(settings.locator('[data-device-row="dev-laptop"]')).toBeVisible();
  await expect(own(settings)).toContainText("Me now");
});

// ── The bootstrap's one-time migration (Codex R624–R626) ──────────────────
// localStorage from the time before the server held the settings:
// `lcnc-defaults` with a device section (the theme) and a protected one (the
// keyboard). The page's PUTs are recorded at the route; `settingsOnHello`
// off shows what the BOOTSTRAP adopted (no settings_init replaces it).

const LEGACY = { display: { theme: "dark" }, keyboard: { jogEnabled: true, buttonsEnabled: false, mapping: {} } };

/** Record every settings PUT; answer it `status` (200: the server took it). */
async function recordPuts(page: Page, status: (section: string) => number) {
  const puts: string[] = [];
  await page.route(/\/settings\/[^/?]+(\?.*)?$/, async r => {
    if (r.request().method() !== "PUT") return r.continue();
    const section = decodeURIComponent(new URL(r.request().url()).pathname.split("/").pop()!);
    puts.push(section);
    const s = status(section);
    await r.fulfill({ status: s, json: s === 200 ? { ok: true, rev: 1 } : { ok: false, error: "refused" } });
  });
  return puts;
}
async function seedAndReload(page: Page, legacy: Record<string, unknown>) {
  await page.evaluate(l => localStorage.setItem("lcnc-defaults", JSON.stringify(l)), legacy);
  await loaded(page, () => page.reload());
  await expect(page.locator("input.setupInput").first()).toBeVisible();
}
const stored = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("lcnc-defaults") ?? "null"));

test("bootstrap: an unsaved device uploads no device section and keeps it; after Save device and a reload nothing is uploaded", async ({ page }) => {
  await ready(page, undefined, undefined, { unsaved: true });
  const puts = await recordPuts(page, () => 403);    // no connection at the bootstrap: refused
  await ctl({ op: "settingsOnHello", on: false });
  await seedAndReload(page, LEGACY);
  await expect.poll(() => puts, { message: "the protected section is tried" }).toEqual(["keyboard"]);
  await expect(page.locator("html"), "the template acts: not the legacy theme").not.toHaveAttribute("data-theme", "dark");
  expect(await stored(page), "both values kept for later").toEqual(LEGACY);
  // the device is saved; the next load finds every device section on the server
  await ctl({ op: "settingsOnHello", on: true });
  await loaded(page, () => page.reload());
  const settings = await openDevices(page);
  await saveDevice(settings, "Bench");
  puts.length = 0;
  await page.reload();
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await expect.poll(() => puts).toEqual(["keyboard"]);
  expect(puts, "no legacy device PUT into the new profile").not.toContain("display");
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", "dark");
  expect(await stored(page), "the stale device copy dropped, the refused protected one kept")
    .toEqual({ keyboard: LEGACY.keyboard });
});

test("bootstrap: Reset This Device between the save and the reload uploads no legacy value either", async ({ page }) => {
  await ready(page, undefined, undefined, { unsaved: true });
  const puts = await recordPuts(page, () => 403);
  await seedAndReload(page, { display: LEGACY.display });
  expect(puts).toEqual([]);
  let settings = await openDevices(page);
  await saveDevice(settings, "Bench");
  await own(settings).getByRole("button", { name: "Reset this device" }).click();
  await page.getByRole("dialog", { name: "Reset this device?" }).getByRole("button", { name: "Reset", exact: true }).click();
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "device_reset").length).toBe(1);
  // what the gateway's reset holds and sends: every device section, {} where the template has none
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: {
    display: {}, viewer: {}, panels: {}, camera: {}, macroBar: {}, simulation: { enabled: false } } } });
  await page.reload();
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  settings = await openDevices(page);
  await expect(own(settings)).toHaveAttribute("data-device-state", "saved");
  expect(puts, "no legacy device PUT after the reset").toEqual([]);
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", "dark");
});

test("bootstrap: an OLD profile missing the section migrates it — adopted once the server took it", async ({ page }) => {
  await ready(page);                                  // a saved device; the mock holds no display section
  const puts = await recordPuts(page, () => 200);
  await ctl({ op: "settingsOnHello", on: false });
  await seedAndReload(page, { display: LEGACY.display });
  await expect.poll(() => puts).toEqual(["display"]);
  await expect(page.locator("html"), "taken by the server: it acts").toHaveAttribute("data-theme", "dark");
  expect(await stored(page)).toEqual({});
});

test("bootstrap: a refused PUT adopts nothing and keeps the value", async ({ page }) => {
  await ready(page);
  const puts = await recordPuts(page, () => 403);
  await ctl({ op: "settingsOnHello", on: false });
  await seedAndReload(page, { display: LEGACY.display });
  await expect.poll(() => puts).toEqual(["display"]);
  await expect(page.locator("html"), "refused: the old value never acts").not.toHaveAttribute("data-theme", "dark");
  expect(await stored(page)).toEqual({ display: LEGACY.display });
});
