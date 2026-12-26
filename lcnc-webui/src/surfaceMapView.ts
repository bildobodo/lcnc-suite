/** What the dialog that switches the compensation on says of the map (surfaceMap.ts). */
import { fmtNum, fmtQty } from "./format";
import { g5xLabel } from "./wcs";
import type { SurfaceMap } from "./surfaceMap";

/** The map's own heights over the Z zero: what the compensation adds to Z.
 *  Null = the points read are not this map's, or none are. */
export function mapHeights(map: SurfaceMap | null, points: readonly (readonly [number, number, number])[] | null): [number, number] | null {
  if (!map || points?.length !== map.points) return null;
  let lo = Infinity, hi = -Infinity;
  for (const [, , z] of points) { if (z < lo) lo = z; if (z > hi) hi = z; }
  return Number.isFinite(lo) && Number.isFinite(hi) ? [lo, hi] : null;
}
export const signedZ = (v: number, inch: boolean): string => `${v < 0 ? "−" : "+"}${fmtNum(Math.abs(v), inch ? 4 : 3)}`;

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
