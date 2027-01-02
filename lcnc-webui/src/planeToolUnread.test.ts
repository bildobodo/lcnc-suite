// The guide's own tool step on what LinuxCNC really publishes. An M600 opens
// every coordinate row, so a successful measurement ends with G54 UNREAD.
// The pictures are reduced from one native run of the simulated six-axis
// machine (UPRIGHT_RETRY -> TOOL_MEASURE -> TOOL_REALIGN).
import { describe, expect, it } from "vitest";
import { newPlaneGuide, observePlaneGuide, planeGuideView, updatePlaneGuide, type PlaneGuideMemory } from "./planeGuide";
import { planeDatumWhy, planeHeadUpright, planeStatusOf, planeUprightUnread } from "./planeGuideStatus";

type Over = Record<string, unknown>;
const G54 = { x: -100.12345678, y: 140.23456789, z: -725.0123456, a: 0, b: 0, c: 0, u: 0, v: 0, w: 0, r: 0 };
const ALL = [1, 2, 3, 4, 5, 6, 7, 8, 9];
const basis = (open: number[], over: Over = {}) => ({ state: open.includes(1) ? "unconfirmed" : "confirmed", path: "python", capability: "ok",
  reason: open.includes(1) ? "Coordinate basis not confirmed" : null, findings: {}, open_rows: open, index_open: open.includes(1), ...over });
const wire = (data: Over, open: number[], ledger: Over = {}) => ({ data: {
  kins_type: 0, twp_defined: true, twp_active: false,
  twp_plane: [-88.12345678, 165.23456789, -690.0123456, 0.4226182617449406, -0.1884319844088112, 0.886502787413239, 0.8974876619525004, 0.22314399385785955, -0.38042430869779814],
  twp_datum: [G54.x, G54.y, G54.z], twp_pose_a: 0, twp_pose_b: 39.375441, twp_pose_c: -38.229005, rotary_abc: [0, 0, 0],
  plane_session: "reader-1", reader_fresh: true, g5x_index: 1, g5x_offset: [G54.x, G54.y, G54.z, 0, 0, 0, 0, 0, 0], rotation_xy: 0,
  wcs_table: [G54], wcs_prov_a: [0, ...Array(8).fill(null)], wcs_prov_open: Array(9).fill(false),
  tool_number: 5, tool_table_z: 50, tool_offset: [0, 0, 50, 0, 0, 0, 0, 0, 0], gcodes: [400, 210, 430],
  interp_state: 1, inpos: true, current_vel: 0, controller_error: false, ...data },
  coord_basis: basis(open, ledger), plane_points: null, plane_results: null });
const MEASURED = { tool_number: 1, tool_table_z: 199.99956, tool_offset: [0, 0, 199.99956, 0, 0, 0, 0, 0, 0] };
const upright = wire({}, ALL.slice(1));
const measured = (data: Over = {}, ledger: Over = {}) => wire({ ...MEASURED, ...data }, ALL, ledger);
const realigned = wire({ ...MEASURED, kins_type: 2, twp_active: true, g5x_index: 6, rotary_abc: [0, 39.375441, -38.229005],
  g5x_offset: [220.278856, -12.617522, -680.075927, 0, 0, 0, 0, 0, 0] }, [2, 3, 4, 5, 7, 8, 9]);
const facts = (raw: unknown, publication: number, over: Over = {}) => planeStatusOf(raw,
  { publication, fresh: true, session: "ws-1", probeTool: 99, motionWhy: null, ...over });
function started(): PlaneGuideMemory {
  const s = facts(upright, 1), held = { basis: { connection: s.connection!, g54: s.g54! }, definition: s.plane! };
  return updatePlaneGuide({ ...newPlaneGuide("probe"), definition: held, zero: { ...held, kind: "measured" } }, s,
    { type: "toolStart", tool: 1, expected: s.plane! });
}
const expected = facts(upright, 1).plane!;
const event = { type: "toolMeasured", tool: 1, expected, after: 2, connection: facts(upright, 1).connection! } as const;
const finish = (raw: unknown, m = started(), over: Over = {}) => {
  const s = facts(raw, 3, over), memory = updatePlaneGuide(m, s, event);
  return { memory, view: planeGuideView(memory, s) };
};

describe("a measured cutter while its own M600 left G54 unread", () => {
  it("counts, opens only Align Again and finishes nothing until the G54 is proven", () => {
    expect(planeDatumWhy(measured())).toBe("Coordinate basis not confirmed");
    const { memory, view } = finish(measured());
    expect(memory.tool?.confirmed).toBe(true);
    expect(view).toMatchObject({ unreadTool: true, toolPhase: "align", start: "tool", alignWhy: null, reason: null });
    expect(Object.values(view.marks)).not.toContain("done");
    expect(view.toolChangeWhy).toBe("Coordinate basis not confirmed");
    const after = facts(realigned, 9), done = planeGuideView(observePlaneGuide(memory, after), after);
    expect(done).toMatchObject({ unreadTool: false, toolPhase: "done", marks: { align: "done", zero: "done", tool: "done", ready: "done" } });
  });
  it("a missing movement permission still closes Align Again", () => {
    const m = finish(measured()).memory;
    expect(planeGuideView(m, facts(measured(), 4, { motionWhy: "Not armed — press Arm" })).alignWhy).toBe("Not armed — press Arm");
    expect(planeGuideView(m, facts(measured(), 4, { motionWhy: undefined })).alignWhy).toBe("Motion permission not read");
  });
  it.each<[string, Over, Over]>([
    ["another G54", { g5x_offset: [-99, G54.y, G54.z, 0, 0, 0, 0, 0, 0] }, {}],
    ["a rotated G54", { rotation_xy: 5 }, {}],
    ["another tool", { tool_number: 5 }, {}],
    ["no applied length", { gcodes: [400, 210, 490] }, {}],
    ["another plane", { twp_plane: [-87, 165.23456789, -690.0123456, 0, 0, 1, 1, 0, 0] }, {}],
    ["another reader", { plane_session: "reader-2" }, {}],
    ["still moving", { inpos: false }, {}],
    ["a finding against G54", {}, { findings: { row1: "G54 changed outside" } }],
    ["a failed read", {}, { capability: "failed" }],
    ["no reader at all", {}, { path: "detector" }],
    ["a tilted G54", { wcs_prov_a: [20] }, {}],
  ])("%s confirms nothing and keeps Align Again closed", (_name, data, ledger) => {
    const { memory, view } = finish(measured(data, ledger));
    expect(memory.tool?.confirmed ?? false).toBe(false);
    expect(view.unreadTool).toBe(false);
    expect(view.alignWhy).not.toBeNull();
  });
  it("once confirmed, the same contradictions close Align Again", () => {
    const m = finish(measured()).memory;
    for (const data of [{ g5x_offset: [-99, G54.y, G54.z, 0, 0, 0, 0, 0, 0] }, { tool_number: 5 }, { rotary_abc: [.1, 0, 0] },
      { rotary_abc: [0, 10, 0] }, { g5x_index: 2 }, { kins_type: 1 }, { twp_active: null }])
      expect(planeGuideView(m, facts(measured(data), 4)).unreadTool, JSON.stringify(data)).toBe(false);
  });
  it("a changed G54 that is then read revokes the guide's bindings", () => {
    const m = finish(measured()).memory, x = { ...G54, x: -99 };
    const s = facts(wire({ ...MEASURED, g5x_offset: [-99, G54.y, G54.z, 0, 0, 0, 0, 0, 0], wcs_table: [x] }, []), 5);
    expect(observePlaneGuide(m, s)).toMatchObject({ definition: null, zero: null, tool: null });
  });
  it("only the guide's own started change has this way: no other choice binds on an unread G54", () => {
    const s = facts(measured(), 3), m = { ...started(), tool: null };
    for (const type of ["toolStart", "useTool"] as const)
      expect(updatePlaneGuide(m, s, { type, tool: 1, expected }).tool).toBeNull();
    expect(updatePlaneGuide(m, s, event).tool).toBeNull();
    expect(finish(measured(), { ...started(), way: "angles" }).memory.tool?.confirmed).toBe(false);
  });
});

describe("the upright head on show", () => {
  it("is proven before the change, unread after it, and neither once aligned", () => {
    expect([planeHeadUpright(upright, true), planeUprightUnread(upright, true)]).toEqual([true, false]);
    expect([planeHeadUpright(measured(), true), planeUprightUnread(measured(), true)]).toEqual([false, true]);
    expect([planeHeadUpright(realigned, true), planeUprightUnread(realigned, true)]).toEqual([false, false]);
  });
  it("a different G54, a turned axis or an old status is never the quiet word", () => {
    for (const data of [{ g5x_offset: [-99, G54.y, G54.z, 0, 0, 0, 0, 0, 0] }, { rotary_abc: [0, 1, 0] }, { rotary_abc: [1, 0, 0] }, { reader_fresh: false }])
      expect(planeUprightUnread(measured(data), true), JSON.stringify(data)).toBe(false);
    expect(planeUprightUnread(measured(), false)).toBe(false);
    expect(planeUprightUnread(measured({}, { findings: { row1: "G54 changed outside" } }), true)).toBe(false);
  });
});
