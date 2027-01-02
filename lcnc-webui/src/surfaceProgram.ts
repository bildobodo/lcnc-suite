// The loaded program's cuts seen from above, in the ACTIVE zero's work
// coordinates — what the scan grid is laid around (guided surface map,
// stage 3). Feeds only: a rapid from the corner of the machine is no cut, and
// neither is the way down to the toolsetter.
import type { ViewerGcode } from "./ws/bulkData";
import type { GridRect } from "./surfaceGrid";
import { epochTermsFor, previewWcsStaleFor, rebasePositions, type WcsTableRow } from "./viewer/wcsEpochs";
import { machineToProgram, tipWcs, wcsTerms, type PartFrameWcs, type WcsTerms } from "./viewer/partFrame";

export interface ProgramCuts {
  rect: GridRect;
  /** polylines [x, y, …], thinned to what the picture can show */
  lines: number[][];
}
/** `onMap`: every cut lies in the area the map was scanned over (null = no map,
 *  or not to be told). `part`: the cuts are only the program's beginning — why.
 *  Without cuts: `why`, and whether that is about to change (`waits`) or stays
 *  open (`never`); neither: there is nothing to tell. */
export type ProgramAnswer = { cuts: ProgramCuts; onMap: boolean | null; part?: string } | { why: string; open?: "waits" | "never" };

/** What the page holds of the loaded program beside its path (surfaceCoverage.ts). */
export interface ProgramState {
  /** a program is loaded, whether its path is here or not */
  loaded?: boolean;
  /** the preview of it is not current: its last parse failed, or this page could not read it */
  failed?: boolean;
  /** its file changed, or its newer version is on the way: the path here is the old one's */
  changed?: boolean;
}

/** The loaded program against the scanned area, for whoever says it (Codex
 *  R830 MT-I331): `none` = no program, or one without cuts. */
export type Coverage = "within" | "beside" | "waits" | "unknown" | "none";
export function coverageOf(a: ProgramAnswer): Coverage {
  if ("why" in a) return a.open === "waits" ? "waits" : a.open === "never" ? "unknown" : "none";
  return a.onMap === false ? "beside" : a.onMap ? "within" : a.part ? "unknown" : "none";
}

/** The zero in effect as the status has it; null = not all of it read. */
export function liveZero(d: { g5x_offset?: number[]; g92_offset?: number[]; rotation_xy?: number } | null | undefined): PartFrameWcs | null {
  return d?.g5x_offset && d.g92_offset && d.rotation_xy != null ? { g5x: d.g5x_offset, g92: d.g92_offset, rotationDeg: d.rotation_xy } : null;
}

/** Points at the machine as the zero `live` names them. */
export function toWork(live: PartFrameWcs, at: readonly (readonly [number, number])[]): [number, number][] {
  const t: WcsTerms = wcsTerms(tipWcs(live)), out: number[] = [];
  return at.map(([x, y]) => { machineToProgram(x, y, 0, 0, 0, 0, t, out); return [out[0]!, out[1]!]; });
}

/** A cut this far beside the area counts as within it. */
const RIM = 0.001;
/** Every point of `pos` within the convex `area` (its corners one after the
 *  other, counter-clockwise). The exact path, not the drawn one. */
function within(pos: Float32Array, area: readonly (readonly [number, number])[]): boolean {
  const sides = area.map(([x, y], i) => {
    const [u, v] = area[(i + 1) % area.length]!, l = Math.hypot(u - x, v - y);
    return { x, y, nx: -(v - y) / l, ny: (u - x) / l };       // the normal that points inward
  });
  for (let i = 0; i + 2 < pos.length; i += 3)
    for (const s of sides) if (!((pos[i]! - s.x) * s.nx + (pos[i + 1]! - s.y) * s.ny >= -RIM)) return false;
  return true;
}

/** The picture's detail: a point nearer than this part of the program's size
 *  to the one before is left out. */
const THIN = 1 / 400;
const NO_CUTS = "No program with cuts loaded";

/** `area`: the map's corners at the machine. */
export function programCuts(g: ViewerGcode | null, live: PartFrameWcs | null, table: readonly WcsTableRow[] | undefined,
                            area: readonly (readonly [number, number])[] | null = null, how: ProgramState = {}): ProgramAnswer {
  if (how.failed) return { why: "Preview stopped — set the grid by hand", open: "never" };
  if (how.changed || (!g && how.loaded)) return { why: "Preview not ready — wait for it", open: "waits" };
  if (g?.parse_refused) return { why: "Preview refused the program — set the grid by hand", open: "never" };
  const part = g?.parse_error ? "Preview ends at an error — set the grid by hand" : undefined;
  if (!g?.feedPos?.length) return part ? { why: part, open: "never" } : { why: NO_CUTS };
  if (!live) return { why: "Zero not read — try again", open: "waits" };
  // A turned part or a tilted plane is no flat picture — and no surface map.
  if (turns(g.feedAbc) || g.feedMode?.some(m => m !== 0)) return { why: "The program turns the part — set the grid by hand", open: "never" };
  if (previewWcsStaleFor(g.wcsEvents, g.wcs_basis, table, live)) return { why: "Preview is of another zero — wait for it", open: "waits" };
  const { pos, breaks } = cutPath(g, g.wcsEvents?.length
    ? rebasePositions(g.feedPos, g.feedWcs, epochTermsFor(g.wcsEvents, live, table), wcsTerms(tipWcs(live))) : g.feedPos);
  if (!pos.length) return part ? { why: part, open: "never" } : { why: NO_CUTS };
  const rect = { x0: Infinity, x1: -Infinity, y0: Infinity, y1: -Infinity };
  for (let i = 0; i + 2 < pos.length; i += 3) {
    const x = pos[i]!, y = pos[i + 1]!;
    if (x < rect.x0) rect.x0 = x;
    if (x > rect.x1) rect.x1 = x;
    if (y < rect.y0) rect.y0 = y;
    if (y > rect.y1) rect.y1 = y;
  }
  if (!Object.values(rect).every(Number.isFinite)) return { why: "Preview has no usable cuts", open: "never" };
  // what is there runs past the area: so does the whole; within, that says
  // nothing of the rest
  const onMap = area ? within(pos, toWork(live, area)) : null;
  return { cuts: { rect, lines: thin(pos, breaks, Math.max(rect.x1 - rect.x0, rect.y1 - rect.y0) * THIN) },
           ...(part ? { onMap: onMap === false ? false : null, part } : { onMap }) };
}

/** The suite's own routines whose feeds cut nothing: the tool change and the
 *  measurement at the toolsetter (the marks they set: WEBUI_SUB). Counted as
 *  cuts they took every program with an M600 off the map, and "Fit to Program"
 *  out to the toolsetter (operator 2027-01-02). A subroutine that cuts carries
 *  a mark too: by name, never "any marked one". */
const NO_CUT: ReadonlySet<string> = new Set(["m600", "m601", "tool_touch_off", "go_to_g30"]);

/** The path without them; itself where there are none. A segment is whose
 *  routine its END is in, as its line and its mode are: the point a cut begins
 *  at stays, the one a measurement leaves from goes. */
function cutPath(g: ViewerGcode, pos: Float32Array): { pos: Float32Array; breaks?: Uint32Array } {
  const t = g.scrubTrack, sub = t?.sub, src = g.feedSrc;
  const none = new Set<number>();
  t?.subNames?.forEach((name, i) => { if (NO_CUT.has(name)) none.add(i); });
  if (!none.size || !sub || !src) return { pos, breaks: g.feedBreaks };
  const out: number[] = [], breaks: number[] = [], starts = g.feedBreaks;
  let b = 0, open = false;
  for (let i = 0; i * 3 + 2 < pos.length; i++) {
    while (starts && b < starts.length && starts[b]! < i) b++;
    if (i === 0 || starts?.[b] === i) { open = false; continue; }      // a section's first point ends no segment
    if (none.has(sub[src[i]!]!)) { open = false; continue; }
    if (!open) { breaks.push(out.length / 3); out.push(pos[i * 3 - 3]!, pos[i * 3 - 2]!, pos[i * 3 - 1]!); open = true; }
    out.push(pos[i * 3]!, pos[i * 3 + 1]!, pos[i * 3 + 2]!);
  }
  return { pos: new Float32Array(out), breaks: new Uint32Array(breaks) };
}

const turns = (abc: Float32Array | undefined): boolean => !!abc?.some(v => Math.abs(v) > 1e-3);

/** Each section's points, one only where it leaves the last kept one by `tol`
 *  — and always the section's end. */
function thin(pos: Float32Array, breaks: Uint32Array | undefined, tol: number): number[][] {
  const out: number[][] = [], n = (pos.length / 3) | 0;
  let line: number[] = [], b = 0, kx = 0, ky = 0;
  const end = (i: number) => {      // i: the first vertex of the next section
    if (line.length) {
      const x = pos[(i - 1) * 3]!, y = pos[(i - 1) * 3 + 1]!;
      if (x !== kx || y !== ky) line.push(x, y);
      if (line.length >= 4) out.push(line);
    }
    line = [];
  };
  for (let i = 0; i < n; i++) {
    while (breaks && b < breaks.length && breaks[b]! < i) b++;
    if (breaks && breaks[b] === i) end(i);
    const x = pos[i * 3]!, y = pos[i * 3 + 1]!;
    if (!line.length || Math.abs(x - kx) > tol || Math.abs(y - ky) > tol) { line.push(x, y); kx = x; ky = y; }
  }
  end(n);
  return out;
}
