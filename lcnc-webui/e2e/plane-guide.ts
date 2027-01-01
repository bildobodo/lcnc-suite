import { publishPlane, sendPlanePublication, renderedPlanePublication, setPlanePlan, currentPlanePlan, renderedPlanePlan } from './plane-publication';
import { expect, type Page } from './test';
import { ctl } from './ctl';
import { PROFILES, VIEWPORTS, openLayout, type LayoutViewport } from './layout-fixtures';
import { viewerBuilt } from './ctl';
import { holdMouse } from './holdClock';

export const P = { origin: [0, 0, 0], datum: [10, 20, -30], rotation: [[1, 0, 0], [0, 1, 0], [0, 0, 1]] };
export const EXPECTED = { ...P, defined: true, active: false };
export const PLAN = { ok: true, from: { b: 0, c: 0 }, target: { b: 30, c: -75 }, retract: true };
export const guide = (p: Page) => p.locator('[data-plane-guide]');
export const btn = (p: Page, name: string) => guide(p).getByRole('button', { name, exact: true });
export const step = (p: Page, name: string) => guide(p).getByRole('tablist', { name: 'Plane steps' }).getByRole('tab', { name: new RegExp(`${name}$`) });
export const chosen = (p: Page) => guide(p).getByRole('tablist', { name: 'Plane steps' }).locator('[aria-selected="true"]');
export const cmds = async (...names: string[]) => ((await ctl({ op: 'lastCmds' })).cmds as Record<string, unknown>[]).filter(c => names.includes(c.cmd as string));
export async function openPlane(p: Page, way: 'Known Angles' | 'Current Head' | null = 'Known Angles',
                                viewport: LayoutViewport = VIEWPORTS[0]!) {
  await openLayout(p, PROFILES[2]!, viewport);
  await viewerBuilt(p);
  await ctl({ op: 'setKins', kins: { ...PROFILES[2]!.kins, params: { nut_angle: 30 } } });
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: { probeTool: null } } } });
  const initial = await sendPlanePublication({ op: 'status_delta', data: { plane_session: 'published-source-1', reader_fresh: true,
    inpos: true, current_vel: 0, controller_error: false, twp_defined: false, twp_active: false,
    twp_plane: null, twp_datum: null, twp_pose_a: -1e9, twp_pose_b: -1e9, twp_pose_c: -1e9,
    joint_commanded_pos: [0, 0, -20, 0, 0, 0, ...Array(10).fill(0)], rotary_abc: [0, 0, 0], g5x_index: 1, kins_type: 0,
    g5x_offset: [...P.datum, 0, 0, 0, 0, 0, 0], g92_offset: Array(9).fill(0), rotation_xy: 0,
    wcs_table: [{ x: 10, y: 20, z: -30, a: 0, b: 0, c: 0, u: 0, v: 0, w: 0, r: 0 }],
    wcs_prov_a: Array(9).fill(null), wcs_prov_open: Array(9).fill(true), tool_number: 0, tool_table_z: null,
    tool_offset: Array(9).fill(0), gcodes: [490, 900],
  }, envelope_nulls: ['plane_points', 'plane_results'], envelope: { coord_basis: { state: 'unconfirmed', path: 'python',
    capability: 'untried', reason: 'Coordinate basis not confirmed', open_rows: [1, 2, 3, 4, 5, 6, 7, 8, 9],
    index_open: true, findings: {}, read: null } } });
  await setPlanePlan(p, PLAN);
  await p.locator('[data-strip="setup"]').getByRole('button', { name: 'Plane Setup', exact: true }).click();
  if (way) await btn(p, way).click();
  await expect(guide(p)).toBeVisible();
  await renderedPlanePublication(p, initial);
  await ctl({ op: 'clearCmds' });
}
/** Explicit prepared-machine fixture for layout and unrelated regressions.
 * Fresh-start / read tests use openPlane and publish their proof themselves. */
export async function openProvenPlane(p: Page, way: 'Known Angles' | 'Current Head' | null = 'Known Angles',
                                      viewport: LayoutViewport = VIEWPORTS[0]!) {
  await openPlane(p, way, viewport);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { probe: { probeTool: 99 } } } });
  await publishPlane(p, { op: 'status_delta', data: { wcs_prov_a: [null], wcs_prov_open: [false], tool_number: 99, tool_table_z: 50,
    tool_offset: [0, 0, 50, 0, 0, 0, 0, 0, 0], gcodes: [430, 900] }, envelope: { coord_basis: 'default' } });
}
export async function plane(p: Page, active = false, over: Record<string, unknown> = {}) {
  await publishPlane(p, { op: 'status_delta', data: { twp_defined: true, twp_active: active,
    twp_plane: [...P.datum, 0, 0, 1, 1, 0, 0], twp_datum: P.datum,
    twp_pose_a: active ? 0 : -1e9, twp_pose_b: active ? 0 : -1e9, twp_pose_c: active ? 0 : -1e9,
    g5x_index: active ? 6 : 1, kins_type: active ? 2 : 0, ...over } });
  await expect(p.locator('[data-strip="setup"]').getByRole('button', { name: 'Clear plane', exact: true })).toBeAttached();
}
export async function adoptPlane(p: Page, active = false) {
  await plane(p, active);
  await btn(p, 'Use Existing Plane').click();
  await currentPlanePlan(p);
}
export async function hold(p: Page, name: string) {
  if (name === 'Align Head') await renderedPlanePlan(p);
  const b = btn(p, name); await expect(b).toBeEnabled();
  const at = (await b.boundingBox())!; await p.mouse.move(at.x + at.width / 2, at.y + at.height / 2);
  await holdMouse(p, 700);
}
