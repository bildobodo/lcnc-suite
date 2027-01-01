import { describe, expect, it } from "vitest";
import { INTERP_IDLE } from "./lcnc";
import { planeDatumWhy, planeReadAvailable, planeExpectation, planePlanKey, planeStatusOf, planeHeadUpright, readPlane, type PlaneStatusContext } from "./planeGuideStatus";
import { newPlaneGuide, planeGuideView } from "./planeGuide";

const P = { origin: [4, 6, 8], datum: [10, 20, 30], rotation: [[1, 0, 0], [0, 1, 0], [0, 0, 1]] };
const context: PlaneStatusContext = { publication: 9, session: 'ws-1', fresh: true, probeTool: 99, motionWhy: null };
function wire() {
  return { data: { plane_session: 'opaque-session', twp_defined: true, twp_active: true,
    twp_plane: [14, 26, 38, 0, 0, 1, 1, 0, 0], twp_datum: [10, 20, 30],
    twp_pose_a: 0, twp_pose_b: 0, twp_pose_c: 0, rotary_abc: [0, 0, 0],
    joint_commanded_pos: [0, 0, -10, 0, 0, 0], kins_type: 2, g5x_index: 6,
    g5x_offset: [99, 98, 97, 0, 0, 0, 0, 0, 0], rotation_xy: 0,
    wcs_table: [{ x: 10, y: 20, z: 30, a: 0, b: 0, c: 0, u: 0, v: 0, w: 0, r: 0 }],
    wcs_prov_open: [false], wcs_prov_a: [null], interp_state: INTERP_IDLE, inpos: true, current_vel: 0,
    controller_error: false, reader_fresh: true, tool_number: 5, tool_table_z: 50,
    tool_offset: [0, 0, 50, 0, 0, 0, 0, 0, 0], gcodes: [430, 900] },
    coord_basis: { state: 'confirmed', open_rows: [] }, plane_points: null, plane_results: null };
}
const state = (raw: unknown) => planeStatusOf(raw, context);
describe('A28.2: upright is a positive status-only display fact', () => {
  const upright = () => ({ ...wire(), data: { ...wire().data, twp_active: false, kins_type: 0,
    twp_pose_b: -40, twp_pose_c: 108 } });
  it('accepts upright full turns and an unchanged nonzero table pose', () => {
    const w = upright();
    expect(planeHeadUpright(w, true)).toBe(true);
    for (const a of [0, 17, 360]) {
      w.data.twp_pose_a = a; w.data.rotary_abc = [a + .0005, 360, -720];
      expect(planeHeadUpright(w, true)).toBe(true);
    }
  });
  it.each([
    { twp_active: true }, { kins_type: 1 }, { kins_type: 2 }, { twp_defined: false },
    { rotary_abc: [.1, 0, 0] }, { rotary_abc: [0, .1, 0] }, { rotary_abc: [0, 0, .1] },
    { reader_fresh: false }, { wcs_prov_open: [true] }, { wcs_prov_a: [17] },
    { twp_pose_a: -1e9 }, { twp_pose_b: null }, { twp_pose_c: NaN },
    { twp_datum: [11, 20, 30] }, { twp_plane: Array(9).fill(0) },
  ])('withdraws upright for %j', over => {
    const w = upright(); expect(planeHeadUpright({ ...w, data: { ...w.data, ...over } }, true)).toBe(false);
  });
  it.each(['plane_session', 'twp_active', 'twp_defined', 'kins_type', 'rotary_abc', 'reader_fresh',
    'twp_pose_a', 'twp_pose_b', 'twp_pose_c', 'twp_plane', 'twp_datum', 'wcs_prov_open', 'wcs_prov_a'])('missing %s is no quiet claim', field => {
    const w = upright(), data = { ...w.data } as Record<string, unknown>; delete data[field];
    expect(planeHeadUpright({ ...w, data }, true)).toBe(false);
  });
  it('requires a fresh confirmed G54, using the live row when G54 is selected', () => {
    const w = upright(); expect(planeHeadUpright(w, false)).toBe(false);
    expect(planeHeadUpright({ ...w, coord_basis: { state: 'unconfirmed', open_rows: [1] } }, true)).toBe(false);
    expect(planeHeadUpright({ ...w, data: { ...w.data, g5x_index: 1 } }, true)).toBe(false);
    expect(planeHeadUpright({ ...w, data: { ...w.data, g5x_index: 1, g5x_offset: [10, 20, 30, 0, 0, 0, 0, 0, 0] } }, true)).toBe(true);
  });
});
describe('one adopted plane status', () => {
  it('K233: a confirmed ledger with unread provenance still offers a Read, never a premature reset', () => {
    const w = { ...wire(), coord_basis: { state: 'confirmed', open_rows: [], path: 'python', capability: 'ok' } };
    w.data.wcs_prov_open = [true];
    expect(planeReadAvailable(w)).toBe(true);
    expect(planeDatumWhy(w)).toBe('G54 pose not read — read G54');
    w.data.wcs_prov_open = [false];
    expect(planeReadAvailable(w)).toBe(false);
    expect(planeDatumWhy(w)).toBeNull();
  });
  it('K233: confirmed coordinates do not hide an unavailable provenance-reading path', () => {
    for (const [path, capability, reason] of [
      ['python', 'unavailable', 'Full coordinate read unavailable — restart LinuxCNC'],
      ['detector', 'untried', 'Coordinates not confirmed — no full read here'],
      ['unknown', 'untried', 'Coordinate read unknown — restart LinuxCNC'],
    ]) {
      const w = { ...wire(), coord_basis: { state: 'confirmed', open_rows: [], path, capability, reason },
        data: { ...wire().data, wcs_prov_open: [true] } };
      expect(planeReadAvailable(w)).toBe(false);
      expect(planeDatumWhy(w)).toBe(reason);
    }
  });
  it('K225: a live G54 value on a fresh start cannot replace the ledger proof', () => {
    const w = wire(); w.data.g5x_index = 1; w.coord_basis.state = 'unconfirmed';
    expect(state(w).g54).toBeNull();
    expect(state(w).datumMatches).toBeNull();
  });
  it('K225: an open G54 row gives the ledger reason, never an instruction to wait', () => {
    const w = { ...wire(), coord_basis: { state: 'unconfirmed', open_rows: [1], path: 'python',
      capability: 'untried', reason: 'Coordinate basis not confirmed' } };
    expect(planeDatumWhy(w)).toBe('Coordinate basis not confirmed');
    for (const capability of ['error', 'unavailable']) {
      const bad = { ...w, coord_basis: { ...w.coord_basis, capability, reason: 'Full coordinate read unavailable — restart LinuxCNC' } };
      expect(planeDatumWhy(bad)).toBe(bad.coord_basis.reason);
    }
  });
  it('K215 H2: the G54 pose proof is required before Keep Zero, even before any plane exists', () => {
    const data = { ...wire().data, twp_defined: false, g5x_index: 1 };
    expect(planeDatumWhy({ ...wire(), data })).toBeNull();
    for (const over of [{ wcs_prov_open: [true] }, { wcs_prov_a: [] }, { wcs_prov_open: null }])
      expect(planeDatumWhy({ ...wire(), data: { ...data, ...over } })).toBe('G54 pose not read — read G54');
    for (const a of [-.01001, 15])
      expect(planeDatumWhy({ ...wire(), data: { ...data, wcs_prov_a: [a] } })).toBe('G54 was set tilted — set it again with table at 0');
    for (const a of [null, -.01, 0, .01]) expect(planeDatumWhy({ ...wire(), data: { ...data, wcs_prov_a: [a] } })).toBeNull();
  });
  it('removes the saved datum from the composed origin; uses a right-handed triad', () => {
    const s = state(wire());
    expect(s.plane).toEqual(P); expect(s.datumMatches).toBe(true);
    expect(planeExpectation(s)).toEqual({ ...P, defined: true, active: true });
    expect(s).toMatchObject({ fresh: true, settled: true, toolLengthKnown: true,
      connection: { session: 'ws-1', planeSession: 'opaque-session' } });
  });
  it('neither G59 values nor an unconfirmed file row prove G54', () => {
    const w = wire(); w.coord_basis.state = 'unconfirmed';
    expect(state(w).g54).toBeNull(); expect(state(w).datumMatches).toBeNull();
    w.data.g5x_index = 1;
    expect(state(w).g54).toBeNull(); expect(state(w).datumMatches).toBeNull();
    w.coord_basis.state = 'confirmed';
    expect(state(w).g54?.slice(0, 3)).toEqual([99, 98, 97]); expect(state(w).datumMatches).toBe(false);
  });
  it('an unread / tilted provenance is not datum equality', () => {
    const w = wire(); w.data.wcs_prov_open = [true]; expect(state(w).datumMatches).toBeNull();
    expect(state({ ...wire(), data: { ...wire().data, wcs_prov_a: [15] } }).datumMatches).toBeNull();
  });
  it('uses the shared near-zero provenance boundary, including encoder-sized stamps', () => {
    for (const a of [-.0005, .0005, -.01, .01]) {
      const w = { ...wire(), data: { ...wire().data, wcs_prov_a: [a] } };
      expect(state(w).datumMatches).toBe(true);
    }
    for (const a of [-.01001, .01001]) {
      const w = { ...wire(), data: { ...wire().data, wcs_prov_a: [a] } };
      expect(state(w).datumMatches).toBeNull();
    }
  });
  it.each(['plane_session', 'twp_defined', 'twp_plane', 'twp_datum', 'reader_fresh'])('missing %s proves no completed step', field => {
    const w = wire(), data = { ...w.data } as Record<string, unknown>; delete data[field];
    const s = state({ ...w, data });
    expect(planeGuideView(newPlaneGuide('head'), s).marks.head).not.toBe('done');
  });
  it('null, absent and false retain their different meanings', () => {
    expect(state({}).plane).toBeUndefined(); expect(state({}).recovery).toBeUndefined();
    expect(state({ data: { twp_defined: false }, plane_results: null })).toMatchObject({ plane: null, recovery: null });
    expect(state({}).settled).toBeNull(); expect(readPlane({ ...P, rotation: [[0, 0, 0], [0, 0, 0], [0, 0, 0]] })).toBeNull();
  });
  it('status and applied G43 must prove a tool length; a bare magnitude does not', () => {
    const w = wire(); w.data.gcodes = [490, 900]; expect(state(w).toolLengthKnown).toBe(false);
    expect(state({ ...w, data: { ...w.data, tool_table_z: undefined, tool_length: 50 } }).toolLengthKnown).toBeNull();
  });
});
describe('gateway recovery', () => {
  const raw = (possible: boolean, reason: string | null) => ({ ...wire(), plane_results: {
    recovery: { restore_id: 'restore-1', possible, reason }, old_definition: P,
    valid: false, applied: false, invalid_reason: 'Commit stopped' } });
  it('the first frame on another page supplies the complete saved definition and right', () => {
    const s = state(raw(true, null));
    expect(planeGuideView(newPlaneGuide('head'), s)).toMatchObject({ oldDefinition: P, restoreId: 'restore-1' });
  });
  it('the exact refusal survives even when G54 is unread; reset closes too', () => {
    const w = raw(false, 'Measurement basis changed — start new results'); w.coord_basis.state = 'unconfirmed';
    expect(planeGuideView(newPlaneGuide('head'), state(w))).toMatchObject({ reason: 'Measurement basis changed — start new results', restoreId: null, oldDefinition: P });
    expect(state({ ...w, plane_results: null }).recovery).toBeNull();
  });
  it('malformed / absent fields cannot stand in for a positive verdict', () => {
    for (const results of [{}, { recovery: {} }, { recovery: { restore_id: 'r', possible: true, reason: null } }]) {
      const s = state({ ...wire(), plane_results: results });
      expect(s.recovery).toBeUndefined(); expect(planeGuideView(newPlaneGuide('head'), s).restoreId).toBeNull();
    }
  });
});
describe('the preview request identity', () => {
  it('K215 H1: fixture and frame changes require a fresh preview at an unchanged pose', () => {
    const w = wire(), key = planePlanKey(w, state(w));
    expect(planePlanKey(w, { ...state(w), fixture: 1 })).not.toBe(key);
    expect(planePlanKey(w, { ...state(w), frame: 'identity' })).not.toBe(key);
  });
  it('K197 F2: rechecks changed twpOrient permission or refusal, without a pose change', () => {
    const key = (allowed: boolean, reason: string | null) => {
      const w = { ...wire(), data: { ...wire().data, permissions: { twpOrient: allowed }, permission_reasons: { twpOrient: reason } } };
      return planePlanKey(w, state(w));
    };
    expect(key(false, 'Machine is off')).not.toBeNull();
    expect(key(true, null)).not.toBe(key(false, 'Machine is off'));
    expect(key(false, 'Program running')).not.toBe(key(false, 'Machine is off'));
  });
  it('reads the six-axis chain from LinuxCNC MAX_JOINTS, ignoring only the tail', () => {
    const w = wire(), before = planePlanKey(w, state(w));
    expect(before).not.toBeNull();
    w.data.joint_commanded_pos.push(...Array(10).fill(0));
    expect(planePlanKey(w, state(w))).toBe(before);
    w.data.joint_commanded_pos[15] = 123;
    expect(planePlanKey(w, state(w))).toBe(before);
    w.data.joint_commanded_pos[4] = 1;
    expect(planePlanKey(w, state(w))).not.toBe(before);
    w.data.joint_commanded_pos = w.data.joint_commanded_pos.slice(0, 5);
    expect(planePlanKey(w, state(w))).toBeNull();
  });
  it('encoder jitter keeps it; a commanded jog changes it', () => {
    const w = wire(), before = planePlanKey(w, state(w));
    w.data.rotary_abc = [.0005, -.0005, .0005];
    expect(planePlanKey(w, state(w))).toBe(before);
    w.data.joint_commanded_pos[4] = 1;
    expect(planePlanKey(w, state(w))).not.toBe(before);
  });
  it('waits until rest, closes on a gap, never uses actual in place of command', () => {
    const w = wire(); w.data.inpos = false;
    expect(planePlanKey(w, state(w))).toBeNull(); w.data.inpos = true;
    expect(planePlanKey(w, state(w))).not.toBeNull();
    expect(planePlanKey(w, { ...state(w), fresh: false })).toBeNull();
    expect(planePlanKey({ data: { ...w.data, joint_commanded_pos: null } }, state(w))).toBeNull();
  });
});
