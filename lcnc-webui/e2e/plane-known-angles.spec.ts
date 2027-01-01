import { publishPlane, sendPlanePublication, renderedPlanePublication, setPlanePlan, renderedPlanePlan, publishPlaneReply } from './plane-publication';
import { test, expect } from './test';
import { encode } from '@msgpack/msgpack';
import { ctl } from './ctl';
import { installHoldClock } from './holdClock';
import { fulfillPreview, publishFile, routeText } from './programFixture';
import { P, EXPECTED, PLAN, openProvenPlane, guide, btn, step, chosen, cmds, plane, adoptPlane, hold } from './plane-guide';
import { openLayout, PROFILES, settleLayout } from './layout-fixtures';
import { openTool, uprightPicture, cutterPicture, alignedPicture } from './plane-tool';

test('K215 H5: connection loss ends a silent plane command immediately', async ({ page }) => {
  await openProvenPlane(page); await btn(page, 'Keep Zero').click();
  await ctl({ op: 'replyFor', cmd: 'twp_define_angles', reply: 'silent' });
  await btn(page, 'Define Plane').click();
  await expect.poll(() => cmds('twp_define_angles')).toHaveLength(1);
  await expect(guide(page).getByRole('status')).toContainText('Waiting for machine read-back');
  await ctl({ op: 'shutdownClose' });
  await expect(guide(page).getByRole('status')).not.toContainText('Waiting for machine read-back', { timeout: 2_000 });
  await expect(guide(page).getByRole('status')).not.toContainText('Waiting for the plane command');
});

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080, touch: true },
  { name: 'portrait', width: 900, height: 1200, touch: true }]) for (const zoom of [1, 1.5])
  test(`K215 H5: three-axis WCS pixels match the pre-guide wrapper ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openLayout(page, PROFILES[0]!, viewport);
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    const wcs = page.locator('[data-strip="setup"] .wcsCol');
    await expect(wcs).toBeVisible();
    await page.mouse.move(0, 0);
    const current = await wcs.screenshot({ animations: 'disabled' });
    await wcs.evaluate(e => e.classList.remove('stack-tight'));
    const previous = await wcs.screenshot({ animations: 'disabled' });
    await info.attach('current.png', { body: current, contentType: 'image/png' });
    await info.attach('before-plane-guide.png', { body: previous, contentType: 'image/png' });
    expect(current.equals(previous)).toBe(true);
  });

test('K215 H1: refusal retries without flicker, changed fixture waits for the one in-flight request', async ({ page }) => {
  test.setTimeout(35_000);
  await openProvenPlane(page);
  const reason = 'Controller read failed';
  await setPlanePlan(page, { ok: false, error: reason });
  await adoptPlane(page);
  await expect(guide(page).getByRole('status')).toContainText(reason);
  expect((await cmds('twp_orient_plan')).length).toBe(1);
  await setPlanePlan(page, 'silent');
  await expect.poll(async () => (await cmds('twp_orient_plan')).length, { timeout: 8_000 }).toBe(2);
  await expect(guide(page).getByRole('status')).toContainText(reason);
  const pending = (await cmds('twp_orient_plan'))[1]!;
  await publishPlane(page, { op: 'status_delta', data: { g5x_index: 2 } });
  await expect(guide(page).getByRole('status')).toContainText('Select G54 first');
  expect((await cmds('twp_orient_plan')).length).toBe(2);
  await setPlanePlan(page, PLAN);
  await publishPlaneReply(page, { type: 'reply', cmd: 'twp_orient_plan', req_id: pending.req_id, ...PLAN });
  await expect.poll(async () => (await cmds('twp_orient_plan')).length).toBe(3);
  await publishPlane(page, { op: 'status_delta', data: { g5x_index: 1 } });
  await renderedPlanePlan(page);
  await expect(btn(page, 'Align Head')).toBeEnabled();
  expect((await cmds('twp_orient_plan')).length).toBe(4);
  await page.waitForTimeout(5_200);
  expect((await cmds('twp_orient_plan')).length).toBe(4);
  expect(await cmds('twp_orient', 'mdi')).toEqual([]);
});

test('K215 H1: closing the guide cancels a refused preview retry', async ({ page }) => {
  await openProvenPlane(page);
  await setPlanePlan(page, { ok: false, error: 'Controller read failed' });
  await adoptPlane(page);
  await expect(guide(page).getByRole('status')).toContainText('Controller read failed');
  await btn(page, '‹ Back').click();
  await page.waitForTimeout(5_200);
  expect((await cmds('twp_orient_plan')).length).toBe(1);
});

for (const [stamp, open, reason] of [
  [null, true, 'G54 pose not read — read G54'],
  [17, false, 'G54 was set tilted — set it again with table at 0'],
] as const) test(`K215 H2: Keep Zero explains ${reason}`, async ({ page }) => {
  await openProvenPlane(page);
  await publishPlane(page, { op: 'status_delta', data: { wcs_prov_a: [stamp], wcs_prov_open: [open] } });
  if (open) await expect(btn(page, 'Keep Zero')).toBeEnabled();
  else await expect(btn(page, 'Keep Zero')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toContainText(reason);
  await publishPlane(page, { op: 'status_delta', data: { wcs_prov_a: [0], wcs_prov_open: [false] } });
  await btn(page, 'Keep Zero').click();
  await expect(btn(page, 'Define Plane')).toBeEnabled();
  await publishPlane(page, { op: 'status_delta', data: { wcs_prov_a: [stamp], wcs_prov_open: [open] } });
  if (open) {
    await expect(btn(page, 'Define Plane')).toHaveCount(0);
    await expect(btn(page, 'Read G54')).toBeEnabled();
  } else await expect(btn(page, 'Define Plane')).toBeDisabled();
  await expect(guide(page).getByRole('status')).toContainText(reason);
  expect(await cmds('twp_define_angles', 'mdi')).toEqual([]);
});

test('K197 B1: entry pictures are distinct fixed examples, independent of live pose and tool', async ({ page }) => {
  await openProvenPlane(page, null);
  const cards = guide(page).locator('.methodCard');
  await expect(cards).toHaveCount(3);
  await expect(cards.nth(0).locator('.exampleAngle')).toHaveText('20°');
  await expect(cards.nth(0).locator('.toolGlyph')).toHaveCount(0);
  await expect(cards.nth(1).locator('.toolGlyph')).toHaveCount(1);
  await expect(cards.nth(1).locator('.ball')).toHaveCount(0);
  await expect(cards.nth(2).locator('.ball')).toHaveCount(1);
  await expect(cards.nth(2).locator('.exampleContact text')).toHaveText(['1', '2', '3']);
  for (const name of ['Known Angles', 'Current Head', 'Probe Face']) {
    await expect(cards.getByRole('button', { name, exact: true })).toHaveCount(1);
    await expect(cards.locator('svg text').filter({ hasText: name })).toHaveCount(0);
  }
  const pictures = () => cards.locator('svg').evaluateAll(es => es.map(e => e.innerHTML));
  const before = await pictures();
  await publishPlane(page, { op: 'status_delta', data: { rotary_abc: [17, 40, 100], tool_number: 0,
    work_pos: [1.111, 2.222, 3.333, 17, 40, 100] } });
  await expect(page.getByText('17.00°', { exact: true }).first()).toBeVisible();
  await expect.poll(pictures).toEqual(before);
  expect(await cards.nth(1).locator('svg').evaluate(svg => {
    const tool = svg.querySelector<SVGGElement>('.toolGlyph')!, zero = svg.querySelector<SVGCircleElement>('.zero')!;
    const tip = new DOMPoint(0, 116).matrixTransform(tool.getCTM()!);
    const at = new DOMPoint(zero.cx.baseVal.value, zero.cy.baseVal.value).matrixTransform(zero.getCTM()!);
    return Math.hypot(tip.x - at.x, tip.y - at.y);
  })).toBeLessThan(.01);
});

test('K197 F2: Power on refreshes a refused Align preview at the same pose', async ({ page }) => {
  await openProvenPlane(page);
  const data = (await ctl({ op: 'snapshot' })).snapshot.connect.status.data;
  await setPlanePlan(page, { ok: false, error: 'Machine is off' });
  await publishPlane(page, { op: 'status_delta', data: { enabled: false, is_enabled: false,
    permissions: { ...data.permissions, twpOrient: false }, permission_reasons: { ...data.permission_reasons, twpOrient: 'Machine is off' } } });
  await adoptPlane(page);
  await expect(guide(page).getByRole('status')).toContainText('Machine is off');
  await expect.poll(async () => (await cmds('twp_orient_plan')).length).toBe(1);
  await setPlanePlan(page, PLAN);
  await publishPlane(page, { op: 'status_delta', data: { enabled: true, is_enabled: true,
    permissions: data.permissions, permission_reasons: data.permission_reasons } });
  await renderedPlanePlan(page);
  await expect(btn(page, 'Align Head')).toBeEnabled();
  expect((await cmds('twp_orient_plan')).length).toBe(2);
  expect(await cmds('twp_orient', 'mdi')).toEqual([]);
});
test('K197 F2: a missing answer retries after five seconds, while Align stays open', async ({ page }) => {
  test.setTimeout(45_000);
  await openProvenPlane(page);
  await setPlanePlan(page, 'silent');
  await adoptPlane(page);
  await expect(guide(page).getByRole('status')).toContainText('Head target not read', { timeout: 15_000 });
  expect((await cmds('twp_orient_plan')).length).toBe(1);
  await setPlanePlan(page, PLAN);
  await renderedPlanePlan(page);
  await expect(btn(page, 'Align Head')).toBeEnabled({ timeout: 8_000 });
  expect((await cmds('twp_orient_plan')).length).toBe(2);
  expect(await cmds('twp_orient', 'mdi')).toEqual([]);
});
test('K197 F3: real Define read-back opens Align with a todo mark', async ({ page }) => {
  await openProvenPlane(page); await btn(page, 'Keep Zero').click();
  await ctl({ op: 'replyFor', cmd: 'twp_define_angles', reply: { ok: true, plane: P } });
  await btn(page, 'Define Plane').click();
  await expect.poll(() => cmds('twp_define_angles')).toHaveLength(1);
  await plane(page, false, { twp_pose_a: -1e9, twp_pose_b: -1e9, twp_pose_c: -1e9 });
  await expect(chosen(page)).toContainText('Align');
  await expect(step(page, 'Align').getByRole('img', { name: 'to do', exact: true })).toBeVisible();
});
test('K197 F3: a refused start keeps Align todo and shows the gateway reason', async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page); await adoptPlane(page);
  const error = 'Head target changed — check it again';
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: { ok: false, error } });
  await hold(page, 'Align Head');
  await expect(guide(page).getByRole('status')).toContainText(error);
  await expect(step(page, 'Align').getByRole('img', { name: 'to do', exact: true })).toBeVisible();
  expect(await cmds('mdi')).toEqual([]);
});
for (const [abc, reason] of [
  [[.1, 0, 0], 'Table turned — align the head again'],
  [[0, .1, 0], 'Head turned — align the head again'],
] as const) test(`K197 F4: ${reason}`, async ({ page }) => {
  await openProvenPlane(page); await adoptPlane(page, true);
  await publishPlane(page, { op: 'status_delta', data: { rotary_abc: abc, joint_commanded_pos: [0, 0, -20, ...abc] } });
  await expect(step(page, 'Align').getByRole('img', { name: 'needs attention', exact: true })).toBeVisible();
  await expect(guide(page).getByRole('status')).toContainText(reason);
});
test('K197 F5: the scrub Sim link closes the guide, including a repeated tab request', async ({ page }) => {
  const preview = Buffer.from(encode({ file: '/A.ngc', preview_schema: 11, feed: [[0, 0, 0], [10, 0, 0]],
    feed_lines: [2, 3], feed_seq: [2, 3], feed_tcum: new Uint8Array(new Float32Array([0, 5]).buffer) }));
  await page.route(/\/preview(\?|$)/, r => fulfillPreview(r, { contentType: 'application/octet-stream', body: preview }));
  await openProvenPlane(page);
  await routeText(page, '(tab navigation)\nG0 X0\nG1 X10 F100\nM2\n');
  await publishPlane(page, { op: 'status_delta', data: { active_file: '/A.ngc' } });
  await publishFile('/A.ngc', 901);
  const simLink = page.getByRole('button', { name: 'Open the Sim tab', exact: true });
  await expect(simLink).toBeVisible();
  for (let i = 0; i < 2; i++) {
    if (i) await page.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
    await expect(guide(page)).toBeVisible();
    await simLink.click();
    await expect(guide(page)).toBeHidden();
    await expect(page.locator('.simPanel')).toBeVisible();
  }
});

test('Known Angles: navigation is free; definition waits for complete later read-back', async ({ page }) => {
  await openProvenPlane(page);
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
  await openProvenPlane(page); await btn(page, 'Keep Zero').click();
  const tool = guide(page).locator('.guideBody .toolGlyph');
  await expect(tool.locator('.ball')).toBeVisible();
  await publishPlane(page, { op: 'status_delta', data: { tool_number: 5 } });
  await expect(tool).toHaveCount(1); await expect(tool.locator('.ball')).toHaveCount(0);
  for (const tool_number of [0, null]) {
    await publishPlane(page, { op: 'status_delta', data: { tool_number } }); await expect(tool).toHaveCount(0);
  }
  await publishPlane(page, { op: 'status_delta', data: { tool_number: 99 } }); await expect(tool.locator('.ball')).toBeVisible();
});
test('Align: a tap does nothing; a hold sends exactly the read target and plane', async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page); await adoptPlane(page);
  await renderedPlanePlan(page);
  await expect(btn(page, 'Align Head')).toBeEnabled();
  await expect(guide(page)).toContainText('0.00° → 30.00°');
  await btn(page, 'Align Head').click(); expect(await cmds('twp_orient')).toEqual([]);
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: { ok: true } });
  await hold(page, 'Align Head');
  await expect.poll(() => cmds('twp_orient')).toEqual([expect.objectContaining({ expected_plane: EXPECTED, expected_target: PLAN.target })]);
  await expect(step(page, 'Align').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await plane(page, true); await expect(step(page, 'Align').getByRole('img', { name: 'done', exact: true })).toBeVisible();
  expect(await cmds('mdi')).toEqual([]);
});
test('Align closes under G55–G58; free preview cannot open a disarmed action', async ({ page }) => {
  await openProvenPlane(page); await adoptPlane(page);
  for (const g5x_index of [2, 3, 4, 5]) {
    await publishPlane(page, { op: 'status_delta', data: { g5x_index } });
    await expect(btn(page, 'Align Head')).toBeDisabled();
    await expect(guide(page).getByRole('status')).toContainText('Select G54 first');
  }
  await publishPlane(page, { op: 'status_delta', armed: false, data: { g5x_index: 1, joint_commanded_pos: [0, 0, -20, 0, 1, 0] } });
  await expect(btn(page, 'Align Head')).toBeDisabled();
  await expect.poll(async () => (await cmds('twp_orient_plan')).length).toBeGreaterThanOrEqual(2);
  expect(await cmds('twp_orient', 'mdi')).toEqual([]);
});
test('a near-zero G54 stamp stays comparable; a tilted stored datum closes Align', async ({ page }) => {
  await openProvenPlane(page);
  await publishPlane(page, { op: 'status_delta', data: { wcs_prov_a: [.0005] } });
  await adoptPlane(page); await renderedPlanePlan(page);
  await expect(btn(page, 'Align Head')).toBeEnabled();
  await publishPlane(page, { op: 'status_delta', data: { wcs_prov_a: [.02] } });
  await expect(btn(page, 'Align Head')).toBeDisabled();
  expect(await cmds('twp_orient', 'mdi')).toEqual([]);
});
test('a preview closes through motion; a late old answer cannot reopen it', async ({ page }) => {
  await openProvenPlane(page); await adoptPlane(page);
  await renderedPlanePlan(page);
  await expect(btn(page, 'Align Head')).toBeEnabled();
  await setPlanePlan(page, 'silent');
  await publishPlane(page, { op: 'status_delta', data: { joint_commanded_pos: [0, 0, -20, 0, 10, 0] } });
  await expect.poll(async () => (await cmds('twp_orient_plan')).length).toBe(2);
  const old = (await cmds('twp_orient_plan'))[1]!;
  await expect(btn(page, 'Align Head')).toBeDisabled();
  await publishPlane(page, { op: 'status_delta', data: { inpos: false, current_vel: 1, joint_commanded_pos: [0, 0, -20, 0, 11, 0] } });
  await publishPlaneReply(page, { type: 'reply', cmd: 'twp_orient_plan', req_id: old.req_id, ...PLAN });
  await renderedPlanePlan(page, 'silent');
  await expect(btn(page, 'Align Head')).toBeDisabled();
  expect((await cmds('twp_orient_plan')).length).toBe(2);
  await setPlanePlan(page, { ...PLAN, target: { b: 40, c: 60 } });
  await publishPlane(page, { op: 'status_delta', data: { inpos: true, current_vel: 0 } });
  await renderedPlanePlan(page);
  await expect(btn(page, 'Align Head')).toBeEnabled();
  await expect(guide(page)).toContainText('0.00° → 40.00°');
});
test('Reader or Link changes revoke kept choices even while the view is closed', async ({ page }) => {
  await openProvenPlane(page); await btn(page, 'Keep Zero').click();
  await btn(page, '‹ Back').click();
  const changed = await sendPlanePublication({ op: 'status_delta', data: { plane_session: 'new-reader-or-link' } });
  await page.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  await renderedPlanePublication(page, changed);
  await expect(step(page, 'Zero').getByRole('img', { name: 'done', exact: true })).toHaveCount(0);
  await expect(chosen(page)).toContainText('Zero');
  await expect(guide(page)).toContainText('Measurement basis changed');
});
async function ownAlignReply(page: import('@playwright/test').Page) {
  const sent = (await cmds('twp_orient')).at(-1)!;
  await publishPlaneReply(page, { type: 'reply', cmd: 'twp_orient', req_id: sent.req_id, ok: true });
}
async function orientedAtPlan(page: import('@playwright/test').Page, extra: Record<string, unknown> = {}) {
  await plane(page, true, { rotary_abc: [0, PLAN.target.b, PLAN.target.c],
    joint_commanded_pos: [0, 0, 0, 0, PLAN.target.b, PLAN.target.c],
    twp_pose_a: 0, twp_pose_b: PLAN.target.b, twp_pose_c: PLAN.target.c, ...extra });
}
for (const [method, from, next] of [
  ['Known Angles', 'Align', 'Ready'], ['Current Head', 'Head', 'Ready'], ['Probe Face', 'Align', 'Zero'],
] as const) test(`A28.1: ${method} advances only after its own Align read-back and reopens completed`, async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page, null);
  await btn(page, method).click(); await adoptPlane(page);
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: 'silent' });
  await hold(page, 'Align Head'); await expect.poll(() => cmds('twp_orient')).toHaveLength(1);
  await ownAlignReply(page);
  await expect(chosen(page)).toContainText(from); // An ACK proves no status or navigation.
  await orientedAtPlan(page);
  await expect(chosen(page)).toContainText(next);
  await step(page, from).click();
  await expect(guide(page).locator('.guideHeading b')).toHaveText('Head aligned');
  await expect(guide(page).locator('[data-plane-motion]')).toHaveCount(0);
  await expect(btn(page, 'Align Head')).toHaveCount(0);
  await btn(page, 'Continue').click(); await expect(chosen(page)).toContainText(next);
  expect(await cmds('twp_orient', 'mdi')).toHaveLength(1);
});

test('A28.1: foreign completion does not change a step being read', async ({ page }) => {
  await openProvenPlane(page); await adoptPlane(page); await step(page, 'Angles').click();
  await orientedAtPlan(page); await expect(chosen(page)).toContainText('Angles');
  await step(page, 'Align').click();
  await expect(guide(page).locator('.guideHeading b')).toHaveText('Head aligned');
  expect(await cmds('twp_orient', 'mdi')).toEqual([]);
});

test('A28.1: leaving and reopening Align cancels its pending navigation', async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page); await adoptPlane(page);
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: 'silent' });
  await hold(page, 'Align Head'); await expect.poll(() => cmds('twp_orient')).toHaveLength(1);
  await step(page, 'Angles').click(); await step(page, 'Align').click();
  await ownAlignReply(page); await orientedAtPlan(page);
  await expect(chosen(page)).toContainText('Align');
  await expect(guide(page).locator('.guideHeading b')).toHaveText('Head aligned');
});

test('A28.1: the navigation ticket requires the planned head target and the same source', async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page); await adoptPlane(page);
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: 'silent' });
  await hold(page, 'Align Head'); await ownAlignReply(page);
  await plane(page, true); // A different, self-consistent orientation stamp is not this solve.
  await expect(chosen(page)).toContainText('Align');
  await orientedAtPlan(page, { plane_session: 'changed-reader' });
  await expect(chosen(page)).not.toContainText('Ready');
  expect(await cmds('twp_orient', 'mdi')).toHaveLength(1);
});

test('A28.1: the cutter realignment advances Tool to Ready after read-back', async ({ page }) => {
  await installHoldClock(page); await openTool(page);
  await uprightPicture(page); await cutterPicture(page); await btn(page, 'Use Current Cutter').click();
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: 'silent' });
  await hold(page, 'Align Head Again'); await expect.poll(() => cmds('twp_orient')).toHaveLength(1);
  await ownAlignReply(page); await expect(chosen(page)).toContainText('Tool');
  await alignedPicture(page); await expect(chosen(page)).toContainText('Ready');
  expect(await cmds('twp_orient', 'mdi')).toHaveLength(1);
});

test('A28.1: the own running read may suspend the coordinate proof without losing navigation', async ({ page }) => {
  await installHoldClock(page); await openProvenPlane(page); await adoptPlane(page);
  await ctl({ op: 'replyFor', cmd: 'twp_orient', reply: 'silent' });
  await hold(page, 'Align Head');
  await publishPlane(page, { op: 'status_delta', data: { interp_state: 2, inpos: false },
    envelope: { coord_basis: { state: 'unconfirmed', path: 'python', capability: 'ok', reason: 'Read running',
      open_rows: [1], index_open: false, findings: {}, read: null } } });
  await publishPlane(page, { op: 'status_delta', data: { interp_state: 1, inpos: true }, envelope: { coord_basis: 'default' } });
  await ownAlignReply(page); await expect(chosen(page)).toContainText('Align');
  await orientedAtPlan(page); await expect(chosen(page)).toContainText('Ready');
});

for (const viewport of [{ name: 'fullhd', width: 1920, height: 1080 }, { name: 'portrait', width: 900, height: 1200 }])
  for (const zoom of [1, 1.5]) test(`A28.1: completed Align picture ${viewport.name} ${zoom}`, async ({ page }, info) => {
    await openTool(page, { ...viewport, touch: true });
    await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
    await step(page, 'Align').click(); await settleLayout(page);
    await page.screenshot({ path: info.outputPath('aligned.png') });
    const bounds = await guide(page).evaluate(el => {
      const outer = el.getBoundingClientRect(), body = el.querySelector<HTMLElement>('.guideBody')!;
      return { scroll: body.scrollHeight - body.clientHeight, pinned: ['[aria-label="Plane steps"]', '.guideActions'].map(q => {
        const r = el.querySelector(q)!.getBoundingClientRect(); return { top: r.top - outer.top, bottom: r.bottom - outer.bottom };
      }) };
    });
    await info.attach('aligned-layout', { body: JSON.stringify(bounds), contentType: 'application/json' });
    for (const r of bounds.pinned) { expect.soft(r.top).toBeGreaterThanOrEqual(-1); expect.soft(r.bottom).toBeLessThanOrEqual(1); }
    if (zoom === 1) expect.soft(bounds.scroll).toBeLessThanOrEqual(1);
    await expect(guide(page).locator('.guideHeading b')).toHaveText('Head aligned');
  });
