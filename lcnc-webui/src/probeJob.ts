// What a probing job runs with (package 5b, Codex R779 Q779-1/-2): built ONCE
// at the press, by one function for the grids, the calibration and the scan —
// and the machine line compares the same values. The ten settings every
// procedure shares live in Settings › Probing and count as the SERVER holds
// them (an open or refused entry there never reaches the machine); the
// procedure's own inputs count as shown; the two switches only where they
// act (probeViews.ts).
import type { ProbeDefaults } from "./defaults";
import { PROBE_COMMON_FIELDS } from "./probeFields";
import { PROBE_SWITCHES, ROTATION_ROUTINES, type ProbeView } from "./probeViews";
import { PROBE_VAR_FIELDS, SCAN_VAR_FIELDS, calibrationVarMap, probeVarMap, surfaceVarMap } from "./probeVars";

/** `routine`: the cell pressed — none for the machine line, which speaks for
 *  the procedure. `calAxis`: Calibrate's axis choice (#3036). */
export interface ProbeJob { view: ProbeView; routine?: string; calAxis?: number }

/** The fields of Settings › Probing. */
export const PROBE_SETTING_KEYS: ReadonlySet<string> = new Set(PROBE_COMMON_FIELDS.map(f => f.key));

export const SETTINGS_UNREAD_REASON = "Settings not read yet — try again";

/** The values of `job`: `held` = the section as the server confirmed it (its
 *  defaults where it holds none), `form` = what the procedure shows. */
export function probeJobVars(job: ProbeJob, held: ProbeDefaults, form: ProbeDefaults): Record<string, number> {
  const settings = Object.fromEntries([...PROBE_SETTING_KEYS].map(k => [k, held[k as keyof ProbeDefaults]]));
  const { autoZero, ...p } = { ...form, ...settings } as ProbeDefaults;
  if (job.view === "surface") return surfaceVarMap(p);
  const acts = PROBE_SWITCHES[job.view];
  const mode = acts.autoZero && autoZero ? 0 : 1;
  if (mode === 1 || !acts.setRotation || (job.routine !== undefined && !ROTATION_ROUTINES.has(job.routine))) p.wcoRotation = 0;
  return job.view === "cal" ? calibrationVarMap(p, mode, job.calAxis ?? 0) : probeVarMap(p, mode);
}

/** An own input this procedure SENDS — never one of Settings', never another
 *  procedure's (Codex R786 MT-I271: an open scan corner is no draft of
 *  Outside). */
export function actsOnJob(view: ProbeView, field: string | undefined): boolean {
  if (field === undefined || PROBE_SETTING_KEYS.has(field)) return false;
  if (field === "autoZero") return PROBE_SWITCHES[view].autoZero;
  if (field === "wcoRotation") return PROBE_SWITCHES[view].setRotation;
  return Object.values(view === "surface" ? SCAN_VAR_FIELDS : PROBE_VAR_FIELDS).includes(field);
}
/** …and that makes the job another one than the server's values would: Set
 *  Rotation changes nothing while Auto Zero is off. */
export function changesJob(job: ProbeJob, field: string, held: ProbeDefaults, form: ProbeDefaults): boolean {
  if (!actsOnJob(job.view, field)) return false;
  const with_ = probeJobVars(job, held, form), without = probeJobVars(job, held, { ...form, [field]: held[field as keyof ProbeDefaults] });
  return Object.keys(with_).some(k => with_[k] !== without[k]);
}
