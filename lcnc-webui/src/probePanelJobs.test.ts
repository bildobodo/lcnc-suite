// The probe panel's jobs the native stage runs through the UI's handlers
// (plan R380–R381, Codex VM380-01; the procedures of package 5b):
// scripts/test_fixtures/probe_panel_jobs.json names each one's panel state,
// view, button and WHOLE job. This guard builds each job from its panel with
// probeJob.ts — the ONE source of what a procedure sends; probe-click.spec
// presses the button with that panel and compares the job the page sends, and
// native_run reads its vars from the same file. Node-side: it reads the
// repository.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { ProbeDefaults } from "./defaults";
import { PROBE_FALLBACK } from "./probeVars";
import { probeJobVars } from "./probeJob";
import { PROBE_VIEWS } from "./probeViews";

type Entry = { view: string; button: string; panel: ProbeDefaults;
               job: { cmd: string; routine?: string; vars: Record<string, number> } };
const JOBS = JSON.parse(readFileSync(new URL("../../scripts/test_fixtures/probe_panel_jobs.json", import.meta.url),
                                     "utf8")) as Record<string, Entry>;
const names = Object.keys(JOBS).filter(k => !k.startsWith("_"));
const switches = (k: string) => [JOBS[k]!.job.vars["3030"], JOBS[k]!.job.vars["3031"]];

describe("the probe panel's jobs (fixture)", () => {
  it("names the two jobs of the full run and the procedures, each with a whole panel state", () => {
    expect([...names].sort()).toEqual(["angle", "angle_keep", "angle_measure", "calibrate", "corner", "rect_boss", "ridge_x", "surface_scan", "z_surface"]);
    for (const name of names) {
      expect(Object.keys(JOBS[name]!.panel).sort(), `${name}: every panel input, no other`).toEqual(Object.keys(PROBE_FALLBACK).sort());
    }
  });
  it.each(names)("%s: the job is what probeJob.ts builds from its panel", name => {
    const e = JOBS[name]!;
    const view = PROBE_VIEWS.find(v => v.label === e.view)!.id;
    expect(e.job.cmd).toBe(view === "surface" ? "surface_scan_run" : "probe_run");
    expect(e.job.vars).toEqual(probeJobVars({ view, routine: e.job.routine, calAxis: 0 }, e.panel, e.panel));
  });
  it("one stored panel with both switches on: each procedure sends them only where they act", () => {
    for (const k of ["corner", "angle", "rect_boss", "ridge_x", "calibrate"]) {
      expect([JOBS[k]!.panel.autoZero, JOBS[k]!.panel.wcoRotation], k).toEqual([true, 1]);
    }
    expect(JOBS.z_surface!.job.vars["3030"], "Auto Zero on sets the WCO").toBe(0);
    expect(switches("corner")).toEqual([0, 0]);
    expect(switches("angle")).toEqual([0, 1]);
    expect(switches("angle_measure")).toEqual([1, 0]);
    expect(switches("angle_keep")).toEqual([0, 0]);
    expect(switches("rect_boss")).toEqual([0, 0]);
    expect(switches("ridge_x")).toEqual([0, 0]);
    expect(switches("calibrate")).toEqual([1, 0]);
  });
});
