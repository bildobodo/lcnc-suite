import { publishPlane } from './plane-publication';
import { test, expect } from './test';
import { ctl } from './ctl';
import { openPlane, openProvenPlane, adoptPlane, btn, guide, cmds, step } from './plane-guide';

const open = { state: 'unconfirmed', path: 'python', capability: 'untried', reason: 'Coordinate basis not confirmed',
  open_rows: [1, 2, 3, 4, 5, 6, 7, 8, 9], index_open: true, findings: {}, read: null };
async function proven(page: import("@playwright/test").Page) {
  await publishPlane(page, { op: 'status_delta', data: { wcs_prov_a: [null], wcs_prov_open: [false] }, envelope: { coord_basis: 'default' } });
}

test('K233: a program-proven ledger still reads the unpublished G54 provenance on Keep Zero', async ({ page }) => {
  await openPlane(page);
  await publishPlane(page, { op: 'status_delta', envelope: { coord_basis: 'default' } });
  await expect(btn(page, 'Keep Zero')).toBeEnabled();
  await expect(guide(page).getByRole('status')).toHaveText('G54 pose not read — read G54');
  expect(await cmds('coord_read')).toEqual([]);
  await ctl({ op: 'replyFor', cmd: 'coord_read', reply: { ok: true, confirmed: true } });
  await btn(page, 'Keep Zero').click();
  await expect.poll(() => cmds('coord_read')).toHaveLength(1);
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await proven(page);
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toBeVisible();
});

test('K233: the record answer explains a genuinely unknown G54 immediately', async ({ page }) => {
  await openPlane(page);
  await ctl({ op: 'replyFor', cmd: 'coord_read', reply: { ok: true, confirmed: true,
    record: 'G54: record not confirmed', record_rows: [1] } });
  await btn(page, 'Keep Zero').click();
  await expect(guide(page).getByRole('status')).toHaveText('G54 pose unknown — set it again with table at 0', { timeout: 1500 });
  await expect(btn(page, 'Keep Zero')).toBeDisabled();
  await expect(btn(page, 'Work Offsets')).toBeEnabled();
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
});

test('K233: a proven unknown record in the plane offers only navigation to Work Offsets', async ({ page }) => {
  await openProvenPlane(page);
  await adoptPlane(page, true);
  await publishPlane(page, { op: 'status_delta', envelope: { coord_basis: open } });
  await ctl({ op: 'replyFor', cmd: 'coord_read', reply: { ok: true, confirmed: true,
    record: 'G54: record not confirmed', record_rows: [1] } });
  await btn(page, 'Read G54').click();
  await expect(btn(page, 'Read G54')).toHaveCount(0);
  await expect(btn(page, 'Work Offsets')).toBeEnabled();
  await btn(page, 'Work Offsets').click();
  await expect(guide(page)).toHaveCount(0);
  expect(await cmds('set_wcs', 'clear_wcs', 'mdi')).toEqual([]);
});

test('K225: fresh Keep Zero reads on press, and only a later proof keeps it', async ({ page }, info) => {
  await openPlane(page);
  await expect(guide(page).getByRole('status')).toHaveText('Coordinate basis not confirmed');
  expect(await cmds('coord_read')).toEqual([]);
  await expect(btn(page, 'Keep Zero')).toBeEnabled();
  await ctl({ op: 'replyFor', cmd: 'coord_read', reply: 'silent' });
  await btn(page, 'Keep Zero').click();
  await expect.poll(() => cmds('coord_read')).toHaveLength(1);
  const sent = (await cmds('coord_read'))[0]!;
  await ctl({ op: 'raw', frame: { type: 'reply', cmd: 'coord_read', req_id: sent.req_id, ok: true, confirmed: true } });
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await proven(page);
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toBeVisible();
  await expect(btn(page, 'Define Plane')).toBeEnabled();
  await page.screenshot({ path: info.outputPath('keep-zero-read.png') });
  expect(await cmds('mdi', 'set_mode', 'twp_define_angles')).toEqual([]);
});

test('K225: a proven zero is a local choice without arm or any Read', async ({ page }) => {
  await openProvenPlane(page);
  await publishPlane(page, { op: 'status_delta', armed: false });
  await expect(btn(page, 'Keep Zero')).toBeEnabled();
  await btn(page, 'Keep Zero').click();
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toBeVisible();
  expect(await cmds('coord_read', 'mdi', 'set_mode')).toEqual([]);
});

test('K225: AUTO explains its closed Read, with no automatic mode change', async ({ page }, info) => {
  await openPlane(page);
  const data = (await ctl({ op: 'snapshot' })).snapshot.connect.status.data;
  await publishPlane(page, { op: 'status_delta', data: { task_mode: 2, enabled: true,
    permissions: { ...data.permissions, parameterRead: false },
    permission_reasons: { ...data.permission_reasons, parameterRead: 'Not readable in AUTO — switch to MDI first' } } });
  await expect(btn(page, 'Keep Zero')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toHaveText('Not readable in AUTO — switch to MDI first');
  await expect(guide(page)).not.toContainText('G30');
  await page.screenshot({ path: info.outputPath('auto-read-closed.png') });
  expect(await cmds('coord_read', 'set_mode', 'mdi')).toEqual([]);
});

test('K225: failed Read can retry; unavailable and detector paths offer no hopeless Read', async ({ page }) => {
  await openPlane(page);
  await ctl({ op: 'replyFor', cmd: 'coord_read', reply: { ok: false, confirmed: false, error: 'Full coordinate read failed — no reply' } });
  await btn(page, 'Keep Zero').click();
  await expect(guide(page).getByRole('status')).toHaveText('Full coordinate read failed — no reply');
  await publishPlane(page, { op: 'status_delta', envelope: { coord_basis: { ...open, capability: 'error', reason: 'Full coordinate read failed — read again in Offsets' } } });
  await expect(btn(page, 'Keep Zero')).toBeEnabled();
  for (const [path, capability, reason] of [
    ['python', 'unavailable', 'Full coordinate read unavailable — restart LinuxCNC'],
    ['detector', 'untried', 'Coordinates not confirmed — no full read here'],
    ['unknown', 'untried', 'Coordinate read unknown — restart LinuxCNC'],
  ]) {
    await publishPlane(page, { op: 'status_delta', envelope: { coord_basis: { ...open, path, capability, reason } } });
    await expect(btn(page, 'Keep Zero')).toBeDisabled();
    await expect(btn(page, 'Read G54')).toHaveCount(0);
    await expect(guide(page).getByRole('status')).toHaveText(reason!);
  }
});

test('K225: a later Read restores the existing plane proof without another definition', async ({ page }, info) => {
  await openProvenPlane(page);
  await adoptPlane(page, true);
  await publishPlane(page, { op: 'status_delta', envelope: { coord_basis: open } });
  await expect(btn(page, 'Read G54')).toBeEnabled();
  await expect(guide(page).getByRole('status')).toHaveText(open.reason);
  await page.screenshot({ path: info.outputPath('read-g54-in-plane.png') });
  await ctl({ op: 'replyFor', cmd: 'coord_read', reply: { ok: true, confirmed: true } });
  await btn(page, 'Read G54').click();
  await expect.poll(() => cmds('coord_read')).toHaveLength(1);
  await proven(page);
  await expect(step(page, 'Align').getByRole('img', { name: 'done', exact: true })).toBeVisible();
  expect(await cmds('twp_define_angles', 'twp_orient', 'mdi')).toEqual([]);
});
