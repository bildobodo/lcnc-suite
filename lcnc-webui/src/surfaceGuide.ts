// The guided surface map (stage 3): five steps, each judged by what the
// MACHINE shows — never by a press. A step is one of the panel's views; none
// starts the next, and every one can be opened at any time.
import type { SurfaceMap } from "./surfaceMap";
import type { GridRect } from "./surfaceGrid";
import type { ScanRun } from "./scanRun";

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
  /** the operator kept the zero that is in effect NOW (zeroKey) */
  zeroKept: boolean;
  /** the program's cuts all lie in the grid; null = no program to tell */
  covered: boolean | null;
  /** the program's cuts all lie in the area the MAP was scanned over; null = no
   *  map, or no program to tell */
  onMap: boolean | null;
  /** why the scan's fields make no scan; null = they do */
  gridWhy: string | null;
  /** the scan over this grid that runs or ran last; null = none seen */
  scan: ScanRun["state"] | null;
  /** its points that touched nothing */
  missed: number;
  /** the compensation's pin; null = not read (never OFF) */
  on: boolean | null;
  /** the cutter has no length and this machine measures them: the depth it
   *  cuts at is not known, whatever the compensation does */
  unmeasured: boolean;
}

/** The WHOLE zero a "Keep Zero" is for: the fixture, its offsets, G92, the
 *  rotation. Nothing measures that a zero belongs to this part — the operator
 *  says so (Codex R825 Q825-E2), and one that moves is another one. Null = not
 *  read, which is no zero to keep. */
export function zeroKey(z: { fixture: number | null; g5x?: readonly number[]; g92?: readonly number[]; rotation: number | null }): string | null {
  return z.fixture === null || !z.g5x || !z.g92 || z.rotation === null ? null : JSON.stringify([z.fixture, z.g5x, z.g92, z.rotation]);
}

/** Why nothing may be laid out by the zero shown: the scan cancels G92, so its
 *  points would lie beside where they were drawn (surface_scan.ngc). */
export function g92Refusal(g92: readonly number[] | undefined): string | null {
  if (!g92 || g92.length < 3) return "G92 not read — try again";
  return g92.slice(0, 3).some(v => !(Math.abs(v) <= G92_NONE)) ? "G92 offset active — run G92.1 first" : null;
}
/** The gateway's (_CAPTURE_OFFSET_EPS). */
const G92_NONE = 1e-6;

/** The program's cuts beside the grid: the compensation ends at its rim. */
export const covers = (grid: GridRect, cuts: GridRect): boolean =>
  cuts.x0 >= grid.x0 - RIM && cuts.x1 <= grid.x1 + RIM && cuts.y0 >= grid.y0 - RIM && cuts.y1 <= grid.y1 + RIM;
const RIM = 0.001;

/** A tool that cuts is in the spindle — known, and not the probe. */
export const cutterIn = (f: Pick<GuideFacts, "tool" | "probeTool">): boolean => f.tool !== null && f.tool !== 0 && f.tool !== f.probeTool;

/** The search ends above the zero: over a part whose top is the zero it
 *  touches nothing. Null = it reaches it (or a field is empty). */
export const depthNote = (safeZ: number, depth: number): string | null =>
  depth < safeZ ? "Probe Depth ends above Z 0 — make it larger" : null;

export function guideStates(f: GuideFacts): Record<GuideStep, StepState> {
  const scanned = f.map !== null;
  return {
    // After the scan the probe has done its work: a cutter there undoes nothing.
    probe: scanned || f.tool === f.probeTool ? "done" : "todo",
    zero: f.zeroKept ? "done" : "todo",
    // The frame is the NEXT scan's: laying it round the program makes the map no
    // larger (Codex R829 MT-I331) — that the map holds the program is the scan's mark.
    grid: f.gridWhy !== null || (f.scan === "stopped" && f.missed > 0) || (f.onMap === false && f.covered === false) ? "bad"
      : (scanned && f.onMap !== false) || f.covered === true ? "done" : "todo",
    // A map from before makes no newer attempt a good one.
    scan: f.scan === "stopped" ? "bad" : f.scan === "running" || f.scan === "ended" ? "todo" : f.onMap === false ? "bad" : scanned && !f.map!.earlier ? "done" : "todo",
    // A cutter over a scanned part with the compensation off cuts through its humps.
    cut: f.on === true ? (f.unmeasured || f.onMap === false ? "bad" : "done") : scanned && f.on === false && cutterIn(f) ? "bad" : "todo",
  };
}

/** The step to open the view with: where the work stands, not where it was left. */
export function guideStart(f: GuideFacts): GuideStep {
  if (f.on === true) return "cut";
  if (f.scan !== null && f.scan !== "done") return "scan";
  if (f.onMap === false) return f.covered === true ? "scan" : "grid";
  if (f.map !== null) return "cut";      // an earlier one too: the switch-on dialog asks for the part
  return f.tool === f.probeTool ? "zero" : "probe";
}
