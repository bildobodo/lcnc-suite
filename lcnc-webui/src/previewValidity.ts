// M1 (machine day 2026-12-05; Codex R585 MT-I95, R586, R587): is the
// publication ON SCREEN current for the active load? ONE rule for the drawn
// path, the collision check, the simulation and the start's page check.
//
// The page HOLDS what it learned about the version it shows: once that
// version is known invalid — a parse attempt of the active load failed to
// replace exactly it (`preview_failed`'s `version`) or the gateway names it
// the publication an attempt failed to replace (`preview_invalid`) — it
// stays invalid ON THE PAGE until
// the page shows another version (a replacement actually adopted, or another
// load) or a verify-same names exactly that version (`preview_revalidated`).
// The gateway clearing its own marker at a new publication proves nothing
// about the bytes still on screen: the new version may still be fetching,
// or its download may fail (Codex R587). A failure is bound to the version
// it failed to replace, never to the load alone: it covers that version AND
// every older one of the same load (a page still behind the server shows
// an older one — Codex R589), never a NEWER one — a replacement adopted
// before the status that still names the old failure is current (Codex
// R588). A load's versions only grow (the gateway's preview_version). A
// load's FIRST failed parse (version null) marks nothing shown — only "no
// current preview" while nothing is shown.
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

const same = (a: Shown | null, b: Shown | null) => !!a && !!b && a.programId === b.programId && a.version === b.version;
/** Does the record `a` (a failure's or the invalid version) cover the shown
 *  `s`: the same load, `s` that version or an older one? */
const covers = (a: Shown | null, s: Shown | null) => !!a && !!s && a.programId === s.programId && s.version <= a.version;

/** The page's memory of an invalid shown version after one step. Pure. */
/** The failure as a Shown — only where it names a version. */
const failedShown = (i: ValidityInputs): Shown | null =>
  i.failed && i.failed.version != null ? { programId: i.failed.programId, version: i.failed.version } : null;

export function stepKnownInvalid(prev: Shown | null, i: ValidityInputs): Shown | null {
  let k = prev;
  // released: the page shows another version, or a verify-same names it
  if (k && !same(k, i.shown)) k = null;
  if (k && same(k, i.revalidated) && !covers(i.invalid, k) && !covers(failedShown(i), k)) k = null;
  // learned: a failure or the invalid record covering what is shown
  if (i.shown && i.shown.programId === i.active && (covers(failedShown(i), i.shown) || covers(i.invalid, i.shown)))
    k = { ...i.shown };
  return k;
}

/** Is the shown publication not current? Pure. */
export function shownInvalidNow(known: Shown | null, i: ValidityInputs): boolean {
  if (!i.active) return false;
  if (i.failed?.programId === i.active && (!i.shown || covers(failedShown(i), i.shown))) return true;
  return same(known, i.shown) && i.shown!.programId === i.active;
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
const knownInvalid = ref<Shown | null>(null);
watch(inputs, (i) => {
  const next = stepKnownInvalid(knownInvalid.value, i);
  if (!same(next, knownInvalid.value) && (next !== null || knownInvalid.value !== null)) knownInvalid.value = next;
}, { immediate: true });

/** True: what the view shows of the active load is not current (M1). */
export const shownPreviewInvalid = computed<boolean>(() => shownInvalidNow(knownInvalid.value, inputs.value));
