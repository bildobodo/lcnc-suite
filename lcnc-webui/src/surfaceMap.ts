/**
 * The surface map the gateway may switch on (surface map stage 1): the
 * frame's `surface_map` and what the switch-on dialog says of it. The map's
 * X/Y lie at the machine — no zero moves it; its heights follow the Z zero.
 */
import { fmtQty } from "./format";
import { g5xLabel } from "./wcs";

export interface SurfaceMap {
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
  const { at, points, fixture, zero_z, earlier } = m;
  if (![at, points, fixture, zero_z].every(v => typeof v === "number" && Number.isFinite(v)) || typeof earlier !== "boolean") return null;
  return { at: at as number, points: points as number, fixture: fixture as number, zeroZ: zero_z as number, earlier };
}

/** Said from this on (machine units: below what a zero is set to). */
const MOVED = 0.0005;

/** What the operator should know before the map moves Z: nothing in the usual
 *  case (scanned just now, the zero as it was). `zeroZ`: the Z zero now, G92
 *  included; null = not read. */
export function mapNotes(map: SurfaceMap, now: { fixture: number | null; zeroZ: number | null }, unit: string): string[] {
  const out: string[] = [];
  if (map.earlier) {
    const d = new Date(map.at * 1000), two = (n: number) => String(n).padStart(2, "0");
    out.push(`Map from ${two(d.getDate())}.${two(d.getMonth() + 1)}. ${two(d.getHours())}:${two(d.getMinutes())}, before the last homing or restart — is the part still in place?`);
  }
  if (now.fixture === null || now.zeroZ === null) out.push("Z zero not read — the height follows it.");
  else if (now.fixture !== map.fixture) out.push(`Scanned in ${g5xLabel(map.fixture)} — the height follows ${g5xLabel(now.fixture)}'s Z zero.`);
  else if (Math.abs(now.zeroZ - map.zeroZ) > MOVED) {
    const dz = now.zeroZ - map.zeroZ;
    out.push(`Z zero moved ${dz > 0 ? "+" : "−"}${fmtQty(Math.abs(dz), unit, 3)} since the scan — the height follows it.`);
  }
  return out;
}
