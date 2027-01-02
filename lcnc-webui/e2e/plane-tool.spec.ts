import { test, expect } from './test';
import { ctl } from './ctl';
import { guide, btn, step, cmds, hold, openProvenPlane, adoptPlane } from './plane-guide';
import { publishPlane, renderedPlanePlan } from './plane-publication';
import { installHoldClock, onPageClock } from './holdClock';
import { openTool, uprightPicture, cutterPicture, measuredPicture, alignedPicture, TOOL_PLANE, TOOL_TARGET } from './plane-tool';
import { settleLayout } from './layout-fixtures';
import { TRAJ_MODE_TELEOP } from '../src/lcnc';

const drawnPlane = (page: import('@playwright/test').Page) => page.evaluate(() => window.__viewerDiag?.getPlane?.());
for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.N1: Align shows plane tilt and Ready names G59 ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true }); await uprightPicture(page); await cutterPicture(page);
    await btn(page, 'Use Current Cutter').click();
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    for (const name of ['Align', 'Tool'] as const) {
      await step(page, name).click(); await settleLayout(page);
      await page.screenshot({ path: info.outputPath(`tilt-${name.toLowerCase()}.png`) });
      const fields = guide(page).locator('.fields');
      expect.soft(await fields.textContent()).toContain('Tilt20.00°');
      if (await fields.getByText('Tilt', { exact: true }).count()) {
        const boxes = await fields.locator(':scope > div').evaluateAll(els => els.map(el => {
          const r = el.getBoundingClientRect(); return { y: r.y, bottom: r.bottom, x: r.x, right: r.right, overflow: el.scrollWidth-el.clientWidth };
        }));
        expect(boxes).toHaveLength(4);
        expect(new Set(boxes.map(b => b.y)).size).toBe(1);
        expect(boxes.every(b => b.overflow <= 1)).toBe(true);
        await fields.scrollIntoViewIfNeeded(); await settleLayout(page);
        await page.screenshot({ path: info.outputPath(`tilt-${name.toLowerCase()}-values.png`) });
      }
    }
    await alignedPicture(page); await btn(page, 'Finish').click(); await settleLayout(page);
    await page.screenshot({ path: info.outputPath('program-zero.png') });
    expect.soft(await guide(page).locator('.toolFields').textContent()).toContain('Program zero · G59');
    expect(await cmds('twp_upright', 'twp_orient', 'tool_measure', 'mdi')).toEqual([]);
  });

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) for (const theme of ['light', 'dark']) test(`A28.11: Align distinguishes head angles from plane tilt ${viewport.name} ${zoom} ${theme}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true }, theme); await uprightPicture(page); await cutterPicture(page);
    await btn(page, 'Use Current Cutter').click();
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    for (const name of ['Align', 'Tool'] as const) {
      await step(page, name).click();
      await guide(page).getByRole('button', { name: name === 'Align' ? 'Help: Align the Head' : 'Help: Change and Measure', exact: true }).click();
      await settleLayout(page); await page.screenshot({ path: info.outputPath(`angle-help-${name.toLowerCase()}.png`) });
      const help = guide(page).locator('.helpPopover:popover-open'), text = (await help.innerText()).trim();
      expect(text.length).toBeLessThanOrEqual(120);
      expect.soft(text).toBe('B/C head angles can differ from plane tilt. Hold starts Z up, then B/C. Release is not a stop; use Abort.');
    }
    expect(await cmds('twp_upright', 'twp_orient', 'tool_measure', 'mdi')).toEqual([]);
  });

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) for (const theme of ['light', 'dark']) test(`A28.10: Ready explains program datum and Clear plane ${viewport.name} ${zoom} ${theme}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true }, theme, { choose: null, spindle: 5 });
    await btn(page, 'Use Current Cutter').click(); await btn(page, 'Finish').click();
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await guide(page).getByRole('button', { name: 'Help: Plane Ready', exact: true }).click();
    await settleLayout(page); await page.screenshot({ path: info.outputPath('ready-help.png') });
    const help = guide(page).locator('.helpPopover:popover-open'), text = (await help.innerText()).trim();
    expect(text.length).toBeLessThanOrEqual(120);
    expect.soft(text).toBe('Use G59 in the program. Clear plane returns to Machine/G54 without moving the head or changing G54.');
    const r = (await help.boundingBox())!, size = page.viewportSize()!;
    expect(r.x).toBeGreaterThanOrEqual(0); expect(r.y).toBeGreaterThanOrEqual(0);
    expect(r.x+r.width).toBeLessThanOrEqual(size.width); expect(r.y+r.height).toBeLessThanOrEqual(size.height);
    expect(await cmds('twp_upright', 'twp_orient', 'tool_measure', 'mdi')).toEqual([]);
  });

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.9: Finish names the last action, Ready the step ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true }, 'light', { choose: null, spindle: 5 });
    await btn(page, 'Use Current Cutter').click();
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await settleLayout(page); await page.screenshot({ path: info.outputPath('finish.png') });
    const finish = btn(page, 'Finish');
    expect.soft(await finish.count()).toBe(1); expect.soft(await btn(page, 'Ready').count()).toBe(0);
    await expect(step(page, 'Ready')).toHaveCount(1);
    if (await finish.count()) { await finish.click(); await expect(step(page, 'Ready')).toHaveAttribute('aria-selected', 'true'); }
    expect(await cmds('twp_upright', 'twp_orient', 'tool_measure', 'mdi')).toEqual([]);
  });

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.6: Jog names its active plane frame ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true });
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await publishPlane(page, { op: 'status_delta', data: { motion_mode: 2, joints_beyond_limit: [] } });
    const note = page.locator('[data-strip="jog"] .choiceNote');
    await note.scrollIntoViewIfNeeded();
    await settleLayout(page); await page.screenshot({ path: info.outputPath('plane-jog.png') });
    await expect(note).toHaveText('XYZ follow the plane'); await expect(note).toHaveClass(/text-muted/);
    const strip = await page.locator('[data-strip="jog"]').boundingBox();
    await publishPlane(page, { op: 'status_delta', data: { motion_mode: null } });
    await expect(note).not.toHaveText('XYZ follow the plane');
    const unread = await page.locator('[data-strip="jog"]').boundingBox();
    expect(unread?.width).toBe(strip?.width); expect(unread?.height).toBe(strip?.height);
    expect(await cmds('jog', 'set_kins_mode', 'mdi')).toEqual([]);
  });

test('A28.6: next jog chooses TELEOP only with known homing and joint windows', async ({ page }) => {
  await openTool(page);
  const base = (await ctl({ op: 'snapshot' })).snapshot.connect.status.data;
  const note = page.locator('[data-strip="jog"] .choiceNote');
  for (const change of [{ motion_mode: null }, { motion_mode: 99 }, { homed: false }, { homed: null }, { homed: [] }, { homed: [1, 0] },
    { joints_beyond_limit: ['B'] }, { joints_beyond_limit: null }, { limit_state: null },
    { kins_type: null }, { kins_type: 0 }, { kins_type: 1 }, { twp_active: false }, { twp_active: null },
    { twp_defined: false }, { twp_defined: null }, { reader_fresh: false }, { rotary_abc: [.1, TOOL_TARGET.b, TOOL_TARGET.c] }]) {
    await publishPlane(page, { op: 'status_delta', data: { ...base, motion_mode: TRAJ_MODE_TELEOP, joints_beyond_limit: [], ...change } });
    await expect(note.filter({ hasText: /^XYZ follow the plane$/ }), JSON.stringify(change)).toHaveCount(0);
  }
  for (const motion_mode of [1, 2, TRAJ_MODE_TELEOP]) {
    await publishPlane(page, { op: 'status_delta', data: { ...base, motion_mode, joints_beyond_limit: [] } });
    await expect(note).toHaveText('XYZ follow the plane');
  }
  await expect(note).toHaveText('XYZ follow the plane'); await btn(page, '‹ Back').click();
  await expect(note).toHaveText('XYZ follow the plane');
  expect(await cmds('jog', 'set_kins_mode', 'mdi')).toEqual([]);
});

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.5: confirmed tool-change route ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true }); await uprightPicture(page);
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    for (const disablePrePos of [0, 1]) {
      await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { toolsetter: {
        touchX: 0, touchY: 0, touchZ: -300, fastFeed: 200, slowFeed: 50, traverseFeed: 500,
        maxZTravel: 180, retractDist: 2, spindleZeroHeight: 180, disablePrePos,
      } } } });
      await expect(btn(page, 'Change and Measure Cutter')).toBeEnabled();
      await settleLayout(page); await page.screenshot({ path: info.outputPath(`change-route-${disablePrePos}.png`) });
      expect.soft(await guide(page).locator('.guideActions > .text-muted').allTextContents()).toContain(disablePrePos
        ? 'Hold to raise Z, then move to the tool setter to change and measure.'
        : 'Hold to move to the change position, then to the tool setter.');
      const label = guide(page).locator('[data-plane-tool-scene] text').filter({ hasText: /^Tool setter$/ });
      expect.soft(await label.count()).toBe(1);
      if (await label.count()) {
        const place = await label.evaluate(el => {
          const r = el.getBoundingClientRect(), svg = el.closest('svg')!.getBoundingClientRect();
          return { left: r.left - svg.left, right: r.right - svg.right, bottom: r.bottom - svg.bottom,
            muted: !!el.closest('.inactive') };
        });
        expect(place.left).toBeGreaterThanOrEqual(-1); expect(place.right).toBeLessThanOrEqual(1);
        expect(place.bottom).toBeLessThanOrEqual(1); expect(place.muted).toBe(false);
      }
    }
    expect(await cmds('tool_measure', 'twp_upright', 'twp_orient', 'mdi')).toEqual([]);
  });

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.4: Upright starts tilted, lifts in machine Z, then rotates ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true });
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await settleLayout(page); await page.screenshot({ path: info.outputPath('upright-motion.png') });
    const words = 'Jog X/Y clear, then hold. Path not checked.';
    expect.soft(await guide(page).locator('.guideActions > .text-muted').allTextContents()).toContain(words);
    const motion = guide(page).locator('[data-plane-motion]');
    expect.soft(await motion.count()).toBe(1);
    if (await motion.count()) {
      const shapes = await motion.locator('svg').evaluate(svg => {
        const groups = [...svg.querySelectorAll<SVGGElement>(':scope > g')];
        const turns = groups.map(g => Number(g.getAttribute('transform')?.match(/rotate\(([-.\d]+)\)/)?.[1]));
        const lift = svg.querySelector('path.motion')!.getAttribute('d')!.match(/-?\d+(?:\.\d+)?/g)!.map(Number);
        return { turns, lift: lift.slice(0, 4), probeBalls: svg.querySelectorAll('.toolGlyph .ball').length };
      });
      expect(shapes.turns).toHaveLength(4); expect(Math.abs(shapes.turns[0]!)).toBeGreaterThan(5);
      expect(shapes.turns[1]).toBe(shapes.turns[0]); expect(shapes.turns[2]).toBe(shapes.turns[0]);
      expect(Math.abs(shapes.turns[3]!)).toBeLessThan(.0001);
      expect(shapes.lift[0]).toBe(shapes.lift[2]); expect(shapes.lift[3]!).toBeLessThan(shapes.lift[1]!);
      expect(shapes.probeBalls).toBe(4);
    }
    await uprightPicture(page); await cutterPicture(page); await btn(page, 'Use Current Cutter').click();
    expect.soft(await guide(page).locator('.guideActions > .text-muted').allTextContents()).toContain(words);
    await step(page, 'Align').click();
    expect.soft(await guide(page).locator('.guideActions > .text-muted').allTextContents()).toContain(words);
    expect(await cmds('twp_upright', 'twp_orient', 'mdi')).toEqual([]);
  });

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.2: upright status is quiet in viewer and Jog ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true });
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await uprightPicture(page); await settleLayout(page);
    await page.screenshot({ path: info.outputPath('upright.png') });
    await expect.poll(() => drawnPlane(page)).toMatchObject({ label: 'Plane · head upright', role: 'planeDefined', dashed: false, arrowStale: false });
    const note = page.locator('[data-strip="jog"] .choiceNote');
    await expect(note).toHaveText('Plane · head upright'); await expect(note).toHaveClass(/text-muted/);
    await expect(note).not.toHaveClass(/text-warn/);
    await btn(page, '‹ Back').click();
    await expect(guide(page)).toHaveCount(0); await expect(note).toHaveText('Plane · head upright');
    await expect.poll(() => drawnPlane(page)).toMatchObject({ label: 'Plane · head upright' });
    expect(await cmds('twp_upright', 'twp_orient', 'set_kins_mode', 'mdi')).toEqual([]);
  });

test('A28.2: changed or unread table, datum and head never inherit the quiet upright claim', async ({ page }) => {
  await openTool(page); await uprightPicture(page);
  const base = (await ctl({ op: 'snapshot' })).snapshot.connect.status.data;
  for (const data of [
    { rotary_abc: [.1, 0, 0] }, { rotary_abc: [0, .1, 0] }, { rotary_abc: [0, 0, .1] },
    { g5x_offset: [11, 20, -30, 0, 0, 0, 0, 0, 0], wcs_table: [{ ...base.wcs_table[0], x: 11 }] },
    { reader_fresh: false }, { wcs_prov_open: [true] }, { twp_pose_c: null }, { twp_active: true },
  ]) {
    await publishPlane(page, { op: 'status_delta', data: { ...base, ...data } });
    await expect.poll(() => drawnPlane(page)).not.toMatchObject({ label: 'Plane · head upright' });
    await expect(page.locator('[data-strip="jog"] .choiceNote')).not.toHaveText('Plane · head upright');
  }
  await publishPlane(page, { op: 'status_delta', data: base,
    envelope: { coord_basis: { state: 'unconfirmed', open_rows: [1], reason: 'Read G54' } } });
  await expect.poll(() => drawnPlane(page)).not.toMatchObject({ label: 'Plane · head upright' });
  expect(await cmds('twp_upright', 'twp_orient', 'set_kins_mode', 'mdi')).toEqual([]);
});

for (const spindle of [99, 0]) test(`K316: spindle T${spindle} nominates no cutter, upright remains available`, async ({ page }, info) => {
  await installHoldClock(page); await openTool(page, undefined, 'light', { choose: null, spindle });
  const select = guide(page).getByRole('combobox', { name: 'Next tool', exact: true });
  await expect(select).toHaveValue('');
  await expect(select.locator('option:checked')).toHaveText('Choose a cutter');
  await renderedPlanePlan(page);
  await expect(btn(page, 'Move Upright')).toBeEnabled();
  await ctl({ op: 'replyFor', cmd: 'twp_upright', reply: { ok: true } });
  await hold(page, 'Move Upright');
  await expect.poll(() => cmds('twp_upright')).toHaveLength(1);
  await uprightPicture(page);
  await expect(select).toHaveValue('');
  await expect(btn(page, 'Change and Measure Cutter')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toHaveText('Choose a cutter');
  expect(await cmds('tool_measure', 'mdi')).toEqual([]);
  await page.screenshot({ path: info.outputPath('choose-a-cutter.png') });
  await select.selectOption('5');
  await expect(btn(page, 'Change and Measure Cutter')).toBeEnabled();
});

test('K316: the cutter in the spindle is preselected, even when it is not the first table row', async ({ page }) => {
  await openTool(page, undefined, 'light', { choose: null, spindle: 5 });
  await expect(guide(page).getByRole('combobox', { name: 'Next tool', exact: true })).toHaveValue('5');
  await expect(btn(page, 'Use Current Cutter')).toBeEnabled();
  await expect(btn(page, 'Move Upright')).toHaveCount(0);
  expect(await cmds('twp_upright', 'tool_measure', 'mdi')).toEqual([]);
});

test('25D: Upright is a separate hold with the displayed target, never a page MDI chain', async ({ page }) => {
  await installHoldClock(page); await openTool(page); await renderedPlanePlan(page);
  await btn(page, 'Move Upright').click(); expect(await cmds('twp_upright')).toHaveLength(0);
  await ctl({ op: 'replyFor', cmd: 'twp_upright', reply: { ok: true } });
  await hold(page, 'Move Upright');
  await expect.poll(() => cmds('twp_upright')).toHaveLength(1);
  expect((await cmds('twp_upright'))[0]).toMatchObject({ expected_plane: { ...TOOL_PLANE, defined: true, active: true }, expected_target: { b: 0, c: 0 } });
  await uprightPicture(page);
  await expect(btn(page, 'Change and Measure Cutter')).toBeEnabled();
  expect(await cmds('mdi', 'tool_measure', 'twp_orient')).toEqual([]);
});

test('25D: already upright sends no upright command; full turns are zero and A away from zero refuses', async ({ page }) => {
  await openTool(page);
  await uprightPicture(page, { rotary_abc: [360, 360, -360], joint_commanded_pos: [0, 0, 0, 360, 360, -360] });
  await expect(btn(page, 'Move Upright')).toHaveCount(0);
  await expect(btn(page, 'Change and Measure Cutter')).toBeEnabled();
  await uprightPicture(page, { rotary_abc: [.1, 0, 0], joint_commanded_pos: [0, 0, 0, .1, 0, 0] });
  await expect(btn(page, 'Change and Measure Cutter')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toHaveText('Table must be at 0');
  expect(await cmds('twp_upright', 'tool_measure')).toEqual([]);
});

test('25D: tool start ACK cannot finish the step; later selected tool and length precede a separate Align hold', async ({ page }) => {
  await installHoldClock(page); await openTool(page); await uprightPicture(page);
  await ctl({ op: 'replyFor', cmd: 'tool_measure', reply: { ok: true } });
  await hold(page, 'Change and Measure Cutter');
  await expect.poll(() => cmds('tool_measure')).toHaveLength(1);
  expect((await cmds('tool_measure'))[0]).toMatchObject({ tool: 12 });
  await expect(step(page, 'Tool').locator('[data-mark]')).not.toHaveAttribute('data-mark', 'done');
  await cutterPicture(page, 5);
  await expect(btn(page, 'Align Head Again')).toHaveCount(0);
  await cutterPicture(page, 12, { gcodes: [490, 900] });
  await expect(btn(page, 'Align Head Again')).toHaveCount(0);
  await cutterPicture(page, 12, { interp_state: 2, inpos: false });
  await cutterPicture(page);
  await expect(btn(page, 'Align Head Again')).toBeEnabled();
  expect(await cmds('twp_orient')).toEqual([]);
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: { ok: true } });
  await hold(page, 'Align Head Again');
  await expect.poll(() => cmds('twp_orient')).toHaveLength(1);
  expect((await cmds('twp_orient'))[0]).toMatchObject({ expected_target: TOOL_TARGET });
  await alignedPicture(page);
  await expect(step(page, 'Tool').locator('[data-mark]')).toHaveAttribute('data-mark', 'done');
  await expect(step(page, 'Ready')).toHaveAttribute('aria-selected', 'true');
  await expect(guide(page).getByText('Kept', { exact: true })).toBeVisible();
  await expect(guide(page).getByText('T12 · Length applied', { exact: true })).toBeVisible();
  const count = (await cmds('twp_orient', 'tool_measure')).length;
  await btn(page, 'Open Program').click();
  expect(await cmds('cycle_start', 'auto_run', 'mdi')).toEqual([]);
  expect(await cmds('twp_orient', 'tool_measure')).toHaveLength(count);
});

test('A28.N2: the M600 leaves G54 unread; the measured cutter stands and Align Again follows without another press', async ({ page }, info) => {
  await installHoldClock(page); await openTool(page); await uprightPicture(page);
  await ctl({ op: 'replyFor', cmd: 'tool_measure', reply: { ok: true } });
  await hold(page, 'Change and Measure Cutter');
  await expect.poll(() => cmds('tool_measure')).toHaveLength(1);
  await measuredPicture(page);
  await expect(btn(page, 'Align Head Again')).toBeEnabled();
  await expect(btn(page, 'Read G54')).toHaveCount(0);
  await expect(guide(page).getByText('not confirmed')).toHaveCount(0);
  for (const name of ['Face', 'Zero', 'Tool', 'Ready'])
    await expect(step(page, name).locator('[data-mark]')).toHaveAttribute('data-mark', 'unknown');
  await expect.poll(() => drawnPlane(page)).toMatchObject({ label: 'Plane · G54 not read' });
  await expect(page.locator('[data-strip="jog"] .choiceNote')).toHaveText('Plane · G54 not read');
  await expect(page.locator('[data-strip="jog"] .choiceNote')).not.toHaveClass(/text-warn/);
  await page.screenshot({ path: info.outputPath('measured-unread.png') });
  expect(await cmds('coord_read', 'twp_orient', 'mdi')).toEqual([]);
  await renderedPlanePlan(page);
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: { ok: true } });
  await hold(page, 'Align Head Again');
  await expect.poll(() => cmds('twp_orient')).toHaveLength(1);
  expect((await cmds('twp_orient'))[0]).toMatchObject({ expected_target: TOOL_TARGET });
  await alignedPicture(page);
  await expect(step(page, 'Ready')).toHaveAttribute('aria-selected', 'true');
  for (const name of ['Face', 'Align', 'Zero', 'Tool', 'Ready'])
    await expect(step(page, name).locator('[data-mark]')).toHaveAttribute('data-mark', 'done');
  expect(await cmds('coord_read', 'mdi')).toEqual([]);
});

test('A28.N2: a G54 that changed during the M600 asks for the read and opens no movement', async ({ page }) => {
  await installHoldClock(page); await openTool(page); await uprightPicture(page);
  await ctl({ op: 'replyFor', cmd: 'tool_measure', reply: { ok: true } });
  await hold(page, 'Change and Measure Cutter');
  await expect.poll(() => cmds('tool_measure')).toHaveLength(1);
  await measuredPicture(page, 12, { g5x_offset: [11, 20, -30, 0, 0, 0, 0, 0, 0] });
  await expect(btn(page, 'Read G54')).toBeEnabled();
  await expect(btn(page, 'Align Head Again')).toHaveCount(0);
  await expect.poll(() => drawnPlane(page)).not.toMatchObject({ label: 'Plane · G54 not read' });
  expect(await cmds('coord_read', 'twp_orient', 'mdi')).toEqual([]);
});

for (const way of ['Known Angles', 'Current Head'] as const) test(`A28.N2: ${way} after an M600 from the Tools tab reads G54 once and goes on`, async ({ page }) => {
  await openProvenPlane(page, way);
  if (way === 'Known Angles') await btn(page, 'Keep Zero').click();
  await cutterPicture(page, 5); await adoptPlane(page, true);
  await expect(step(page, 'Ready').locator('[data-mark]')).toHaveAttribute('data-mark', 'done');
  await measuredPicture(page);
  await expect(step(page, 'Ready').locator('[data-mark]')).toHaveAttribute('data-mark', 'unknown');
  await ctl({ op: 'replyFor', cmd: 'coord_read', reply: { ok: true, confirmed: true } });
  await btn(page, 'Read G54').click();
  await expect.poll(() => cmds('coord_read')).toHaveLength(1);
  await publishPlane(page, { op: 'status_delta', data: {}, envelope: { coord_basis: 'default' } });
  await expect(step(page, 'Ready').locator('[data-mark]')).toHaveAttribute('data-mark', 'done');
  await expect(btn(page, 'Read G54')).toHaveCount(0);
  await expect(guide(page).getByText('not confirmed')).toHaveCount(0);
});

test('25D: current cutter is an explicit no-motion choice and Ready closes on lost length or freshness', async ({ page }) => {
  await openTool(page); await cutterPicture(page, 5);
  await btn(page, 'Use Current Cutter').click();
  await expect(btn(page, 'Finish')).toBeEnabled();
  await btn(page, 'Finish').click();
  expect(await cmds('twp_upright', 'tool_measure', 'twp_orient')).toEqual([]);
  await cutterPicture(page, 5, { gcodes: [490, 900] });
  await expect(step(page, 'Ready').locator('[data-mark]')).not.toHaveAttribute('data-mark', 'done');
  await cutterPicture(page, 5, { reader_fresh: false });
  await expect(step(page, 'Ready').locator('[data-mark]')).toHaveAttribute('data-mark', 'unknown');
});

test('K295: the selected measured cutter can be confirmed without upright, even while the head stays tilted', async ({ page }, info) => {
  await openTool(page); await cutterPicture(page);
  await expect(btn(page, 'Use Current Cutter')).toBeEnabled();
  await expect(btn(page, 'Move Upright')).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('matching-cutter.png') });
  await btn(page, 'Use Current Cutter').click();
  await expect(btn(page, 'Finish')).toBeEnabled();
  expect(await cmds('twp_upright', 'tool_measure', 'twp_orient')).toEqual([]);
});

test('25D: Reader change cancels the held upright target before it can fire', async ({ page }) => {
  await installHoldClock(page); await openTool(page); await renderedPlanePlan(page);
  const box = (await btn(page, 'Move Upright').boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await onPageClock(page, async () => {
    await page.mouse.down(); await page.clock.runFor(100);
    await publishPlane(page, { op: 'status_delta', data: { plane_session: 'another-reader' } }, true);
    await page.clock.runFor(700); await page.mouse.up();
  });
  expect(await cmds('twp_upright')).toEqual([]);
});

test('25D: Current Head with a known cutter needs no upright detour', async ({ page }) => {
  await openProvenPlane(page, 'Current Head'); await cutterPicture(page, 12); await adoptPlane(page, true);
  await expect(step(page, 'Ready').locator('[data-mark]')).toHaveAttribute('data-mark', 'done');
  expect(await cmds('twp_upright', 'tool_measure', 'twp_orient')).toEqual([]);
});
