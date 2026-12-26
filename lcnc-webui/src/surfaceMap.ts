/**
 * The surface map the gateway may switch on (surface map stage 1): the
 * frame's `surface_map`. Its X/Y lie at the machine — no zero moves it; its
 * heights follow the Z zero. (What the switch-on dialog says of it:
 * surfaceMapView.ts — apart, so the status store imports no display code.)
 */

export interface SurfaceMap {
  /** which file it is (its checksum): the ON names it, the gateway applies this one or none */
  id: number;
  /** made, s since the epoch */
  at: number;
  points: number;
  /** the fixture of the scan (1 = G54) and its Z zero, machine units */
  fixture: number;
  zeroZ: number;
  /** the lowest and the highest height MEASURED over that zero: the
   *  interpolation between the points may pass them */
  z: [number, number];
  /** the scanned area at the machine: its corners, one after the other round it */
  corners: [number, number][];
  /** made before the gateway's start or the last homing */
  earlier: boolean;
}

export function parseSurfaceMap(raw: unknown): SurfaceMap | null {
  const m = raw as Record<string, unknown> | null | undefined;
  if (!m || typeof m !== "object") return null;
  const { id, at, points, fixture, zero_z, z, corners, earlier } = m;
  const pair = (v: unknown): v is [number, number] => Array.isArray(v) && v.length === 2 && v.every(Number.isFinite);
  if (!pair(z) || !Array.isArray(corners) || corners.length !== 4 || !corners.every(pair)) return null;
  if (![id, at, points, fixture, zero_z].every(v => typeof v === "number" && Number.isFinite(v)) || typeof earlier !== "boolean") return null;
  return { id: id as number, at: at as number, points: points as number, fixture: fixture as number, zeroZ: zero_z as number, z, corners, earlier };
}
