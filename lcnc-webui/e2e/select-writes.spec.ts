// No select is written while the machine talks (operator 2026-10-04, after
// the G-code reference's group list): Firefox rebuilds an OPEN dropdown on
// ANY change inside a <select> — on macOS the choice was lost, on Linux the
// list flickered back — and Vue re-assigns a bound <option value> on every
// render of a component whose slot is dynamic. So every select of the app,
// in the state that shows it, must see NO mutation inside it while status
// packets flow (idle position, a run's G0 ↔ G1, a tool change, the feed) and
// a gamepad is polled. Counted with a MutationObserver — browser-neutral;
// Firefox is what reacts.
import { test, expect, type Page } from "./test";
import { encode } from "@msgpack/msgpack";
import { withLimitRuns } from "./limitRuns";
import { ctl, publishToolTable } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS, settleLayout } from "./layout-fixtures";
import { fulfillPreview, routeText, servedText, sourceOf } from "./programFixture";
import { openProvenPlane, guide, btn, adoptPlane } from './plane-guide';
import { publishPlane } from './plane-publication';
import { openTool } from './plane-tool';

const G = [9, 800, -1, 170, 400, 210, 900, 940, 540, 490, 980, 640, -1, 970, 911, 80, -1];
const M = [9, -1, 5, -1, 9, -1, 48, -1, 53, 0];

/** Watch every visible select; returns a reader of the writes per select. */
async function watchSelects(page: Page): Promise<() => Promise<Record<string, string[]>>> {
  const names = await page.evaluate(() => {
    const w = window as unknown as { __writes: Map<string, string[]> };
    w.__writes = new Map();
    const seen: string[] = [];
    document.querySelectorAll("select").forEach((s, i) => {
      if (!s.getClientRects().length) return;
      // two selects of one name (the scrub bar's speed and the Sim tab's,
      // operator 2026-10-29) are watched apart
      let key = s.getAttribute("aria-label") ?? s.getAttribute("name") ?? s.labels?.[0]?.textContent?.trim() ?? `select ${i}`;
      if (w.__writes.has(key)) key = `${key} (${s.getAttribute("name") ?? i})`;
      seen.push(key);
      w.__writes.set(key, []);
      new MutationObserver(ms => ms.forEach(m => w.__writes.get(key)!.push(
        `${m.type} ${(m.target as Element).tagName ?? "#text"} ${m.attributeName ?? ""}`)))
        .observe(s, { subtree: true, childList: true, attributes: true, characterData: true });
    });
    return seen;
  });
  expect(names.length, "a select to watch").toBeGreaterThan(0);
  return () => page.evaluate(() => Object.fromEntries((window as unknown as { __writes: Map<string, string[]> }).__writes));
}

/** 20 packets of what a machine sends: position (idle), the motion mode
 *  flipping G0 ↔ G1 (a run), the spindle tool, the feed — and the pad. */
async function talk(page: Page) {
  for (let i = 0; i < 20; i++) {
    await ctl({ op: "status_delta", data: {
      position: [i, -i, 0, 0, 0, 0, 0, 0, 0], gcodes: G.map((c, j) => j === 1 ? (i % 2 ? 10 : 0) : c), mcodes: M,
      tool_in_spindle: i % 3, current_vel: i % 2 ? 12.5 : 0, motion_line: i,
    } });
    await page.evaluate(n => {
      const pad = (window as unknown as { __pad?: { axes: number[]; timestamp: number } }).__pad;
      if (pad) { pad.axes = [n % 2 ? 0.6 : -0.6, 0, 0, 0]; pad.timestamp = n; }
    }, i);
  }
}

async function expectNoWrites(page: Page, where: string) {
  const writes = await watchSelects(page);
  await talk(page);
  const got = await writes();
  for (const [name, list] of Object.entries(got)) expect(list, `${where} · ${name}: written while the machine talks`).toEqual([]);
  return Object.keys(got);
}

// The guide renders each published status. Observe actual DOM writes after
// each rendered generation, not merely after the mock has sent a packet.
async function expectPlaneSelectsStable(page: Page, names: string[], during?: (i: number) => Promise<void>) {
  for (const name of names) await expect(guide(page).getByRole('combobox', { name, exact: true })).toBeVisible();
  const writes = await watchSelects(page);
  for (let i = 0; i < 20; i++) if (during) await during(i); else await publishPlane(page, { op: 'status_delta', data: {
    position: [i, -i, 0, 0, 0, 0, 0, 0, 0], current_vel: 0, tool_number: i % 2 ? 99 : 12,
  } });
  const got = await writes();
  expect(Object.keys(got)).toEqual(expect.arrayContaining(names));
  for (const name of names) expect(got[name], `${name}: written while the machine talks`).toEqual([]);
}
const planePortrait = { name: 'portrait', width: 900, height: 1200, touch: true };

test('K316: Plane method choices and status leave option rows untouched', async ({ page }) => {
  await openProvenPlane(page, 'Known Angles', planePortrait);
  await page.evaluate(() => { document.documentElement.style.zoom = '1.5'; });
  await expectPlaneSelectsStable(page, ['Plane method'], async i => {
    if (i === 0) await guide(page).getByRole('combobox', { name: 'Plane method', exact: true }).selectOption('head');
    await publishPlane(page, { op: 'status_delta', data: { position: [i, 0, 0, 0, 0, 0, 0, 0, 0] } });
  });
  await expect(btn(page, 'Capture Plane')).toBeVisible();
});

test('K316: Next tool options survive status, and a changed description still appears', async ({ page }) => {
  await openTool(page, planePortrait);
  await expectPlaneSelectsStable(page, ['Next tool']);
  await publishToolTable([{ T: 12, P: 12, Z: 50, D: 6, type: 'endmill', description: 'Renamed cutter' },
    { T: 5, P: 5, Z: 50, D: 10, type: 'endmill', description: 'Other cutter' },
    { T: 99, P: 99, Z: 50, D: 4, type: 'probe', description: 'Probe' }]);
  await publishPlane(page, { op: 'status_delta', data: {} });
  await expect(guide(page).getByRole('combobox', { name: 'Next tool', exact: true }).locator('option[value="12"]')).toHaveText('T12 · Renamed cutter');
});

test('K316: Face point options survive status, and measured/check points still update', async ({ page }) => {
  await openProvenPlane(page, null, planePortrait); await btn(page, 'Probe Face').click();
  const rejectedFit = (revision: number, remeasure: number) => ({ id: 'select-face', revision,
    valid: true, applied: false, invalid_reason: null, measuring: null, point_reference: 'ball_center', frame: 'table_relative_G54',
    points: Object.fromEntries([1, 2, 3].map(s => [String(s), { state: 'complete', run: s, reason: null, center: [s * 10, 0, 0] }])),
    candidate: { ok: false, error: 'Points nearly on a line — move the marked point', remeasure_slot: remeasure } });
  await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_points: rejectedFit(6, 2) } });
  await expectPlaneSelectsStable(page, ['Contact to probe'], async i => {
    await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_points: rejectedFit(7 + i, 2 + i % 2) } });
  });
  await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_points: {
    id: 'select-face', revision: 30, valid: true, applied: false, invalid_reason: null, measuring: null,
    point_reference: 'ball_center', frame: 'table_relative_G54',
    points: { '1': { state: 'complete', run: 1, reason: null, center: [10, 0, 0] } }, candidate: null,
  } } });
  const select = guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true });
  await expect(select.locator('option[value="1"]')).toHaveText('✓ Point 1 of 3');
  await expect(select).toHaveValue('2');
  await guide(page).getByLabel('Check point 4', { exact: true }).check();
  await expect(select.locator('option[value="4"]')).toHaveText('Check Point 4');
});

test('K316: Zero point options survive status, and progress and method still update', async ({ page }) => {
  await openProvenPlane(page, null, planePortrait); await btn(page, 'Probe Face').click(); await adoptPlane(page, true);
  const zeroBook = (revision: number) => ({ result_id: 'select-zero', revision, valid: true, applied: false,
    invalid_reason: null, measuring: null, recovery: null, old_definition: null,
    measurements: {}, candidates: {} });
  await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_results: zeroBook(0) } });
  const select = guide(page).getByRole('combobox', { name: 'Contact to probe', exact: true });
  await select.selectOption('corner_y_2');
  // A later result revision resets manual navigation to the next open point;
  // its unchanged option rows must stay untouched even as model-value changes.
  await expectPlaneSelectsStable(page, ['Contact to probe'], async i => {
    await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_results: zeroBook(i + 1) } });
  });
  await expect(select).toHaveValue('z');
  await publishPlane(page, { op: 'status_delta', data: {}, envelope: { plane_results: {
    result_id: 'select-zero', revision: 22, valid: true, applied: false, invalid_reason: null, measuring: null,
    recovery: null, old_definition: null, measurements: { z: { state: 'complete', run_id: 1, error: null, value: { z_mm: .25 } } }, candidates: {},
  } } });
  await expect(select.locator('option[value="z"]')).toHaveText('✓ Z');
  const method = guide(page).getByRole('combobox', { name: 'Plane zero method', exact: true });
  await method.selectOption('holes');
  await expect(guide(page).getByRole('textbox', { name: 'Hole 1 X', exact: true })).toBeVisible();
  await method.selectOption('corner');
  await expect(select.locator('option')).toHaveText(['✓ Z', 'Front Edge · Point 1 of 2', 'Front Edge · Point 2 of 2', 'Left Edge · Point 1 of 2', 'Left Edge · Point 2 of 2']);
});

test("desktop: the Tools type filter, the tool editor's type, the Macros bar filter, the reference's group", async ({ page }) => {
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  await ctl({ op: "status_delta", data: { gcodes: G, mcodes: M } });
  const seen: string[] = [];
  await publishToolTable([{ T: 5, P: 5, D: 6, Z: -40, type: "endmill", description: "Five mill" }]);
  await page.getByRole("tab", { name: "Tools", exact: true }).click();
  await settleLayout(page);
  seen.push(...await expectNoWrites(page, "Tools"));
  await page.getByRole("button", { name: "Edit T5", exact: true }).click();
  await expect(page.getByRole("dialog").last()).toBeVisible();
  seen.push(...await expectNoWrites(page, "tool editor"));
  await page.getByRole("button", { name: "Close tool editor", exact: true }).click();
  await page.getByRole("tab", { name: "Macros", exact: true }).click();
  await settleLayout(page);
  seen.push(...await expectNoWrites(page, "Macros"));
  await page.getByTitle("G-code Reference", { exact: true }).click();
  seen.push(...await expectNoWrites(page, "reference"));
  expect(seen).toEqual(expect.arrayContaining(["Filter by type", "Filter by the bar", "Filter by group"]));
});

test("portrait 150 %: the side panel and the probing procedure selects", async ({ page }) => {
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "touch-portrait")!);
  await page.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
  await settleLayout(page);
  await page.getByRole("combobox", { name: "Side panel" }).selectOption({ label: "Probing" });
  await settleLayout(page);
  const seen = await expectNoWrites(page, "portrait 150 %");
  expect(seen).toEqual(expect.arrayContaining(["Side panel", "Probing procedure"]));
});

test("TWP on touch landscape: the jog step select", async ({ page }) => {
  await openLayout(page, PROFILES[2]!, VIEWPORTS.find(v => v.name === "touch-landscape")!);
  await settleLayout(page);
  expect(await expectNoWrites(page, "jog")).toContain("Jog step");
});

test("Settings › Gamepad with a pad polled: the mapping selects", async ({ page }) => {
  await page.addInitScript(() => {
    const pad = { id: "Xbox 360 Controller (STANDARD GAMEPAD Vendor: 045e Product: 028e)", index: 0, connected: true,
      mapping: "standard", timestamp: 0, axes: [0, 0, 0, 0],
      buttons: Array.from({ length: 17 }, () => ({ pressed: false, touched: false, value: 0 })) };
    (window as unknown as { __pad: typeof pad }).__pad = pad;
    Object.defineProperty(navigator, "getGamepads", { value: () => [pad, null, null, null] });
  });
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  // the mapping table shows with the pad's buttons on (and the jog section with its jog)
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { gamepad: { jogEnabled: true, buttonsEnabled: true } } } });
  await page.getByTitle("Settings", { exact: true }).click();
  await page.getByRole("dialog", { name: "Settings", exact: true }).getByRole("tab", { name: "Gamepad", exact: true }).click();
  await settleLayout(page);
  const seen = await expectNoWrites(page, "Gamepad");
  expect(seen.some(n => n.endsWith(" action")), `mapping selects watched: ${seen.join(", ")}`).toBe(true);
});

// Package 5c (Codex R792 MT792-03): the refusal or the confirmation of a
// mapping reaches the row while its list may be open again — the state is the
// cell's and the select's description; not one option is written for it.
test("Settings › Gamepad: a mapping's refusal and its confirmation write no option", async ({ page }) => {
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { gamepad: { jogEnabled: true, buttonsEnabled: true } } } });
  await ctl({ op: "settingsEcho", on: false });
  await page.getByTitle("Settings", { exact: true }).click();
  await page.getByRole("dialog", { name: "Settings", exact: true }).getByRole("tab", { name: "Gamepad", exact: true }).click();
  await ctl({ op: "clearCmds" });
  const cell = page.locator("td:has(select[aria-label$=' action'])").first();
  await cell.locator("select").selectOption({ label: "Abort" });
  type Save = { cmd: string; section?: string; req_id?: string; data?: unknown };
  const save = async () => ((await ctl({ op: "lastCmds" })).cmds as Save[]).find(c => c.cmd === "save_settings" && c.section === "gamepad");
  await expect.poll(async () => !!(await save())).toBe(true);
  await expect(cell).toHaveClass(/fs-draft/);
  const writes = await watchSelects(page);
  const { req_id, data } = (await save())!;
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id, ok: false, section: "gamepad", error: "Refused" } });
  await expect(cell).toHaveClass(/fs-refused/);
  await ctl({ op: "foreignSave", section: "gamepad", data });
  await expect(cell).not.toHaveClass(/fs-/);
  const got = Object.values(await writes()).flat();
  expect(got.length, "the observer saw the description change").toBeGreaterThan(0);
  expect(got.filter(w => w !== "attributes SELECT aria-describedby")).toEqual([]);
});

test("the tool library import's mode select", async ({ page }) => {
  const row = { T: 1, type: "endmill", D: 6, current_diameter: 6, Z: -42.3, description: "Updated", current_description: "Measured", reason: null, match: "number" };
  await page.route("**/import-tool-library", r => r.fulfill({ json: {
    ok: true, tools: [row], total: 1, existing_count: 3, skipped_duplicates: [],
    metadata_refresh: { rows: [row], updated: [1], skipped: [], revision: "r" } } }));
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  await page.getByRole("tab", { name: "Tools", exact: true }).click();
  await page.locator('input[type="file"][accept*=".fctb"]').setInputFiles({ name: "tools.json", mimeType: "application/json", buffer: Buffer.from('{"data":[]}') });
  await expect(page.getByText("Import Fusion 360 Tool Library", { exact: true })).toBeVisible();
  const seen = await expectNoWrites(page, "import");
  expect(seen.length, `import selects watched: ${seen.join(", ")}`).toBeGreaterThan(1);
});

test("the message center's filter while messages arrive and the machine talks", async ({ page }) => {
  // The center re-renders with every message; a status packet alone binds
  // nothing it shows — so messages arrive here, the real case.
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  await page.getByTitle(/^Messages \(\d+\)$/).click();
  const center = page.getByRole("dialog", { name: /^Messages/ });
  await expect(center).toBeVisible();
  const writes = await watchSelects(page);
  for (let i = 0; i < 10; i++) {
    await ctl({ op: "raw", frame: { type: "status_delta", armed: true,
      data: { position: [i, 0, 0, 0, 0, 0, 0, 0, 0], current_vel: i % 2 ? 12.5 : 0 },
      errors: [[i % 2 ? 1 : 6, `message ${i}`]] } });
  }
  await expect(center.locator("td.msgText", { hasText: "message 9" })).toHaveCount(1);
  const got = await writes();
  expect(Object.keys(got)).toContain("Filter messages");
  for (const [name, list] of Object.entries(got)) expect(list, `messages · ${name}: written while messages arrive`).toEqual([]);
});

// The Simulation tab (operator 2026-10-05): its list filter stands in a
// panel that re-renders as the simulation plays (the time, the next row),
// the speed in the bar that does — while the machine talks, neither may be
// written. The speed is the bar's alone since 2026-10-31.
test("the Simulation tab's list filter and the bar's speed while the simulation plays", async ({ page, context }) => {
  // A program with a timeline (the mock's own preview has none): 30 moves of
  // 10 s, played at ×10 — the tab re-renders with the time several times a
  // second, and the playback outlasts the packets.
  const feed = Array.from({ length: 30 }, (_, i) => [i * 3, i % 2 ? 20 : 0, 0]);
  const preview = Buffer.from(encode(withLimitRuns({ file: "/leak.ngc", preview_schema: 11, feed,
    feed_lines: feed.map((_, i) => i + 3), feed_seq: feed.map((_, i) => i + 3),
    feed_tcum: new Uint8Array(new Float32Array(feed.map((_, i) => i * 10)).buffer),
    violations: [{ line: 20, axis: "X", value: 110, limit: 100, kind: "max" }], violations_total: 1 })));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: "application/octet-stream", body: preview }));
  await routeText(context, "(sim)\nG0 X0\nG1 X10 F100\nM2\n");
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  await ctl({ op: "status_delta", data: { active_file: "/leak.ngc", is_enabled: false, enabled: false } });
  await ctl({ op: "loadGcode", source: sourceOf(servedText() ?? "") });
  await expect(page.locator(".scrubBar")).toBeVisible();
  await page.getByRole("tab", { name: "Sim", exact: true }).click();
  await page.locator('.scrubBar select[name="scrubSpeed"]').selectOption("10");
  await page.locator(".scrubBar input.toggle").check();
  await expect(page.locator(".simBanner")).toBeVisible();
  await page.locator('.scrubBar [title="Play the program through the machine model"]').click();
  const seen = await expectNoWrites(page, "Simulation");
  // the bar's speed and the tab's filter are watched
  expect(seen).toEqual(expect.arrayContaining(["Playback speed", "Show on the list"]));
});
