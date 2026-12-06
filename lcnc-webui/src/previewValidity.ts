// M1 (machine day 2026-12-05; Codex R585 MT-I95 … R590): is the
// publication ON SCREEN current for the active load? ONE rule for the drawn
// path, the collision check, the simulation and the start's page check.
//
// The page keeps, PER LOAD and independent of what it shows, the BOUND of
// what it was told is invalid: the highest version a failed attempt could
// not replace (`preview_failed.version`) or the gateway named invalid
// (`preview_invalid.version`). A load's versions only grow (the gateway's
// preview_version), so a shown version is invalid while it is AT OR BELOW
// that bound — an older page behind the server (R589), the very version
// arriving late after the markers are gone (R590), the old bytes while the
// replacement fetches or fails (R587) — and current once ABOVE it: a
// replacement adopted, even before the status that still names the old
// failure (R588). The gateway dropping its markers proves nothing on the
// page. The one other release is a verify-same naming exactly a version
// (`preview_revalidated`) at the bound: that version is current again until
// a later report covers it anew. A load's FIRST failed parse (version null)
// sets no bound: while nothing is shown there is no current preview, its
// later first success is current. Another load starts afresh — only
// another NON-null one: a frame without an active load (a closed
// connection, the load window) keeps the memory. The path of ANOTHER load
// still on screen while the active load's attempt failed is not current
// either: the machine day's case (the previous program drawn, the 21 MB
// load's first parse failing).
import { computed, ref, watch } from "vue";
import { activeProgramId, previewFailed, previewInvalid, previewRevalidated, viewerGcode } from "./lcncWs";

export interface Shown { programId: string; version: number }

export interface ValidityInputs {
  active: string | null;
  shown: Shown | null;
  /** previewFailed: its load and the version it failed to replace (null: none existed) */
  failed: { programId: string; version: number | null } | null;
  invalid: Shown | null;             // previewInvalid
  revalidated: Shown | null;         // previewRevalidated
}

/** What the page holds for the active load. */
export interface Memory {
  programId: string;
  /** the highest version reported invalid; null: none */
  bound: number | null;
  /** a verify-same named exactly this version (at the bound) current again; null: none */
  revalidated: number | null;
}

/** The page's memory after one status / view change. Pure. */
export function stepMemory(prev: Memory | null, i: ValidityInputs): Memory | null {
  const active = i.active;
  if (!active) return prev;                                   // no load named: keep what is known
  const m: Memory = prev && prev.programId === active ? { ...prev } : { programId: active, bound: null, revalidated: null };
  const report = (v: number) => {
    if (m.bound === null || v > m.bound) m.bound = v;
    if (m.revalidated !== null && v >= m.revalidated) m.revalidated = null;   // reported again: no longer revalidated
  };
  if (i.failed && i.failed.programId === active && i.failed.version !== null) report(i.failed.version);
  if (i.invalid && i.invalid.programId === active) report(i.invalid.version);
  const rv = i.revalidated;
  if (rv && rv.programId === active && m.bound !== null && rv.version >= m.bound
      && !(i.failed && i.failed.programId === active && i.failed.version !== null && i.failed.version >= rv.version)
      && !(i.invalid && i.invalid.programId === active && i.invalid.version >= rv.version))
    m.revalidated = rv.version;
  return m;
}

/** Is the shown publication not current? Pure. */
export function shownInvalidNow(m: Memory | null, i: ValidityInputs): boolean {
  if (!i.active) return false;
  // nothing of the active load shown (nothing, or another load's path):
  // no current preview while the active load's attempt failed
  if (!i.shown || i.shown.programId !== i.active) return i.failed?.programId === i.active;
  const s = i.shown;
  if (!m || m.programId !== i.active || m.bound === null) return false;
  if (s.version > m.bound) return false;                      // a later replacement: current
  return !(m.revalidated !== null && s.version === m.revalidated);
}

const shown = computed<Shown | null>(() => {
  const g = viewerGcode.value;
  return g?.programId && typeof g.publishedVersion === "number" ? { programId: g.programId, version: g.publishedVersion } : null;
});
const inputs = computed<ValidityInputs>(() => ({
  active: activeProgramId.value, shown: shown.value,
  failed: previewFailed.value ? { programId: previewFailed.value.programId, version: previewFailed.value.version } : null,
  invalid: previewInvalid.value, revalidated: previewRevalidated.value,
}));
const memory = ref<Memory | null>(null);
watch(inputs, (i) => {
  const next = stepMemory(memory.value, i);
  const cur = memory.value;
  if (!next !== !cur || (next && cur && (next.programId !== cur.programId || next.bound !== cur.bound
      || next.revalidated !== cur.revalidated))) memory.value = next;
}, { immediate: true });

/** True: what the view shows of the active load is not current (M1). */
export const shownPreviewInvalid = computed<boolean>(() => shownInvalidNow(memory.value, inputs.value));
