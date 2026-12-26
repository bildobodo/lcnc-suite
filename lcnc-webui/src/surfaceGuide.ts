// The guided surface map (stage 3): five steps, each judged by what the
// MACHINE shows — never by a press. A step is one of the panel's views; none
// starts the next, and every one can be opened at any time.
import type { SurfaceMap } from "./surfaceMap";

export const GUIDE_STEPS = ["probe", "zero", "grid", "scan", "cut"] as const;
export type GuideStep = (typeof GUIDE_STEPS)[number];
export const GUIDE_LABELS: Record<GuideStep, string> = { probe: "Probe", zero: "Zero", grid: "Grid", scan: "Scan", cut: "Cut" };

/** `done`: the machine shows it. `todo`: nothing speaks against it yet.
 *  `bad`: something shown there is in the way of a right cut. */
export type StepState = "done" | "todo" | "bad";

export interface GuideFacts {
  /** the tool in the spindle; null = not read, 0 = none */
  tool: number | null;
  /** the probe's number, as the next scan sends it (#3014) */
  probeTool: number;
  /** the map the gateway may switch on now */
  map: SurfaceMap | null;
  /** the fixture and its Z zero now (G92 included); null = not read */
  fixture: number | null;
  zeroZ: number | null;
  /** why the scan's fields make no scan; null = they do */
  gridWhy: string | null;
  /** points of the last scan that touched nothing */
  missed: number;
  /** the compensation's pin; null = not read (never OFF) */
  on: boolean | null;
}

/** Below what a zero is set to (surfaceMapView.ts). */
const MOVED = 0.0005;

/** The zero the map was scanned under is the one in effect: the only proof
 *  there is that a zero belongs to this part. */
export function zeroIsTheMaps(f: GuideFacts): boolean {
  return f.map !== null && f.fixture === f.map.fixture && f.zeroZ !== null && Math.abs(f.zeroZ - f.map.zeroZ) <= MOVED;
}

/** A tool that cuts is in the spindle — known, and not the probe. */
export const cutterIn = (f: GuideFacts): boolean => f.tool !== null && f.tool !== 0 && f.tool !== f.probeTool;

/** The search ends above the zero: over a part whose top is the zero it
 *  touches nothing. Null = it reaches it (or a field is empty). */
export const depthNote = (safeZ: number, depth: number): string | null =>
  depth < safeZ ? "Probe Depth ends above Z 0 — make it larger" : null;

export function guideStates(f: GuideFacts): Record<GuideStep, StepState> {
  const scanned = f.map !== null;
  return {
    // After the scan the probe has done its work: a cutter there undoes nothing.
    probe: scanned || f.tool === f.probeTool ? "done" : "todo",
    zero: zeroIsTheMaps(f) ? "done" : "todo",
    grid: f.gridWhy !== null || (!scanned && f.missed > 0) ? "bad" : scanned ? "done" : "todo",
    scan: scanned && !f.map!.earlier ? "done" : "todo",
    // A cutter over a scanned part with the compensation off cuts through its humps.
    cut: f.on === true ? "done" : scanned && f.on === false && cutterIn(f) ? "bad" : "todo",
  };
}

/** The step to open the view with: where the work stands, not where it was left. */
export function guideStart(f: GuideFacts): GuideStep {
  if (f.on === true) return "cut";
  if (f.map !== null) return "cut";      // an earlier one too: the switch-on dialog asks for the part
  if (f.missed > 0) return "scan";
  return f.tool === f.probeTool ? "zero" : "probe";
}
