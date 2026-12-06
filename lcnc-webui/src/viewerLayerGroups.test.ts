// The grouped layer list offers every layer exactly once (operator
// 2026-09-30): a layer added to defaults.ts but to no group would have no
// switch in Settings. defaults.ts reaches the DOM at import, so its
// ALL_LAYERS literal is read from the source.
import { describe, it, expect } from "vitest";
import { HUD_LAYER, LAYER_COLUMNS, LAYER_GROUPS, layerAvailable, layerColumnsFor, machineCapsOf } from "./viewerLayerGroups";
import defaultsSrc from "./defaults.ts?raw";

const ALL = [...(defaultsSrc.match(/export const ALL_LAYERS: Layer\[\] = \[([^\]]*)\]/)?.[1] ?? "")
  .matchAll(/"([A-Za-z]+)"/g)].map(m => m[1]!);

describe("viewerLayerGroups", () => {
  it("offers every layer once — the HUD in its own section", () => {
    expect(ALL.length, "ALL_LAYERS read from defaults.ts").toBeGreaterThan(10);
    const offered = [...LAYER_GROUPS.flatMap(g => g.rows.map(r => r.key)), HUD_LAYER];
    expect(new Set(offered).size, "no layer twice").toBe(offered.length);
    expect([...offered].sort()).toEqual([...ALL].sort());
  });

  it("keeps the bounds together and the program's lines together", () => {
    const groupOf = (k: string) => LAYER_GROUPS.find(g => g.rows.some(r => r.key === k))?.id;
    expect(["toolpath", "rapids", "backplot"].map(groupOf)).toEqual(["program", "program", "program"]);
    expect(["toolpathBounds", "bounds", "reachRoom", "reachPart"].map(groupOf)).toEqual(["bounds", "bounds", "bounds", "bounds"]);
  });

  it("reads the groups column by column in their order — two columns, every group once", () => {
    expect(LAYER_COLUMNS.length).toBe(2);
    expect(LAYER_COLUMNS.flat().map(g => g.id)).toEqual(LAYER_GROUPS.map(g => g.id));
    for (const col of LAYER_COLUMNS) expect(col.length, "no empty column").toBeGreaterThan(0);
  });
});

// Operator 2026-11-20 (lost until 2026-12-06): a machine sees only the
// layers it can use — the reach with a rotary axis, the work plane with a
// Plane mode; read from viewer_init.
describe("the layers a machine can use", () => {
  const rows = (caps: { rotary: boolean; plane: boolean }) => layerColumnsFor(caps).flat().flatMap(g => g.rows.map(r => r.key));
  it("a 3-axis machine: no reach, no work plane, the group is 'Bounds'", () => {
    const caps = machineCapsOf({ axes: ["X", "Y", "Z"], kins: { type: "trivkins" } });
    expect(caps).toEqual({ rotary: false, plane: false });
    expect(rows(caps)).not.toContain("reachRoom");
    expect(rows(caps)).not.toContain("reachPart");
    expect(rows(caps)).not.toContain("workplane");
    expect(layerColumnsFor(caps).flat().find(g => g.id === "bounds")?.label).toBe("Bounds");
    expect(layerAvailable("reachRoom", caps)).toBe(false);
    expect(layerAvailable("toolpath", caps)).toBe(true);
  });
  it("XYZAC (trt): the reach, no work plane; the TWP stack: both", () => {
    const xyzac = machineCapsOf({ axes: ["X", "Y", "Z", "A", "C"], kins: { type: "xyzac-trt-kins" } });
    expect(xyzac).toEqual({ rotary: true, plane: false });
    expect(rows(xyzac)).toEqual(expect.arrayContaining(["reachRoom", "reachPart"]));
    expect(rows(xyzac)).not.toContain("workplane");
    const twp = machineCapsOf({ axes: ["X", "Y", "Z", "A", "B", "C"], kins: { type: "xyzacb-trsrn" } });
    expect(twp).toEqual({ rotary: true, plane: true });
    expect(rows(twp)).toEqual(expect.arrayContaining(["reachRoom", "reachPart", "workplane"]));
    expect(layerColumnsFor(twp).flat().find(g => g.id === "bounds")?.label).toBe("Bounds & Reach");
  });
  it("before viewer_init: nothing machine-specific is offered", () => {
    expect(machineCapsOf(null)).toEqual({ rotary: false, plane: false });
  });
  it("every layer the full table offers stays offered when the machine has all", () => {
    expect(rows({ rotary: true, plane: true }).sort()).toEqual(LAYER_GROUPS.flatMap(g => g.rows.map(r => r.key)).sort());
  });
});
