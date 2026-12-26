/**
 * One surface scan as it runs (guided surface map, stage 3b): the frame's
 * `surface_scan` says how far it is, `GET /surface_scan` its points. A display:
 * whether there is a map to switch on says `surface_map` alone.
 */
import type { GridJob } from "./surfaceGrid";

export interface ScanRun {
  /** which run; the points are asked for by it */
  n: string;
  /** how often what it shows changed */
  v: number;
  /** `ended`: over, what became of it not said yet. `stopped`: no map */
  state: "running" | "ended" | "done" | "stopped";
  grid: GridJob;
  done: number;
  missed: number;
  leftS: number | null;
  /** of a stopped one; null = it was ended before it had anything to say */
  why: string | null;
}
/** Column, row, height over the Z zero — and those that touched nothing. */
export interface ScanPoints { n: string; v: number; hits: [number, number, number][]; missed: [number, number][] }

const STATES = ["running", "ended", "done", "stopped"];
const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

export function parseScanRun(raw: unknown): ScanRun | null {
  const m = raw as Record<string, unknown> | null | undefined;
  if (!m || typeof m !== "object" || typeof m.n !== "string" || !STATES.includes(m.state as string)) return null;
  const g = m.grid;
  if (!Array.isArray(g) || g.length !== 6 || !g.every(num) || ![m.v, m.done, m.missed].every(num)) return null;
  return {
    n: m.n, v: m.v as number, state: m.state as ScanRun["state"],
    grid: { x0: g[0]!, x1: g[1]!, y0: g[2]!, y1: g[3]!, nx: g[4]!, ny: g[5]! },
    done: m.done as number, missed: m.missed as number, leftS: num(m.left_s) ? m.left_s : null,
    why: typeof m.why === "string" ? m.why : null,
  };
}

/** The run is of the grid the form holds now: another grid asks for another. */
export const sameGrid = (a: GridJob, b: GridJob): boolean =>
  (["x0", "x1", "y0", "y1", "nx", "ny"] as const).every(k => Math.abs(a[k] - b[k]) <= 1e-5);

/** "about 3 min left" — a minute is as fine as the pace of a few points tells. */
export const timeLeft = (s: number | null): string | null =>
  s === null ? null : s < 60 ? "less than 1 min left" : `about ${Math.round(s / 60)} min left`;

/** 0 … 1 per height: how strong its colour is. All alike (or one): the middle. */
export function heightShare(z: number, lo: number, hi: number): number {
  return hi - lo > 1e-9 ? (z - lo) / (hi - lo) : 0.5;
}

/** The point the probe is on its way to: the first in the scan's order that is neither. */
export function nextPoint(grid: GridJob, p: Pick<ScanPoints, "hits" | "missed">): [number, number] | null {
  const seen = new Set([...p.hits, ...p.missed].map(([c, r]) => r! * grid.nx + c!));
  for (let r = 0; r < grid.ny; r++) for (let i = 0; i < grid.nx; i++) {
    const c = r % 2 ? grid.nx - 1 - i : i;
    if (!seen.has(r * grid.nx + c)) return [c, r];
  }
  return null;
}

/** How wide a height is written under its point (--fs-sm, tabular figures), px. */
export const scanLabelWidth = (text: string): number =>
  [...text].reduce((w, c) => w + (c === "." ? 4 : c === "-" ? 5 : 7), 0);
