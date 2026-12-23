import { describe, expect, it } from "vitest";
import { PROBE_SETTING_KEYS, actsOnJob, changesJob, probeJobVars } from "./probeJob";
import { PROBE_SWITCHES, PROBE_VIEWS, ROTATION_ROUTINES } from "./probeViews";
import { PROBE_FALLBACK, PROBE_VAR_FIELDS, SCAN_VAR_FIELDS, varsOf } from "./probeVars";
import type { ProbeDefaults } from "./defaults";

/** Every number another one, on both sides. */
const numbered = (from: number): ProbeDefaults =>
  Object.fromEntries(Object.keys(PROBE_FALLBACK).map((k, i) => [k, k === "autoZero" ? false : from + i])) as unknown as ProbeDefaults;
const held = numbered(100), form = { ...numbered(500), wcoRotation: 1, autoZero: true };

describe("a probing job's values (package 5b)", () => {
  it("the shared settings count as the server holds them, the procedure's inputs as shown — in every procedure", () => {
    for (const { id: view } of PROBE_VIEWS) {
      const names = view === "surface" ? SCAN_VAR_FIELDS : PROBE_VAR_FIELDS;
      for (const [n, v] of Object.entries(probeJobVars({ view }, held, form))) {
        const f = names[n] as keyof ProbeDefaults | undefined;
        if (["3030", "3031", "3036"].includes(n)) continue;
        expect(v, `${view} #${n}`).toBe((PROBE_SETTING_KEYS.has(f!) ? held : form)[f!]);
      }
    }
  });
  it("Auto Zero and Set Rotation go out only where they act", () => {
    const sw = (job: Parameters<typeof probeJobVars>[0], f = form) => {
      const v = probeJobVars(job, held, f);
      return [v["3030"], v["3031"]];
    };
    for (const view of ["outside", "inside", "boss", "ridge"] as const) expect(sw({ view }), view).toEqual([0, 0]);
    expect(sw({ view: "angle" })).toEqual([0, 1]);
    expect(sw({ view: "angle", routine: "probe_top_back_edge_angle" })).toEqual([0, 1]);
    expect(sw({ view: "angle", routine: "probe_z_minus_wco" }), "Angle's Z cell turns nothing").toEqual([0, 0]);
    expect(sw({ view: "cal", routine: "probe_cal_round_boss" }), "a calibration only measures").toEqual([1, 0]);
    expect(sw({ view: "outside" }, { ...form, autoZero: false })).toEqual([1, 0]);
    expect(sw({ view: "angle", routine: "probe_top_back_edge_angle" }, { ...form, autoZero: false }), "measuring turns nothing").toEqual([1, 0]);
  });
  it("Calibrate alone carries its axis choice", () => {
    expect(probeJobVars({ view: "cal", calAxis: 2 }, held, form)["3036"]).toBe(2);
    expect(probeJobVars({ view: "cal" }, held, form)["3036"]).toBe(0);
    for (const { id: view } of PROBE_VIEWS.filter(v => v.id !== "cal")) expect(probeJobVars({ view }, held, form), view).not.toHaveProperty("3036");
  });
  it("the stored switches are never touched", () => {
    const h = { ...held }, f = { ...form };
    probeJobVars({ view: "cal" }, h, f);
    expect([h, f]).toEqual([held, form]);
  });
  it("only an own input that acts makes the job's values an unsaved draft", () => {
    expect(actsOnJob("outside", "slowFr")).toBe(false);
    expect(actsOnJob("outside", "autoZero")).toBe(true);
    expect(actsOnJob("cal", "autoZero")).toBe(false);
    expect(actsOnJob("angle", "wcoRotation")).toBe(true);
    expect(actsOnJob("boss", "wcoRotation")).toBe(false);
    expect(actsOnJob("boss", "diameterHint")).toBe(true);
    expect(actsOnJob("cal", undefined)).toBe(false);
  });
  it("another procedure's input is none: exactly what goes out counts (Codex R786 MT-I271)", () => {
    for (const { id: view } of PROBE_VIEWS) {
      expect(actsOnJob(view, "scanX0"), view).toBe(view === "surface");
      expect(actsOnJob(view, "edgeWidth"), view).toBe(view !== "surface");
    }
    expect(actsOnJob("surface", "autoZero")).toBe(false);
  });
  it("an entry that leaves the job as it is makes no draft of it", () => {
    const h = { ...held, wcoRotation: 0, autoZero: false }, f = { ...h, wcoRotation: 1, diameterHint: 7, scanX0: 9 };
    expect(changesJob({ view: "angle" }, "wcoRotation", h, f), "Auto Zero off: it goes out as 0 either way").toBe(false);
    expect(changesJob({ view: "angle" }, "wcoRotation", h, { ...f, autoZero: true })).toBe(true);
    expect(changesJob({ view: "boss" }, "diameterHint", h, f)).toBe(true);
    expect(changesJob({ view: "boss" }, "diameterHint", h, { ...f, diameterHint: h.diameterHint })).toBe(false);
    expect(changesJob({ view: "boss" }, "scanX0", h, f)).toBe(false);
    expect(changesJob({ view: "boss" }, "slowFr", h, { ...f, slowFr: 1 })).toBe(false);
  });
  it("a change of a shared setting brings exactly its numbers", () => {
    expect(Object.keys(varsOf(probeJobVars({ view: "outside" }, held, held), PROBE_VAR_FIELDS, PROBE_SETTING_KEYS)))
      .toEqual(["3014", "3015", "3016", "3017", "3018", "3019", "3020", "3021", "3022", "3023"]);
    expect(Object.keys(varsOf(probeJobVars({ view: "surface" }, held, held), SCAN_VAR_FIELDS, PROBE_SETTING_KEYS)))
      .toEqual(["3014", "3021", "3056", "3057"]);
  });
  it("the table covers every procedure", () => {
    expect(Object.keys(PROBE_SWITCHES).sort()).toEqual(PROBE_VIEWS.map(v => v.id).sort());
    expect(ROTATION_ROUTINES.size).toBe(8);
  });
});
