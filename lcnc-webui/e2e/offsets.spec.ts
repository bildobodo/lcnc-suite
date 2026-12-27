import { test, expect, type Page } from "./test";
import { ctl } from "./ctl";
import { PROFILES, VIEWPORTS, openLayout, setLayoutState, settleLayout } from "./layout-fixtures";

// The Offsets panel's contract (operator points P5/P6, Codex R21–R23):
// - the auxiliary rows read each axis from its CANONICAL slot (on XYZAC the C
//   column showed B's G92 — the visible column index was used);
// - unknown is never zero: one summary line says "nothing in effect" only
//   when every source is known, else names the unknown source;
// - a cell has a keyboard path (a value button), opens in DEGREES for A/C,
//   and only the cell being edited carries the edit mark;
// - a row click selects for Clear and never switches the machine's WCS.
//
// The worker's own mock (e2e/test.ts): its state is this test's alone, reset
// and checked before every test.

const XYZAC = PROFILES.find(p => p.name === "5axis-xyzac")!;
const canon = (o: Partial<Record<string, number>>) => "XYZABCUVW".split("").map(l => o[l] ?? 0);
const row = (name: string, o: Partial<Record<string, number>> = {}) =>
  ({ name, x: 0, y: 0, z: 0, a: 0, c: 0, r: 0, ...o });
const WCS = ["G54", "G55", "G56", "G57", "G58", "G59", "G59.1", "G59.2", "G59.3"].map(n => row(n, n === "G54" ? { x: 10, c: 45 } : {}));

async function openOffsets(page: Page, data: Record<string, unknown>) {
  await openLayout(page, XYZAC, VIEWPORTS.find(v => v.name === "desktop")!);
  await setLayoutState(page, XYZAC, "homed");
  await ctl({ op: "status_delta", data: { wcs_table: WCS, g5x_index: 1, ...data } });
  await page.locator(".sidePane").getByRole("tab", { name: "Offsets", exact: true }).click();
  await settleLayout(page);
  await ctl({ op: "clearCmds" });
}
const sent = async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd: string; [k: string]: unknown }[])
  .filter(c => !["hello", "arm", "client_diag", "tab_visibility", "get_tool_table", "heartbeat"].includes(c.cmd));
const cells = (page: Page, i: number) =>
  page.locator(".offsetPanel tbody tr.auxRow").nth(i).locator("td").allTextContents();

test("the auxiliary rows read each axis from its canonical slot — on XYZAC, C is not B", async ({ page }) => {
  await openOffsets(page, {
    g92_offset: canon({ X: 1, B: 5, C: 6 }), tool_offset: canon({ Z: 45.7, B: 7, C: 8 }),
    eoffset_enabled: false, eoffset_z: 0,
  });
  // columns: name, X, Y, Z, A, C, R
  expect((await cells(page, 0)).map(t => t.trim()), "G52/G92").toEqual(["G52/G92", "1.0000", "0.0000", "0.0000", "0.0000", "6.0000", ""]);
  expect((await cells(page, 1)).map(t => t.trim()), "G43").toEqual(["G43", "0.0000", "0.0000", "45.7000", "0.0000", "8.0000", ""]);
});

// The rows below the fixtures explain themselves where a touchscreen reaches
// them (operator P6, Codex R24; asked again 2026-09-29): the explanation lived
// in hover titles only, and "Tool" read as the Tool strip's table length.
test("the rows below the fixtures explain themselves on a tap: G52/G92 is one register that stays, G43 is the offset in effect", async ({ page }) => {
  await openOffsets(page, { g92_offset: canon({ X: 1 }), tool_offset: canon({ Z: 45.7 }), eoffset_enabled: false, eoffset_z: 0 });
  expect((await cells(page, 0))[0]!.trim()).toBe("G52/G92");
  expect((await cells(page, 1))[0]!.trim(), "named by its G-code, not \"Tool\"").toBe("G43");
  const help = page.locator(".offsetPanel thead").getByRole("button", { name: "Help: Offsets in effect", exact: true });
  await help.click();
  const pop = page.locator(".helpPopover:popover-open");
  // "by default": DISABLE_G92_PERSISTENCE = 1 clears them (Codex R36 OP-I07)
  await expect(pop).toContainText("G52/G92 — shared register; kept by default after end/restart; G92.2 suspends it");
  await expect(pop).toContainText("G43 — in effect, not the tool table");
  await help.click();
  await expect(pop).toHaveCount(0);
  // one source: no second explanation in a hover title on those rows
  for (const i of [0, 1]) {
    expect(await page.locator(".offsetPanel tbody tr.auxRow").nth(i).locator("td").first().getAttribute("title")).toBeNull();
  }
});

test("unknown is never zero: the summary names what is unknown, and says 'none' only when all is known", async ({ page }) => {
  await openOffsets(page, { g92_offset: canon({}), tool_offset: canon({}), eoffset_enabled: false, eoffset_z: 0 });
  const summary = page.locator(".offsetPanel .offsetSummary");
  await expect(summary).toHaveText("No G52/G92, G43 or comp offset in effect");
  await expect(page.locator(".offsetPanel tr.auxRow")).toHaveCount(0);
  await ctl({ op: "status_delta", data: { eoffset_enabled: null } });
  await expect(summary, "an amount of 0 with an unknown enable proves nothing").toHaveText("Offset status unknown — comp");
  await ctl({ op: "status_delta", data: { eoffset_enabled: true, eoffset_z: 0 } });
  await expect(summary, "comp in effect at 0: its row, no summary").toHaveCount(0);
  expect((await cells(page, 0)).map(t => t.trim())).toEqual(["Comp", "", "", "0.0000", "", "", ""]);
  await ctl({ op: "status_delta", data: { eoffset_z: null } });
  await expect(summary, "enabled with no amount is unknown").toHaveText("Offset status unknown — comp");
  await ctl({ op: "status_delta", data: { eoffset_enabled: false, g92_offset: null } });
  await expect(summary).toHaveText("Offset status unknown — G52/G92");
});

test("a cell opens from the keyboard, in degrees for A/C, and only that cell carries the edit mark", async ({ page }) => {
  await openOffsets(page, { g92_offset: canon({}), tool_offset: canon({}), eoffset_enabled: false, eoffset_z: 0 });
  const edit = page.getByRole("button", { name: "Edit G54 C", exact: true });
  await edit.focus();
  await page.keyboard.press("Enter");
  const heading = page.locator(".nkStrip > .sub");
  await expect(heading).toHaveText("G54 · C · °");
  const marked = page.locator(".offsetPanel td.editingCell");
  await expect(marked).toHaveCount(1);
  await expect(marked.getByRole("button", { name: "Edit G54 C", exact: true })).toHaveCount(1);
  await page.getByRole("button", { name: "Close keyboard", exact: true }).click();
  await expect(marked).toHaveCount(0);
  await page.getByRole("button", { name: "Edit G54 X", exact: true }).click();
  await expect(heading).toHaveText("G54 · X · mm");
  expect(await sent(), "opening edits nothing").toEqual([]);
});

test("the active fixture is named, not only tinted; a row click selects for Clear and never switches the WCS", async ({ page }) => {
  await openOffsets(page, { g92_offset: canon({}), tool_offset: canon({}), eoffset_enabled: false, eoffset_z: 0 });
  const active = page.locator('.offsetPanel tbody tr[aria-current="true"]');
  await expect(active).toHaveCount(1);
  await expect(active.locator("td").first()).toHaveText("G54");
  await page.locator(".offsetPanel tbody tr", { hasText: "G55" }).locator("td").first().click();
  await expect(page.getByRole("button", { name: /^Clear G55/ })).toBeVisible();
  expect(await sent(), "selecting a row sends nothing").toEqual([]);
  await expect(active.locator("td").first(), "the machine's WCS stays").toHaveText("G54");
});

// Codex R25 OP-I06 + answer 5: locked, a value is text in its button's place —
// a focused value keeps a focus IN ITS CELL (never BODY, where an arrow jogs
// and Space starts the program), the next keys stay there, the reason stands
// once under the head, and the focus goes back to the button when the gate
// opens. Surface compensation on: `probe` closes, jog and run stay open.
const PERMS_ALL = Object.fromEntries(["idle", "jog", "override", "ready", "run", "machineFrame", "probeCycle", "toolMeasure", "g30Capture", "goZero",
  "planeFrame", "step", "abort", "probe", "zero", "touchoff", "touchoffRotary", "twpCapture", "surfaceComp", "surfaceScan",
  "safety", "setup", "sourceWrite", "toolTableWrite", "armed", "always",
  // button gates D
  "programLoad", "modeManual", "modeCoord", "parameterRead", "g30Write", "spindleManual", "armEnable", "estopReset"].map(g => [g, true]));
test("a focused value keeps its focus in its cell while locked; the next keys stay local; the lock says why once", async ({ page }) => {
  await openOffsets(page, { g92_offset: canon({}), tool_offset: canon({}), eoffset_enabled: false, eoffset_z: 0 });
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { keyboard: { jogEnabled: true, buttonsEnabled: true } } } });
  await ctl({ op: "status_delta", data: { permissions: PERMS_ALL } });
  const line = page.locator(".offsetPanel .lockLine");
  await expect(line).toHaveText("Select a value to edit it");
  const heightBefore = await line.evaluate(e => e.getBoundingClientRect().height);
  await page.getByRole("button", { name: "Edit G54 C", exact: true }).focus();
  await ctl({ op: "status_delta", data: { eoffset_enabled: true,
    permissions: { ...PERMS_ALL, probe: false, zero: false, touchoff: false, touchoffRotary: false, surfaceComp: false, surfaceScan: false },
    permission_reasons: { probe: "Surface compensation on — switch it off first" } } });
  await expect(line).toHaveText("Read-only — Surface compensation on — switch it off first");
  expect(await line.evaluate(e => e.getBoundingClientRect().height), "one reserved line").toBe(heightBefore);
  await expect.poll(() => page.evaluate(() => {
    const a = document.activeElement as HTMLElement;
    return a.classList.contains("cellValue") ? a.closest("td")!.getAttribute("data-input-area")!.split(":").slice(-2).join(":") : a.tagName;
  }), "the focus stays in G54 C").toBe("G54:c");
  await ctl({ op: "clearCmds" });
  for (const key of ["ArrowRight", "ArrowUp", "Space", "Enter", "PageDown"]) await page.keyboard.press(key);
  await page.waitForTimeout(300);
  expect(await sent(), "no jog, no cycle start, no edit").toEqual([]);
  await ctl({ op: "status_delta", data: { eoffset_enabled: false, permissions: PERMS_ALL, permission_reasons: {} } });
  await expect(page.getByRole("button", { name: "Edit G54 C", exact: true }), "back on the button").toBeFocused();
  await expect(line).toHaveText("Select a value to edit it");
});

// F-G5X step 1 (operator 2026-11-26: "reduce messages"): the coordinate basis
// marks ONLY a real finding — loud and short, at the viewer card, the Setup
// strip's frame title and the Offsets panel; nothing for a basis merely not
// confirmed; Read only where no read runs by itself (capability `error`).
const COORD = { state: "unconfirmed", reason: "Coordinate basis not confirmed", path: "python", capability: "ok",
                delivery: "active", findings: {}, open_rows: [2], index_open: false, read: null, last: null,
                point: null, publication: null };
const marks = (page: Page) => page.locator("[data-coord-basis]");

test("the coordinate basis: no mark while merely not confirmed; a finding marks the card, the strip title and Offsets", async ({ page }) => {
  await openOffsets(page, {});
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: COORD } });
  await expect(page.locator(".offsetPanel .offLabel").first()).toBeVisible();
  await expect(marks(page), "unconfirmed: no notice anywhere").toHaveCount(0);
  await expect(page.locator(".offsetPanel").getByRole("button", { name: "Read from LinuxCNC", exact: true })).toHaveCount(0);
  const finding = "G54 X: interpreter 5 · status 0";
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: { ...COORD, state: "inconsistent", reason: finding,
                                                                       findings: { origin: finding } } } });
  await expect(page.locator(".offsetPanel [data-coord-basis=finding]")).toContainText(finding);
  await expect(page.locator(".hudNotes [data-coord-basis=finding]")).toContainText(finding);
  await expect(page.locator(".wcsTitle [data-coord-basis=finding]")).toHaveText(/G54\?/);
  // none while a program runs
  await ctl({ op: "status_delta", data: { interp_state: 2 } });
  await expect(marks(page)).toHaveCount(0);
  await ctl({ op: "status_delta", data: { interp_state: 1 }, envelope: { coord_basis: null } });
  await expect(marks(page)).toHaveCount(0);
});

test("Offsets → Read is offered only after a read ended in an error, and sends coord_read", async ({ page }) => {
  await openOffsets(page, {});
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: { ...COORD, capability: "failed" } } });
  await expect(page.locator(".offsetPanel").getByRole("button", { name: "Read from LinuxCNC", exact: true })).toHaveCount(0);
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: { ...COORD, capability: "error" } } });
  const read = page.locator(".offsetPanel").getByRole("button", { name: "Read from LinuxCNC", exact: true });
  await expect(read).toBeVisible();
  await read.click();
  await expect.poll(async () => (await sent()).map(c => c.cmd)).toContain("coord_read");
  await ctl({ op: "status_delta", data: {}, envelope: { coord_basis: null } });
});
