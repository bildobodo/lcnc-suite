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
  /** made before the gateway's start or the last homing */
  earlier: boolean;
}

export function parseSurfaceMap(raw: unknown): SurfaceMap | null {
  const m = raw as Record<string, unknown> | null | undefined;
  if (!m || typeof m !== "object") return null;
  const { id, at, points, fixture, zero_z, earlier } = m;
  if (![id, at, points, fixture, zero_z].every(v => typeof v === "number" && Number.isFinite(v)) || typeof earlier !== "boolean") return null;
  return { id: id as number, at: at as number, points: points as number, fixture: fixture as number, zeroZ: zero_z as number, earlier };
}
