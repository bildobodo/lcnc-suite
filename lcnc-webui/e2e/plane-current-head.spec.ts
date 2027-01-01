import { publishPlane } from './plane-publication';
import { test, expect } from './test';
import { ctl, MOCK } from './ctl';
import { installHoldClock } from './holdClock';
import { P, openProvenPlane, guide, btn, step, chosen, cmds, plane, adoptPlane, hold } from './plane-guide';

test('K197 B2: replacing Current Head offers the existing held, ready-gated Clear plane', async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page, 'Current Head'); await plane(page);
  await btn(page, 'Define Another Plane').click();
  await expect(guide(page).getByRole('status')).toContainText('Clear the existing plane first');
  await expect(btn(page, 'Capture Plane')).toBeDisabled();
  const data = (await ctl({ op: 'snapshot' })).snapshot.connect.status.data;
  await publishPlane(page, { op: 'status_delta', data: { permissions: { ...data.permissions, ready: false } } });
  await expect(btn(page, 'Clear plane')).toBeDisabled();
  await publishPlane(page, { op: 'status_delta', data: { permissions: data.permissions } });
  await btn(page, 'Clear plane').click(); expect(await cmds('mdi')).toEqual([]);
  await hold(page, 'Clear plane');
  await expect.poll(() => cmds('mdi')).toEqual([expect.objectContaining({ cmd: 'mdi', text: 'G69' })]);
  // An ack is not read-back: capture stays closed until the plane is gone.
  await expect(btn(page, 'Capture Plane')).toBeDisabled();
  await publishPlane(page, { op: 'status_delta', data: { twp_defined: false, twp_active: false, twp_plane: null, twp_datum: null } });
  await expect(btn(page, 'Capture Plane')).toBeEnabled();
  await expect(btn(page, 'Clear plane')).toHaveCount(0);
  expect(await cmds('twp_capture')).toEqual([]);
});

test('Current Head captures without moving and waits for the actual plane', async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page, 'Current Head');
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
  await openProvenPlane(page, 'Current Head'); await adoptPlane(page, true);
  await publishPlane(page, { op: 'status_delta', data: { kins_type: 0, twp_active: true } });
  await step(page, 'Head').click();
  await expect(step(page, 'Head').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await expect(btn(page, 'Align Head')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toContainText('Select G54 first');
  await expect(page.locator('.bannerAbortSlot').getByRole('button')).toBeEnabled();
});
test('a failed capture shows the collection reason, keeps the step open, and sends no reset', async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page, 'Current Head');
  await publishPlane(page, { op: 'status_delta', envelope: { plane_points: { valid: false, applied: false, invalid_reason: 'Measurement basis changed — start a new collection' } } });
  await ctl({ op: 'replyFor', cmd: 'twp_capture', reply: { ok: false, error: 'Plane command failed' } });
  await hold(page, 'Capture Plane');
  await expect(guide(page)).toContainText('Measurement basis changed — start a new collection');
  await expect(step(page, 'Head').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  expect(await cmds('twp_results_reset', 'mdi')).toEqual([]);
});
test('saved recovery reaches a second page and reload; only the gateway verdict enables Restore', async ({ page, context }) => {
  await openProvenPlane(page, 'Current Head');
  const results = { valid: false, applied: false, invalid_reason: 'Commit stopped', old_definition: P,
    recovery: { restore_id: 'saved-1', possible: true, reason: null as string | null } };
  await publishPlane(page, { op: 'status_delta', envelope: { plane_results: results } });
  await expect(btn(page, 'Restore Plane')).toBeEnabled();
  await expect(guide(page).getByRole('img', { name: 'Saved plane · not active', exact: true })).toBeVisible();
  const second = await context.newPage();
  // A second page may reuse the context's font without another response
  // event (Firefox). Its usable setup action is the page-ready barrier.
  await second.goto(MOCK);
  await second.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await expect(btn(second, 'Restore Plane')).toBeEnabled();
  // gw_local._restore_refusal: Reader/Link share _LOCAL_BASIS; pose and
  // an unconfirmed G54 have their own exact gateway text.
  for (const reason of ['Measurement basis changed — start new results', 'G54 not confirmed — check the work offset',
    'Position changed — review before restoring the plane']) {
    await publishPlane([page, second], { op: 'status_delta', envelope: { plane_results: { ...results, recovery: { ...results.recovery, possible: false, reason } } } });
    for (const p of [page, second]) { await expect(btn(p, 'Restore Plane')).toBeDisabled(); await expect(guide(p)).toContainText(reason); }
  }
  await second.reload();
  await second.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await expect(btn(second, 'Restore Plane')).toBeDisabled();
  await expect(guide(second)).toContainText('Position changed — review before restoring the plane');
  await publishPlane([page, second], { op: 'status_delta', envelope: { plane_results: { recovery: null, valid: false, applied: false, invalid_reason: null } } });
  await expect(btn(second, 'Restore Plane')).toHaveCount(0);
  expect(await cmds('twp_restore_plane', 'twp_results_reset', 'mdi')).toEqual([]);
  await second.close();
});
