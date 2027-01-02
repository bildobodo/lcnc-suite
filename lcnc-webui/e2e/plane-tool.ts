import { expect, type Page } from './test';
import { ctl, publishToolTable } from './ctl';
import { P, openProvenPlane, guide, btn, step, plane } from './plane-guide';
import { publishPlane, setPlanePlan } from './plane-publication';
import { PROBE_SETTINGS } from './plane-probe-input';
import type { LayoutViewport } from './layout-fixtures';

export const TOOL_PLANE = { ...P, origin: [0, 0, 35], rotation: [[1, 0, 0], [0, .9396926207859084, -.3420201433256687], [0, .3420201433256687, .9396926207859084]] };
export const TOOL_TARGET = { b: -40.64407403301229, c: 107.7826690792379 };
export const UPRIGHT_PLAN = { ok: true, from: TOOL_TARGET, target: { b: 0, c: 0 }, retract: true };
export const ALIGN_PLAN = { ok: true, from: { b: 0, c: 0 }, target: TOOL_TARGET, retract: true };
export async function openTool(page: Page, viewport?: LayoutViewport, theme = 'light', setup: { choose?: number | null; spindle?: number } = {}) {
  await openProvenPlane(page, null, viewport);
  await ctl({ op: 'raw', frame: { type: 'settings_init', settings: { display: { theme }, probe: PROBE_SETTINGS,
    toolsetter: { touchX: 0, touchY: 0, touchZ: -300, fastFeed: 200, slowFeed: 50, traverseFeed: 500,
      maxZTravel: 180, retractDist: 2, spindleZeroHeight: 180 } } } });
  await publishToolTable([{ T: 12, P: 12, Z: 50, D: 6, type: 'endmill', description: 'Cutter' },
    { T: 5, P: 5, Z: 50, D: 10, type: 'endmill', description: 'Other cutter' },
    { T: 99, P: 99, Z: 50, D: 4, type: 'probe', description: 'Probe' }]);
  await setPlanePlan(page, UPRIGHT_PLAN, 'twp_upright_plan');
  await setPlanePlan(page, ALIGN_PLAN);
  await btn(page, 'Probe Face').click();
  await plane(page, true, { twp_plane: [10, 20, 5, 0, -.3420201433256687, .9396926207859084, 1, 0, 0],
    rotary_abc: [0, TOOL_TARGET.b, TOOL_TARGET.c], joint_commanded_pos: [0, 0, -20, 0, TOOL_TARGET.b, TOOL_TARGET.c],
    twp_pose_a: 0, twp_pose_b: TOOL_TARGET.b, twp_pose_c: TOOL_TARGET.c, tool_number: setup.spindle ?? 99 });
  await btn(page, 'Use Existing Plane').click();
  await guide(page).getByLabel('Keep Existing Z', { exact: true }).check();
  await guide(page).getByLabel('Keep Existing XY + Direction', { exact: true }).check();
  await btn(page, 'Keep Plane Zero').click();
  await step(page, 'Tool').click();
  await expect(step(page, 'Tool')).toHaveAttribute('aria-selected', 'true');
  const select = guide(page).getByRole('combobox', { name: 'Next tool', exact: true });
  await expect(select.locator('option[value="12"]')).toBeAttached();
  // The operator chooses the job's cutter. Tests of the initial choice leave
  // this untouched; a probe must never nominate the table's first cutter.
  const choice = setup.choose === undefined ? 12 : setup.choose;
  if (choice !== null) { await select.selectOption(String(choice)); await expect(select).toHaveValue(String(choice)); }
}
export async function uprightPicture(page: Page, over: Record<string, unknown> = {}) {
  await publishPlane(page, { op: 'status_delta', data: { kins_type: 0, g5x_index: 1, twp_active: false,
    rotary_abc: [0, 0, 0], joint_commanded_pos: [0, 0, 0, 0, 0, 0], ...over } });
}
export async function cutterPicture(page: Page, tool = 12, over: Record<string, unknown> = {}) {
  await publishPlane(page, { op: 'status_delta', data: { tool_number: tool, tool_table_z: 50,
    tool_offset: [0, 0, 50, 0, 0, 0, 0, 0, 0], gcodes: [430, 900], interp_state: 1, inpos: true, current_vel: 0, ...over } });
}
/** What an M600 leaves: every coordinate row open, nothing contradicted. */
export const ROWS_OPEN = { coord_basis: { state: 'unconfirmed', path: 'python', capability: 'ok', reason: 'Coordinate basis not confirmed',
  findings: {}, open_rows: [1, 2, 3, 4, 5, 6, 7, 8, 9], index_open: true, read: null } };
export async function measuredPicture(page: Page, tool = 12, over: Record<string, unknown> = {}) {
  await publishPlane(page, { op: 'status_delta', data: { interp_state: 2, inpos: false }, envelope: ROWS_OPEN });
  await publishPlane(page, { op: 'status_delta', data: { tool_number: tool, tool_table_z: 50,
    tool_offset: [0, 0, 50, 0, 0, 0, 0, 0, 0], gcodes: [430, 900], interp_state: 1, inpos: true, current_vel: 0, ...over }, envelope: ROWS_OPEN });
}
export async function alignedPicture(page: Page) {
  await publishPlane(page, { op: 'status_delta', data: { kins_type: 2, g5x_index: 6, twp_active: true,
    rotary_abc: [0, TOOL_TARGET.b, TOOL_TARGET.c], joint_commanded_pos: [0, 0, 0, 0, TOOL_TARGET.b, TOOL_TARGET.c],
    twp_pose_a: 0, twp_pose_b: TOOL_TARGET.b, twp_pose_c: TOOL_TARGET.c }, envelope: { coord_basis: 'default' } });
}
