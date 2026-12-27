/** What the dialog that switches the compensation on says of the map (surfaceMap.ts). */
import { fmtNum, fmtQty } from "./format";
import { g5xLabel } from "./wcs";
import type { SurfaceMap } from "./surfaceMap";
import type { Coverage } from "./surfaceProgram";

export const signedZ = (v: number, inch: boolean): string => `${v < 0 ? "−" : "+"}${fmtNum(Math.abs(v), inch ? 4 : 3)}`;

/** The heights the scan measured — not what Z will do: the interpolation may
 *  pass them, and Z moves from where it stands (Codex R829 MT-I329). */
export const measuredZ = (map: SurfaceMap, inch: boolean): string => `${signedZ(map.z[0], inch)} … ${signedZ(map.z[1], inch)}`;

/** The program loaded runs past the scanned area: the map says nothing of the
 *  part there. */
export const BESIDE_MAP = "The program cuts beside the scanned area — scan again";
/** … or nobody can say: its path is not here, or only its beginning. */
export const UNKNOWN_MAP = "Not known whether the program stays in the scanned area";

/** Said from this on (machine units: below what a zero is set to). */
const MOVED = 0.0005;

/** What the operator should know before the map moves Z: nothing in the usual
 *  case (scanned just now, the zero as it was, the program within the scan).
 *  `zeroZ`: the Z zero now, G92 included; null = not read. `cover`: the
 *  loaded program against the scanned area; left out = not asked. */
export function mapNotes(map: SurfaceMap, now: { fixture: number | null; zeroZ: number | null; cover?: Coverage }, unit: string): string[] {
  const out: string[] = [];
  if (now.cover === "beside") out.push(`${BESIDE_MAP}.`);
  else if (now.cover === "unknown" || now.cover === "waits") out.push(`${UNKNOWN_MAP}.`);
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
