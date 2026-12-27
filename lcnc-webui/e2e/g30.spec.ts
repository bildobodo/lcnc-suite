import { test, expect, type Page } from "./test";
import { ctl, MOCK } from "./ctl";
import { closeSettings, openSettings } from "./settingsDialog";

// G30's stored tool-change position (operator point P4, Codex R21–R24):
// the fields are a DRAFT; "Use Current Position" fills it and writes nothing;
// Save is ONE set_g30 on the basis the draft started from, and the section
// shows only what LinuxCNC confirmed. A missing stored value is empty, never
// 0 (GET /g30 turned a missing row into 0.0). The old "Set Current Position"
// sent G30.1 and meant to show the position — the readout stayed old.
//
// The worker's own mock (e2e/test.ts): its state is this test's alone, reset
// and checked before every test.

const PERMS_ALL = {
  idle: true, jog: true, override: true, ready: true, run: true, pause: false,
  resume: false, step: true, abort: true, spindleStop: true, probe: true, zero: true,
  machineFrame: true, probeCycle: true, toolMeasure: true, g30Capture: true, goZero: true, planeFrame: true,
  touchoff: true, touchoffRotary: true, twpCapture: true,
  surfaceComp: true, surfaceScan: true, safety: true, setup: true, sourceWrite: true, toolTableWrite: true, armed: true, always: true,
  // button gates D
  programLoad: true, modeManual: true, modeCoord: true, parameterRead: true, g30Write: true, spindleManual: true, armEnable: true, estopReset: true,
};
// The draft is per AXIS since package 5b (Codex R779–R782): an untouched axis
// follows the stored state and a save never writes it; an entry whose own
// stored value changed, or whose connection or unit did, ends — named with
// its value. Settings asks before it closes over a draft and closes over no
// save on its way.
const STORED = { X: 100, Y: 0, Z: -26.275 };
const SETTINGS = { toolsetter: { touchX: 0, touchY: 0, touchZ: -300, fastFeed: 200, slowFeed: 20, traverseFeed: 500,
  maxZTravel: 180, retractDist: 2, spindleZeroHeight: 180 } };

async function open(page: Page, g30: Record<string, number | null>, replies: Record<string, unknown> = {},
                    hold?: Promise<void>) {
  await ctl({ op: "reset" });
  await page.route("**/g30*", async r => {
    if (hold) await hold;          // a late file read (Codex R25 OP-I03)
    await r.fulfill({ contentType: "application/json",
      body: JSON.stringify({ ok: true, values: g30, mtime_ms: Date.UTC(2026, 8, 28, 12, 5), units: "mm" }) });
  });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
  await ctl({ op: "status_delta", data: { permissions: PERMS_ALL, kins_type: 0 } });
  await ctl({ op: "raw", frame: { type: "settings_init", settings: SETTINGS } });
  await ctl({ op: "replies", replies });
  await openSettings(page, "Toolsetter");
  await ctl({ op: "clearCmds" });
}
const sent = async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd: string; [k: string]: unknown }[])
  .filter(c => !["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat"].includes(c.cmd));
const field = (page: Page, l: string) => page.getByLabel(`G30 ${l}`, { exact: true });
const values = async (page: Page) => Promise.all(["X", "Y", "Z"].map(l => field(page, l).inputValue()));
const storedLine = (page: Page) => page.locator(".g30Stored");
/** What ended unsaved, with its values — a hint, no draft (package 5b). */
const ended = (page: Page) => page.locator('[data-g30="ended"]');
const settingsOf = (page: Page) => page.getByRole("dialog", { name: "Settings", exact: true });
const ask = (page: Page) => page.getByRole("dialog", { name: "Discard changes?", exact: true });
/** The G30 section's inline result — in Settings › Toolsetter, never a
 *  note of a hidden pane (the Macros tab's folder note is one). */
const note = (page: Page, kind: string) =>
  // the G30 notes — not the toolsetter's machine line (.tsMachine, P2)
  page.getByRole("tabpanel", { name: "Toolsetter", exact: true }).locator(`.statusNote.${kind}:not(.tsMachine)`);
/** Answer the request the page sent for `cmd` — a reply held back so the
 *  operator (or the status) can act while it is out. */
async function deliver(cmd: string, result: Record<string, unknown>) {
  await expect.poll(async () => (await sent()).some(c => c.cmd === cmd)).toBe(true);
  const c = (await sent()).find(x => x.cmd === cmd)!;
  await ctl({ op: "raw", frame: { type: "reply", cmd, req_id: c.req_id, ...result } });
}
/** An entry through the field's keypad, the operator's way. */
async function enter(page: Page, l: string, value: number) {
  await field(page, l).click();
  await page.keyboard.press("Control+A");
  await page.keyboard.type(String(value));
  await page.keyboard.press("Enter");
  await expect(field(page, l)).toHaveValue(String(value));
}

test("the stored G30 is a display: a missing value is empty, never 0, and Save waits for a known basis", async ({ page }) => {
  await open(page, { X: 100, Y: 0, Z: null });
  // the read lands after the tab opens (GET /g30): poll the whole row — a
  // single read raced it ("", "", "" once in a serial run, the base too)
  await expect.poll(() => values(page)).toEqual(["100", "0", ""]);
  await expect(storedLine(page)).toHaveText(/^Stored: as of LinuxCNC's last synch \(\d\d:\d\d\)$/);
  const save = page.getByRole("button", { name: "Save G30", exact: true });
  await expect(save).toBeDisabled();
  await save.locator("xpath=..").click({ force: true });
  await expect(page.locator(".btnHint")).toHaveText("Stored G30 not known — refresh first");
  expect(await sent()).toEqual([]);
});

test("Use Current Position fills the draft and writes nothing; Save is one set_g30 on its basis, shown only as confirmed", async ({ page }) => {
  await open(page, STORED, {
    capture_g30: { ok: true, confirmed: true, values: STORED, current: { X: 10, Y: 20, Z: -5 }, units: "mm" },
    set_g30: { ok: true, confirmed: true, values: { X: 10, Y: 20, Z: -5 } },
  });
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(() => values(page)).toEqual(["10", "20", "-5"]);
  await expect(storedLine(page)).toHaveText(/draft not saved$/);
  expect((await sent()).map(c => c.cmd), "a capture, no MDI, no write").toEqual(["capture_g30"]);
  await ctl({ op: "clearCmds" });
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect(note(page, "ok")).toHaveText("G30 saved — confirmed by LinuxCNC");
  const cmds = await sent();
  expect(cmds.map(c => c.cmd)).toEqual(["set_g30"]);
  expect({ values: cmds[0]!.values, based_on: cmds[0]!.based_on }).toEqual({ values: { X: 10, Y: 20, Z: -5 }, based_on: STORED });
  await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC");
});

test("a save LinuxCNC did not confirm is never 'saved'", async ({ page }) => {
  await open(page, STORED, {
    capture_g30: { ok: true, confirmed: true, values: STORED, current: { X: 10, Y: 20, Z: -5 }, units: "mm" },
    set_g30: { ok: false, confirmed: false, error: "G30 not confirmed — parameters not saved" },
  });
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(() => values(page)).toEqual(["10", "20", "-5"]);
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect(note(page, "error")).toHaveText("G30 not confirmed — parameters not saved");
  await expect(storedLine(page)).toHaveText("Stored: not confirmed — refresh · draft not saved");
});

test("machine frame only: under TCP, Use Current Position and Save are dimmed with the reason", async ({ page }) => {
  await open(page, STORED);
  await ctl({ op: "status_delta", data: { kins_type: 1, permissions: { ...PERMS_ALL, machineFrame: false, probeCycle: false, toolMeasure: false, g30Capture: false },
    permission_reasons: { machineFrame: "Machine frame only", probeCycle: "Machine frame only", toolMeasure: "Machine frame only", g30Capture: "Machine frame only" } } });
  for (const name of ["Use Current Position", "Save G30"]) {
    await expect(page.getByRole("button", { name, exact: true })).toBeDisabled();
  }
  await expect(page.getByRole("button", { name: "Refresh", exact: true })).toBeEnabled();
});

test("a captured draft ends when the kinematics mode changes, its values named; a typed one stays", async ({ page }) => {
  await open(page, STORED, { capture_g30: { ok: true, confirmed: true, values: STORED, current: { X: 10, Y: 20, Z: -5 }, units: "mm" } });
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(() => values(page)).toEqual(["10", "20", "-5"]);
  await ctl({ op: "status_delta", data: { kins_type: 1 } });
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await expect(ended(page)).toHaveText("Not saved: X 10.000, Y 20.000, Z -5.000 — capture it again");
  await expect(storedLine(page)).not.toHaveText(/draft not saved$/);
  // a machine coordinate typed in does not depend on the mode
  await enter(page, "X", 120);
  await expect(ended(page), "the hint goes with the next entry").toHaveCount(0);
  await ctl({ op: "status_delta", data: { kins_type: 0 } });
  await expect(storedLine(page)).toHaveText(/draft not saved$/);
  await page.waitForTimeout(300);
  expect(await values(page)).toEqual(["120", "0", "-26.275"]);
});

// Codex R25 OP-I03: a reply belongs to what its request was SENT under.
test("a save's confirmation never replaces an entry typed while it was out", async ({ page }) => {
  await open(page, STORED);
  await enter(page, "X", 110);
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("set_g30");
  await enter(page, "X", 120);                      // typed while the save is out
  await deliver("set_g30", { ok: true, confirmed: true, values: { ...STORED, X: 110 } });
  await expect(page.locator(".tsPanel .statusNote.warn:not(.tsMachine)")).toHaveText("G30 saved — your newer entry is still a draft");
  await expect(field(page, "X")).toHaveValue("120");
  await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC · draft not saved");
  // the next save is based on what LinuxCNC confirmed
  await ctl({ op: "clearCmds" });
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(async () => (await sent()).find(c => c.cmd === "set_g30")?.based_on, "only the draft's axis").toEqual({ X: 110 });
});

test("a capture answered after the frame changed takes nothing over", async ({ page }) => {
  await open(page, STORED);
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("capture_g30");
  await ctl({ op: "status_delta", data: { kins_type: 1 } });
  await page.waitForTimeout(300);                   // the status has landed
  await deliver("capture_g30", { ok: true, confirmed: true, values: STORED, current: { X: 10, Y: 20, Z: -5 }, units: "mm" });
  await expect(page.locator(".tsPanel .statusNote.warn:not(.tsMachine)")).toHaveText("Capture dropped — units or kinematics changed");
  expect(await values(page)).toEqual(["100", "0", "-26.275"]);
});

test("a capture answered after the draft was edited takes nothing over; a refresh keeps a newer entry", async ({ page }) => {
  await open(page, STORED);
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("capture_g30");
  await enter(page, "Y", 5);
  await deliver("capture_g30", { ok: true, confirmed: true, values: STORED, current: { X: 10, Y: 20, Z: -5 }, units: "mm" });
  await expect(page.locator(".tsPanel .statusNote.warn:not(.tsMachine)")).toHaveText("Capture dropped — the draft was edited meanwhile");
  expect(await values(page)).toEqual(["100", "5", "-26.275"]);
  await ctl({ op: "clearCmds" });
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("read_g30");
  await enter(page, "Y", 6);
  await deliver("read_g30", { ok: true, confirmed: true, values: { ...STORED, X: 105 } });
  await expect(page.locator(".tsPanel .statusNote.warn:not(.tsMachine)")).toHaveText("Stored G30 refreshed — your entry stays a draft");
  expect(await values(page), "the untouched X follows, the entry in Y stays").toEqual(["105", "6", "-26.275"]);
  await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC · draft not saved");
});

test("a late file read never overwrites a newer confirmed read", async ({ page }) => {
  let release!: () => void;
  const hold = new Promise<void>(r => { release = r; });
  await open(page, STORED, { read_g30: { ok: true, confirmed: true, values: { ...STORED, X: 105 } } }, hold);
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC");
  await expect(field(page, "X")).toHaveValue("105");
  release();                                        // the file read of X = 100 lands late
  await page.waitForTimeout(300);
  await expect(field(page, "X")).toHaveValue("105");
  await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC");
});

// Codex R25 OP-I02: Capture takes the CURRENT position — the machine must stand.
test("Use Current Position is dimmed while the machine moves, with the gateway's reason", async ({ page }) => {
  await open(page, STORED);
  await ctl({ op: "status_delta", data: { permissions: { ...PERMS_ALL, g30Capture: false },
    permission_reasons: { g30Capture: "Machine moving — capture once it stands" } } });
  const capture = page.getByRole("button", { name: "Use Current Position", exact: true });
  await expect(capture).toBeDisabled();
  await capture.locator("xpath=..").click({ force: true });
  await expect(page.locator(".btnHint")).toHaveText("Machine moving — capture once it stands");
  await expect(page.getByRole("button", { name: "Refresh", exact: true })).toBeEnabled();
  expect(await sent()).toEqual([]);
});

// Codex R26 OP-I03: the stored values and the basis a save is sent on
// belong to their connection — a reconnect may be another LinuxCNC
// instance. A reconnect reads G30 again; an answer from before it,
// delivered late, supplies neither the stored line nor the basis.
test("a file read answered after a reconnect supplies no basis; the reconnect reads G30 again", async ({ page }) => {
  let releaseOld!: () => void, releaseNew!: () => void;
  const oldRead = new Promise<void>(r => { releaseOld = r; });
  const newRead = new Promise<void>(r => { releaseNew = r; });
  try {
    await open(page, STORED, {}, oldRead);               // the first read (X = 100) stays out
    await page.route("**/g30*", async r => {             // the reconnect's read (X = 105), held too
      await newRead;
      await r.fulfill({ contentType: "application/json",
        body: JSON.stringify({ ok: true, values: { ...STORED, X: 105 }, mtime_ms: Date.UTC(2026, 8, 28, 12, 6), units: "mm" }) });
    });
    await ctl({ op: "refuseWs", on: true });
    await ctl({ op: "shutdownClose" });
    await expect(page.getByText("Server shutting down")).toBeVisible();
    await ctl({ op: "refuseWs", on: false });
    await expect(page.locator(".pill.armed")).toBeVisible({ timeout: 12_000 });
    await ctl({ op: "status_delta", data: { permissions: PERMS_ALL, kins_type: 0 } });
    await enter(page, "X", 120);
    await enter(page, "Y", 0);
    await enter(page, "Z", -30);
    // Codex R26's window: the OLD connection's answer lands first
    releaseOld();
    await page.waitForTimeout(400);
    await expect(storedLine(page), "no basis from before the reconnect").toHaveText(/^Stored: unknown — refresh/);
    await expect(page.getByRole("button", { name: "Save G30", exact: true })).toBeDisabled();
    // the reconnect's own read supplies it; the entry stays a draft
    releaseNew();
    await expect(storedLine(page)).toHaveText(/^Stored: as of LinuxCNC's last synch .* · draft not saved$/);
    expect(await values(page)).toEqual(["120", "0", "-30"]);
    await ctl({ op: "clearCmds" });
    await page.getByRole("button", { name: "Save G30", exact: true }).click();
    await expect.poll(async () => (await sent()).find(c => c.cmd === "set_g30")?.based_on,
      "the basis is the reconnect's read").toEqual({ ...STORED, X: 105 });
  } finally {
    releaseOld(); releaseNew();
    await ctl({ op: "refuseWs", on: false });
  }
});


// G30 Discard (P4-6, machine day F17, Codex MT433-03): the draft back to the
// stored values, nothing written; it waits for a SENT save (the controller's
// write is no draft — its outcome stays shown) and stays open while a
// capture is out (the capture then takes nothing over). Refresh keeps an
// entry typed BEFORE it as well as one typed during it.
const discard = (page: Page) => page.getByRole("button", { name: "Discard G30 draft", exact: true });

test("Discard puts the draft back to the stored values and writes nothing", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await expect(discard(page), "nothing to discard").toBeDisabled();
  await enter(page, "X", 120);
  await expect(storedLine(page)).toHaveText(/draft not saved$/);
  await discard(page).click();
  expect(await values(page)).toEqual(["100", "0", "-26.275"]);
  await expect(storedLine(page)).not.toHaveText(/draft not saved$/);
  expect(await sent(), "Discard writes nothing").toEqual([]);
});

test("Discard waits for a sent save; the save's outcome is shown", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("set_g30");
  await expect(discard(page), "a sent save is no draft").toBeDisabled();
  await discard(page).locator("xpath=..").click({ force: true });
  await expect(page.locator(".btnHint")).toHaveText("Saving — wait for the answer");
  await deliver("set_g30", { ok: true, confirmed: true, values: { ...STORED, X: 120 } });
  await expect(note(page, "ok")).toHaveText("G30 saved — confirmed by LinuxCNC");
  expect(await values(page)).toEqual(["120", "0", "-26.275"]);
  await expect(discard(page), "nothing left to discard").toBeDisabled();
});

test("a save with no answer keeps Discard closed until it ends, then says it is not confirmed", async ({ page }) => {
  await open(page, STORED, { set_g30: { ok: false, confirmed: null, error: "G30 not confirmed — refresh" } });
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect(note(page, "error")).toHaveText("G30 not confirmed — refresh");
  await expect(discard(page), "the save ended: the draft is the operator's again").toBeEnabled();
  await discard(page).click();
  expect(await values(page)).toEqual(["100", "0", "-26.275"]);
});

test("Discard while a capture is out: the capture takes nothing over", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "Y", 7);
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("capture_g30");
  await expect(discard(page), "a capture is out: Discard stays open").toBeEnabled();
  await discard(page).click();
  expect(await values(page)).toEqual(["100", "0", "-26.275"]);
  await deliver("capture_g30", { ok: true, confirmed: true, values: STORED, current: { X: 10, Y: 20, Z: -5 }, units: "mm" });
  await page.waitForTimeout(300);
  expect(await values(page), "the discarded capture took nothing over").toEqual(["100", "0", "-26.275"]);
  await expect(page.locator(".tsPanel .statusNote.warn:not(.tsMachine)"), "discarded: nothing to say").toHaveCount(0);
  expect((await sent()).map(c => c.cmd), "nothing written").toEqual(["capture_g30"]);
});

// Codex R437 MT-I22: a capture started from an UNCHANGED draft is itself
// something to discard — the button opens while it is out.
test("a capture from an unchanged draft can be discarded; it takes nothing over", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await expect(discard(page), "nothing to discard yet").toBeDisabled();
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("capture_g30");
  await expect(discard(page), "the capture out is discardable").toBeEnabled({ timeout: 1500 });
  await discard(page).click();
  await deliver("capture_g30", { ok: true, confirmed: true, values: STORED, current: { X: 10, Y: 20, Z: -5 }, units: "mm" });
  await page.waitForTimeout(300);
  expect(await values(page)).toEqual(["100", "0", "-26.275"]);
  expect((await sent()).map(c => c.cmd), "nothing written").toEqual(["capture_g30"]);
});

// Codex R437 MT-I23, per axis since package 5b: an entry made DURING a read is
// the operator's even when it equals the old stored value — it stays while its
// own stored value does, and ends NAMED when another one is stored by now.
test("Refresh ends an entry whose own stored value changed — also one that equals the old one — and names it", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("read_g30");
  await enter(page, "X", 120);
  await enter(page, "X", 100);
  await deliver("read_g30", { ok: true, confirmed: true, values: { ...STORED, X: 105 } });
  await expect(ended(page)).toHaveText("Not saved: X 100.000 — enter it again");
  await expect(field(page, "X")).toHaveValue("105");
  await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC");
  await expect(discard(page), "a hint is nothing to discard").toBeDisabled();
});

/** The keypad on `l` with an expression typed, not confirmed. */
async function begin(page: Page, l: string, text: string) {
  await field(page, l).click();
  await page.keyboard.type(text);
}
const basedOn = async () => (await sent()).filter(c => c.cmd === "set_g30").map(c => ({ values: c.values, based_on: c.based_on }));

// Codex R786 MT-I269: the entry stands on what the section showed when the
// KEYPAD OPENED. 100+20 begun on X = 100 went out as X = 120 on X = 130 —
// another station's value taken as its own basis — because it was judged at OK.
for (const [name, before] of [["a value read while the keypad is open", "open"], ["…and while its entry waits hidden", "hidden"]] as const) {
  test(`${name}: the entry ends at OK, named — never saved on a value nobody saw`, async ({ page }) => {
    await open(page, STORED);
    await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
    await page.getByRole("button", { name: "Refresh", exact: true }).click();
    await begin(page, "X", "100+20");
    if (before === "hidden") {
      await page.getByRole("button", { name: "Close keyboard", exact: true }).click();
      await expect(page.locator(".nkStrip")).toHaveCount(0);
    }
    await deliver("read_g30", { ok: true, confirmed: true, values: { ...STORED, X: 130 } });
    await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC");
    if (before === "hidden") await field(page, "X").click();
    await page.keyboard.press("Enter");
    await expect(ended(page)).toHaveText("Not saved: X 120.000 — enter it again");
    await expect(field(page, "X")).toHaveValue("130");
    await expect(page.getByRole("button", { name: "Save G30", exact: true })).toBeDisabled();
    // seen now, and entered again: it stands on the 130
    await enter(page, "X", 120);
    await expect(ended(page)).toHaveCount(0);
    await page.getByRole("button", { name: "Save G30", exact: true }).click();
    await expect.poll(basedOn).toEqual([{ values: { X: 120 }, based_on: { X: 130 } }]);
  });
}

test("an entry begun in a captured position ends with it: a new capture, or a Discard, takes its basis away", async ({ page }) => {
  const at = (X: number) => ({ ok: true, confirmed: true, values: STORED, current: { X, Y: 20, Z: -5 }, units: "mm" });
  await open(page, STORED, { capture_g30: at(55) });
  const capture = page.getByRole("button", { name: "Use Current Position", exact: true });
  await capture.click();
  await expect.poll(() => values(page)).toEqual(["55", "20", "-5"]);
  await begin(page, "X", "55+1");
  await ctl({ op: "replies", replies: { capture_g30: at(80) } });
  await capture.click();                               // the press hides the keypad, its entry waits
  await expect.poll(() => values(page)).toEqual(["80", "20", "-5"]);
  await field(page, "X").click();
  await page.keyboard.press("Enter");
  await expect(ended(page)).toHaveText("Not saved: X 56.000 — enter it again");
  expect(await values(page), "the new position as it was captured").toEqual(["80", "20", "-5"]);
  await begin(page, "X", "80+1");
  await discard(page).click();
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await field(page, "X").click();
  await page.keyboard.press("Enter");
  await expect(ended(page)).toHaveText("Not saved: X 81.000 — enter it again");
  expect(await values(page)).toEqual(["100", "0", "-26.275"]);
});

test("another axis read while the keypad is open leaves the entry; the section's own save under it carries it", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 110);
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(basedOn).toEqual([{ values: { X: 110 }, based_on: { X: 100 } }]);
  await begin(page, "X", "110+20");                    // on the 110 just sent
  await deliver("set_g30", { ok: true, confirmed: true, values: { ...STORED, X: 110, Y: 25 } });
  await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC");
  await page.keyboard.press("Enter");
  await expect.poll(() => values(page)).toEqual(["130", "25", "-26.275"]);
  await expect(ended(page)).toHaveCount(0);
  await ctl({ op: "clearCmds" });
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(basedOn, { message: "on the value its own save wrote" }).toEqual([{ values: { X: 130 }, based_on: { X: 110 } }]);
});

test("the file read after a units change: an entry made during it was made on the value shown — another one ends it, named", async ({ page }) => {
  // loadG30 (R437 MT-I23; package 5b): the units change reads the file again
  // while the section still shows X = 100. An entry made during that read —
  // 120, then 100 again — was made on that 100: the 105 read now never
  // becomes its basis unseen, and the entry never goes without a word. Z's
  // stored value is the one shown: its entry stays
  let release!: () => void;
  const held = new Promise<void>(r => { release = r; });
  try {
    await open(page, STORED);
    await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
    let reads = 0;
    await page.route("**/g30*", async r => {             // the units change's read (X = 105), held
      reads++;
      await held;
      await r.fulfill({ contentType: "application/json",
        body: JSON.stringify({ ok: true, values: { ...STORED, X: 105 }, mtime_ms: Date.UTC(2026, 8, 28, 12, 6), units: "in" }) });
    });
    await ctl({ op: "setViewerInit", data: { units: "in", stl_base_url: "/machine/", parts: [], kinematics: [],
      axes: ["X", "Y", "Z"], machine_bounds: { origin: [0, 0, 0], size: [100, 100, 100] }, ini_config: { linear_units: "in" } } });
    await expect.poll(() => reads, { message: "the units change reads the file again" }).toBeGreaterThan(0);
    await expect.poll(() => values(page), { message: "the section still shows the values" }).toEqual(["100", "0", "-26.275"]);
    await enter(page, "X", 120);
    await enter(page, "X", 100);
    await enter(page, "Z", -30);
    release();
    await expect(ended(page)).toHaveText(/^Not saved: X 100\.0+ — enter it again$/);
    await expect.poll(() => values(page)).toEqual(["105", "0", "-30"]);
    await expect(storedLine(page)).toHaveText(/· draft not saved$/);
  } finally {
    release();
  }
});

test("Refresh keeps an entry typed BEFORE it (machine day F17)", async ({ page }) => {
  await open(page, STORED, { read_g30: { ok: true, confirmed: true, values: { ...STORED, X: 105 } } });
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "Y", 4);
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(page.locator(".tsPanel .statusNote.warn:not(.tsMachine)")).toHaveText("Stored G30 refreshed — your entry stays a draft");
  expect(await values(page), "the untouched X follows at once").toEqual(["105", "4", "-26.275"]);
  await expect(storedLine(page)).toHaveText("Stored: confirmed by LinuxCNC · draft not saved");
  await discard(page).click();
  expect(await values(page)).toEqual(["105", "0", "-26.275"]);
});

// Package 5b (Codex MT779-03, MT780-05): another station's axis is never put
// back by an entry that is not about it — a captured POSITION is about all.
test("another station's Y stays: an entry in X follows it, sends X alone and is saved", async ({ page }) => {
  await open(page, STORED, { read_g30: { ok: true, confirmed: true, values: { ...STORED, Y: 25 } } });
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect.poll(() => values(page)).toEqual(["120", "25", "-26.275"]);
  await ctl({ op: "clearCmds" });
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "set_g30").map(c => ({ values: c.values, based_on: c.based_on })))
    .toEqual([{ values: { X: 120 }, based_on: { X: 100 } }]);
  await deliver("set_g30", { ok: true, confirmed: true, values: { ...STORED, X: 120, Y: 25 } });
  await expect(note(page, "ok")).toHaveText("G30 saved — confirmed by LinuxCNC");
  expect(await values(page)).toEqual(["120", "25", "-26.275"]);
});

test("a captured position is one: every axis goes out, the unchanged ones too, and a foreign Y ends all of it", async ({ page }) => {
  await open(page, STORED, { capture_g30: { ok: true, confirmed: true, values: STORED, current: { X: 120, Y: 0, Z: -26.275 }, units: "mm" } });
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(() => values(page)).toEqual(["120", "0", "-26.275"]);
  await ctl({ op: "clearCmds" });
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(async () => (await sent()).find(c => c.cmd === "set_g30")?.based_on, "the gateway compares every axis").toEqual(STORED);
  expect((await sent()).find(c => c.cmd === "set_g30")!.values).toEqual({ X: 120, Y: 0, Z: -26.275 });
  // the gateway found another Y before it wrote anything
  await deliver("set_g30", { ok: false, confirmed: true, values: { ...STORED, Y: 25 }, error: "G30 changed meanwhile — reload" });
  await expect(note(page, "error")).toHaveText("G30 changed meanwhile — reload");
  await expect(ended(page)).toHaveText("Not saved: X 120.000, Y 0.000, Z -26.275 — capture it again");
  expect(await values(page)).toEqual(["100", "25", "-26.275"]);
});

test("a reconnect ends a typed entry, equal numbers or not; the section stays readable through it", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  try {
    await ctl({ op: "refuseWs", on: true });
    await ctl({ op: "shutdownClose" });
    await expect(page.getByText("Server shutting down")).toBeVisible();
    await ctl({ op: "refuseWs", on: false });
    await expect(ended(page)).toHaveText("Not saved: X 120.000 — enter it again", { timeout: 12_000 });
    await expect.poll(() => values(page), { message: "the same numbers prove no same machine" }).toEqual(["100", "0", "-26.275"]);
    await expect(storedLine(page)).toHaveText(/^Stored: as of LinuxCNC's last synch \(\d\d:\d\d\)$/);
    await closeSettings(page);   // a hint asks nothing
  } finally {
    await ctl({ op: "refuseWs", on: false });
  }
});

test("a connection lost while a save is out: its entry ends as not confirmed, never as not saved", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("set_g30");
  try {
    await ctl({ op: "refuseWs", on: true });
    await ctl({ op: "shutdownClose" });
    await expect(page.getByText("Server shutting down")).toBeVisible();
    await ctl({ op: "refuseWs", on: false });
    await expect(ended(page)).toHaveText("Not confirmed: X 120.000 — check the stored G30", { timeout: 20_000 });
  } finally {
    await ctl({ op: "refuseWs", on: false });
  }
});

test("just opened, or another section and back: nothing is asked, the draft is still there", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await closeSettings(page);
  await openSettings(page, "Toolsetter");
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  await openSettings(page, "Machine");
  await expect(ask(page)).toHaveCount(0);
  await openSettings(page, "Toolsetter");
  expect(await values(page)).toEqual(["120", "0", "-26.275"]);
});

test("closing over a draft asks: Keep editing keeps it, Discard closes and writes nothing", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  const x = settingsOf(page).getByRole("button", { name: "Close settings", exact: true });
  await x.click();
  await expect(ask(page).locator(".dialogBody")).toHaveText("The G30 position is not saved.");
  await ask(page).getByRole("button", { name: "Keep editing", exact: true }).click();
  await expect(settingsOf(page)).toBeVisible();
  expect(await values(page)).toEqual(["120", "0", "-26.275"]);
  await x.click();
  await ask(page).getByRole("button", { name: "Discard", exact: true }).click();
  await expect(settingsOf(page)).toHaveCount(0);
  await openSettings(page, "Toolsetter");
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  expect(await sent()).toEqual([]);
});

test("closing over a capture still out asks; discarded, its late answer changes nothing", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await page.getByRole("button", { name: "Use Current Position", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("capture_g30");
  await settingsOf(page).getByRole("button", { name: "Close settings", exact: true }).click();
  await ask(page).getByRole("button", { name: "Discard", exact: true }).click();
  await expect(settingsOf(page)).toHaveCount(0);
  await openSettings(page, "Toolsetter");
  await deliver("capture_g30", { ok: true, confirmed: true, values: STORED, current: { X: 10, Y: 20, Z: -5 }, units: "mm" });
  await page.waitForTimeout(300);
  expect(await values(page)).toEqual(["100", "0", "-26.275"]);
  expect((await sent()).map(c => c.cmd), "nothing written").toEqual(["capture_g30"]);
});

test("a save on its way: no way closes Settings, each says why where it was pressed; the answer opens them", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  await page.getByRole("button", { name: "Save G30", exact: true }).click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("set_g30");
  const hint = page.locator(".btnHint");
  const x = settingsOf(page).getByRole("button", { name: "Close settings", exact: true });
  const overlay = page.locator(".dialogOverlay").last();
  const ways: [string, () => Promise<void>][] = [
    ["the X", () => x.click()],
    ["the backdrop", async () => { const b = (await overlay.boundingBox())!; await page.mouse.click(b.x + 2, b.y + 2); }],
    ["the Settings button", () => page.getByTitle("Settings", { exact: true }).click()],
    ["another dialog", () => page.getByTitle("G-code Reference", { exact: true }).click()],
  ];
  for (const [what, press] of ways) {
    await press();
    await expect(hint, what).toHaveText("Saving G30 — wait for the answer");
    await expect(settingsOf(page), what).toBeVisible();
    await expect(ask(page), `${what}: nothing to discard`).toHaveCount(0);
    await expect(page.getByRole("dialog"), `${what}: no other dialog`).toHaveCount(1);
    await page.mouse.click((await field(page, "Z").boundingBox())!.x - 4, 400);   // the next press ends the hint
    await expect(hint).toHaveCount(0);
  }
  await deliver("set_g30", { ok: true, confirmed: true, values: { ...STORED, X: 120 } });
  await expect(note(page, "ok")).toHaveText("G30 saved — confirmed by LinuxCNC");
  await closeSettings(page);
});

test("another page switches the toolsetter off: the section stays while its G30 position is not saved", async ({ page }) => {
  await open(page, STORED);
  await expect.poll(() => values(page)).toEqual(["100", "0", "-26.275"]);
  await enter(page, "X", 120);
  await openSettings(page, "Machine");
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { ...SETTINGS, features: { toolsetter: false } } } });
  const tab = settingsOf(page).getByRole("tab", { name: "Toolsetter", exact: true });
  await page.waitForTimeout(300);
  await expect(tab, "held by its draft from another section").toHaveCount(1);
  await openSettings(page, "Toolsetter");
  await discard(page).click();
  await expect(tab, "in use: until it is left").toHaveCount(1);
  await openSettings(page, "Machine");
  await expect(tab).toHaveCount(0);
});
