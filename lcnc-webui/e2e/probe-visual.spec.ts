import { test, expect } from "./test";
import { ctl } from "./ctl";
import { openLayout, PROFILES, settleLayout, VIEWPORTS } from "./layout-fixtures";
import { PROBE_VIEWS, type ProbeView } from "../src/probeViews";

// The probing procedures' reference images (test strategy TS248 d, plan
// vor-maschine R385): ONE image per procedure — seven, in Chromium and in
// the pinned Firefox core, each browser with its own references — and each
// procedure's grid cells counted and measured. The cells are the size check
// that holds without an image: Firefox 159/160 sized a probe glyph's
// percentage-wide SVG at zero and the grid fell to 10 px cells ("nur 9
// Punkte", operator 2026-11-02; natively red in the pin at the CSS before
// 769760ce). Surface has steps, no grid: counted as zero cells.
//
// The references are made where they are reviewed (visual.spec.ts): Linux on
// arm64, the dev VM. Another platform compares no image, says so in an
// annotation and still runs every size check (R385 F1 b) — the test runs,
// a comparison not made is no skip.
const REF_PLATFORM = "linux/arm64";
const HERE_PLATFORM = `${process.platform}/${process.arch}`;
const compareImages = HERE_PLATFORM === REF_PLATFORM;

/** Each procedure's grid: its cell count, ALL SEVEN named (a procedure
 *  without an entry fails below, never passes unmeasured). */
const CELLS: Record<ProbeView, number> = {
  outside: 9, inside: 9, angle: 9, boss: 6, ridge: 6, surface: 0, cal: 4,
};

test("every procedure has its grid entry", () => {
  expect(Object.keys(CELLS).sort()).toEqual(PROBE_VIEWS.map(v => v.id).sort());
});

for (const view of PROBE_VIEWS) {
  test(`${view.label}: the procedure's grid cells and its reference image`, async ({ page }, info) => {
    await openLayout(page, PROFILES[0]!, VIEWPORTS[0]!);
    const side = page.locator(".sidePane");
    await side.getByRole("tab", { name: "Probing", exact: true }).click();
    await side.getByRole("tab", { name: view.label, exact: true }).click();
    const panel = side.locator(".probePanel");
    await expect(panel).toBeVisible();
    // Surface opens where the work stands (its first step here); its scan
    // grid is the step with the fields.
    if (view.id === "surface") await side.getByRole("tab", { name: "3 Grid" }).click();
    await settleLayout(page);

    const cells = await panel.locator(".gridCell").evaluateAll(els => els.map(el => {
      const r = el.getBoundingClientRect();
      return [Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10];
    }));
    // Soft: a failed size check does not stop the image — the glyph collapse
    // is red in the image AND in the size check (TS248-05), each on its own.
    expect.soft(cells.length, `${view.label}: grid cells`).toBe(CELLS[view.id]);
    // the collapse gave 10 px cells: every cell keeps a touch-size square
    expect.soft(cells.filter(([w, h]) => w < 44 || Math.abs(w - h) > 1), `${view.label}: square cells of at least 44 px ${JSON.stringify(cells)}`)
      .toEqual([]);

    if (!compareImages) {
      const why = `references are ${REF_PLATFORM}, this is ${HERE_PLATFORM}`;
      info.annotations.push({ type: "images not compared", description: why });
      console.log(`probe-visual: ${view.label} — the image is not compared (${why}); the cells are checked`);
      return;
    }
    await panel.evaluate(el => el.scrollTo(0, 0));
    await settleLayout(page);
    await expect(panel).toHaveScreenshot(`probe-${view.id}.png`, {
      animations: "disabled", caret: "hide", scale: "css",
      threshold: 0.2, maxDiffPixelRatio: 0.002,
    });
  });
}

// (from probe-click: a probe-click attempt must send its job — this one
// proves the note comes WITHOUT one)
const sentCmds = async () => ((await ctl({ op: 'lastCmds' })) as { cmds?: { cmd?: string }[] }).cmds ?? [];

// The pocket's bounded search is said AT REST (Codex R437 MT-I24): while a
// pocket size is 0, a note under the size fields — before any press, no job
// sent; it goes with the size.
test("Boss/Pocket: a pocket at 0 says its limited search before any press", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v => v.name === 'desktop')!);
  const side = page.locator('.sidePane');
  await side.getByRole('tab', { name: 'Probing', exact: true }).click();
  await ctl({ op: 'clearCmds' });
  await side.getByRole('tab', { name: 'Boss/Pocket', exact: true }).click();
  const panel = side.getByRole('tabpanel');
  const notes = panel.locator('.settingDesc > span');
  await expect(notes, 'at rest, before any press').toHaveText([
    'Round Pocket: Search limited to Max X/Y Travel', 'Rect Pocket: Search limited to Max X/Y Travel']);
  expect((await sentCmds()).filter(c => c.cmd === 'probe_run'), 'no job').toEqual([]);
  await expect(page.locator('.btnHint'), 'no hint either: nothing was pressed').toHaveCount(0);
  // sizes given: the notes go
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: { diameterHint: 25, xHintBP: 30, yHintBP: 20 } } } });
  await expect(notes).toHaveCount(0);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: { diameterHint: 25, xHintBP: 30, yHintBP: 0 } } } });
  await expect(notes).toHaveText(['Rect Pocket: Search limited to Max X/Y Travel']);
});
