import { test, expect } from './test';
import { ctl, MOCK, loaded } from './ctl';
import { installHoldClock } from './holdClock';
import { P, openPlane, guide, btn, step, chosen, cmds, plane, adoptPlane, hold } from './plane-guide';

test('Current Head captures without moving and waits for the actual plane', async ({ page }) => {
  await installHoldClock(page); await openPlane(page, 'Current Head');
  await ctl({ op: 'replyFor', cmd: 'twp_capture', reply: { ok: true, plane: P } });
  await btn(page, 'Capture Plane').click(); expect(await cmds('twp_capture')).toEqual([]);
  await hold(page, 'Capture Plane');
  await expect.poll(() => cmds('twp_capture')).toEqual([expect.objectContaining({ cmd: 'twp_capture' })]);
  await expect(step(page, 'Head').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await plane(page, true);
  await expect(step(page, 'Head').getByRole('img', { name: 'done', exact: true })).toBeVisible();
  await expect(chosen(page)).toContainText('Ready');
  expect(await cmds('mdi', 'twp_orient')).toEqual([]);
});
test('an abort with identity kinematics and the plane still active is not complete', async ({ page }) => {
  await openPlane(page, 'Current Head'); await adoptPlane(page, true);
  await ctl({ op: 'status_delta', data: { kins_type: 0, twp_active: true } });
  await step(page, 'Head').click();
  await expect(step(page, 'Head').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await expect(btn(page, 'Align Head')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toContainText('Select G54 first');
  await expect(page.locator('.bannerAbortSlot').getByRole('button')).toBeEnabled();
});
test('a failed capture shows the collection reason, keeps the step open, and sends no reset', async ({ page }) => {
  await installHoldClock(page); await openPlane(page, 'Current Head');
  await ctl({ op: 'status_delta', envelope: { plane_points: { valid: false, applied: false, invalid_reason: 'Table moved — start again' } } });
  await ctl({ op: 'replyFor', cmd: 'twp_capture', reply: { ok: false, error: 'Plane command failed' } });
  await hold(page, 'Capture Plane');
  await expect(guide(page)).toContainText('Table moved — start again');
  await expect(step(page, 'Head').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  expect(await cmds('twp_results_reset', 'mdi')).toEqual([]);
});
test('saved recovery reaches a second page and reload; only the gateway verdict enables Restore', async ({ page, context }) => {
  await openPlane(page, 'Current Head');
  const results = { valid: false, applied: false, invalid_reason: 'Commit stopped', old_definition: P,
    recovery: { restore_id: 'saved-1', possible: true, reason: null as string | null } };
  await ctl({ op: 'status_delta', envelope: { plane_results: results } });
  await expect(btn(page, 'Restore Plane')).toBeEnabled();
  await expect(guide(page).getByRole('img', { name: 'Saved plane · not active', exact: true })).toBeVisible();
  const second = await context.newPage();
  await loaded(second, () => second.goto(MOCK));
  await second.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await expect(btn(second, 'Restore Plane')).toBeEnabled();
  for (const reason of ['Reader changed — review the plane', 'Link changed — review the plane', 'Position changed — review the plane']) {
    await ctl({ op: 'status_delta', envelope: { plane_results: { ...results, recovery: { ...results.recovery, possible: false, reason } } } });
    for (const p of [page, second]) { await expect(btn(p, 'Restore Plane')).toBeDisabled(); await expect(guide(p)).toContainText(reason); }
  }
  await loaded(second, () => second.reload());
  await second.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await expect(btn(second, 'Restore Plane')).toBeDisabled();
  await expect(guide(second)).toContainText('Position changed — review the plane');
  await ctl({ op: 'status_delta', envelope: { plane_results: { recovery: null, valid: false, applied: false, invalid_reason: null } } });
  await expect(btn(second, 'Restore Plane')).toHaveCount(0);
  expect(await cmds('twp_restore_plane', 'twp_results_reset', 'mdi')).toEqual([]);
  await second.close();
});
