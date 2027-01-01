import { test, expect } from './test';
import { ctl } from './ctl';
import { installHoldClock } from './holdClock';
import { P, EXPECTED, PLAN, openPlane, guide, btn, step, chosen, cmds, plane, adoptPlane, hold } from './plane-guide';

test('Known Angles: navigation is free; definition waits for complete later read-back', async ({ page }) => {
  await openPlane(page);
  await expect(chosen(page)).toContainText('Zero');
  await btn(page, 'Keep Zero').click(); await expect(chosen(page)).toContainText('Angles');
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toBeVisible();
  await ctl({ op: 'replyFor', cmd: 'twp_define_angles', reply: { ok: true, plane: P } });
  await btn(page, 'Define Plane').click();
  await expect.poll(() => cmds('twp_define_angles')).toEqual([expect.objectContaining({ angles: [0, 0, 0], origin: [0, 0, 0], convention: 'rotated' })]);
  await expect(step(page, 'Angles').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await plane(page, false, { twp_plane: [10, 20, -30, 0, 0, 0, 0, 0, 0] });
  await expect(step(page, 'Angles').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await plane(page);
  await expect(chosen(page)).toContainText('Align');
  await expect(step(page, 'Angles').getByRole('img', { name: 'done', exact: true })).toBeVisible();
  expect(await cmds('mdi', 'twp_orient', 'twp_results_reset')).toEqual([]);
});
test('Known Angles draws the actual spindle tool; unknown or empty means no glyph', async ({ page }) => {
  await openPlane(page); await btn(page, 'Keep Zero').click();
  const tool = guide(page).locator('.guideBody .toolGlyph');
  await expect(tool.locator('.ball')).toBeVisible();
  await ctl({ op: 'status_delta', data: { tool_number: 5 } });
  await expect(tool).toHaveCount(1); await expect(tool.locator('.ball')).toHaveCount(0);
  for (const tool_number of [0, null]) {
    await ctl({ op: 'status_delta', data: { tool_number } }); await expect(tool).toHaveCount(0);
  }
  await ctl({ op: 'status_delta', data: { tool_number: 99 } }); await expect(tool.locator('.ball')).toBeVisible();
});
test('Align: a tap does nothing; a hold sends exactly the read target and plane', async ({ page }) => {
  await installHoldClock(page); await openPlane(page); await adoptPlane(page);
  await expect(btn(page, 'Align Head')).toBeEnabled();
  await expect(guide(page)).toContainText('0.000 → 30.000');
  await btn(page, 'Align Head').click(); expect(await cmds('twp_orient')).toEqual([]);
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: { ok: true } });
  await hold(page, 'Align Head');
  await expect.poll(() => cmds('twp_orient')).toEqual([expect.objectContaining({ expected_plane: EXPECTED, expected_target: PLAN.target })]);
  await expect(step(page, 'Align').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await plane(page, true); await expect(step(page, 'Align').getByRole('img', { name: 'done', exact: true })).toBeVisible();
  expect(await cmds('mdi')).toEqual([]);
});
test('Align closes under G55–G58; free preview cannot open a disarmed action', async ({ page }) => {
  await openPlane(page); await adoptPlane(page);
  for (const g5x_index of [2, 3, 4, 5]) {
    await ctl({ op: 'status_delta', data: { g5x_index } });
    await expect(btn(page, 'Align Head')).toBeDisabled();
    await expect(guide(page).getByRole('status')).toContainText('Select G54 first');
  }
  await ctl({ op: 'status_delta', armed: false, data: { g5x_index: 1, joint_commanded_pos: [0, 0, -20, 0, 1, 0] } });
  await expect(btn(page, 'Align Head')).toBeDisabled();
  await expect.poll(async () => (await cmds('twp_orient_plan')).length).toBeGreaterThanOrEqual(2);
  expect(await cmds('twp_orient', 'mdi')).toEqual([]);
});
test('a near-zero G54 stamp stays comparable; a tilted stored datum closes Align', async ({ page }) => {
  await openPlane(page);
  await ctl({ op: 'status_delta', data: { wcs_prov_a: [.0005] } });
  await adoptPlane(page); await expect(btn(page, 'Align Head')).toBeEnabled();
  await ctl({ op: 'status_delta', data: { wcs_prov_a: [.02] } });
  await expect(btn(page, 'Align Head')).toBeDisabled();
  expect(await cmds('twp_orient', 'mdi')).toEqual([]);
});
test('a preview closes through motion; a late old answer cannot reopen it', async ({ page }) => {
  await openPlane(page); await adoptPlane(page);
  await expect(btn(page, 'Align Head')).toBeEnabled();
  await ctl({ op: 'replyFor', cmd: 'twp_orient_plan', reply: 'silent' });
  await ctl({ op: 'status_delta', data: { joint_commanded_pos: [0, 0, -20, 0, 10, 0] } });
  await expect.poll(async () => (await cmds('twp_orient_plan')).length).toBe(2);
  const old = (await cmds('twp_orient_plan'))[1]!;
  await expect(btn(page, 'Align Head')).toBeDisabled();
  await ctl({ op: 'status_delta', data: { inpos: false, current_vel: 1, joint_commanded_pos: [0, 0, -20, 0, 11, 0] } });
  await ctl({ op: 'raw', frame: { type: 'reply', cmd: 'twp_orient_plan', req_id: old.req_id, ...PLAN } });
  await expect(btn(page, 'Align Head')).toBeDisabled();
  expect((await cmds('twp_orient_plan')).length).toBe(2);
  await ctl({ op: 'replyFor', cmd: 'twp_orient_plan', reply: { ...PLAN, target: { b: 40, c: 60 } } });
  await ctl({ op: 'status_delta', data: { inpos: true, current_vel: 0 } });
  await expect(btn(page, 'Align Head')).toBeEnabled();
  await expect(guide(page)).toContainText('0.000 → 40.000');
});
test('Reader or Link changes revoke kept choices even while the view is closed', async ({ page }) => {
  await openPlane(page); await btn(page, 'Keep Zero').click();
  await btn(page, '‹ Back').click();
  await ctl({ op: 'status_delta', data: { plane_session: 'new-reader-or-link' } });
  await page.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await expect(chosen(page)).toContainText('Zero');
  await expect(guide(page)).toContainText('Measurement basis changed');
});
