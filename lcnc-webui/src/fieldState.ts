// A form field against the server (P5-2 a, plan v6 — Codex R440/R441; since
// package 5a read from the section's saves, sectionSave.ts; operator
// 2026-11-21/24): neutral (the server holds its value), a DRAFT (changed
// here, not held yet) or REFUSED (the server refused exactly this change).
//
// The identity is the CHANGE, not the value: a late refusal of the first 50
// never marks the second 50, and another field's save neither sets nor clears
// a field's refusal. Neutral is decided by the server's picture alone (an
// equal held value), never by an ack. A refusal for the writer's ARM is no
// refused field (operator 2026-11-24: never a red bar about arming).
import { savesVersion, sectionSave } from "./confirmedSaves";
import { stableJson } from "./settingsSaveStatus";

/** `changed`: a dialog's own form against what it was opened on (the tool
 *  editor) — it says nothing about the server. */
export type FieldState = "draft" | "refused" | "changed" | null;
/** The state in words, for a control's description — the ONE source. */
export const STATE_WORDS = { draft: "Not saved yet", refused: "Not saved — refused", changed: "Changed" } as const;
/** A carrier's class and description: the words stand once in the page
 *  (FloatingOverlays.vue), so no state adds an element anywhere. */
export const stateWordId = (s: Exclude<FieldState, null>): string => `fs-word-${s}`;
export function stateAttrs(s: FieldState | undefined): { class?: string; "aria-describedby"?: string } {
  return s ? { class: `fs-${s}`, "aria-describedby": stateWordId(s) } : {};
}

const same = (a: unknown, b: unknown) => Object.is(a, b) || stableJson(a) === stableJson(b);

/** Each field of `form` against what the server HOLDS of the section
 *  (`held`, fallbacks merged in). `form` is what the controls show now — a
 *  form read again only with `settingsVersion` misses the entry itself
 *  (Codex R792 MT792-02). `typing`: a field whose text is not handed over
 *  yet — never refused: the refusal was for another entry. Reactive. */
export function fieldStates(section: string, form: object, held: object, typing: string | null = null): Record<string, FieldState> {
  void savesVersion.value;
  const save = sectionSave(section);
  const h = held as Record<string, unknown>;
  const out: Record<string, FieldState> = {};
  for (const [k, v] of Object.entries(form)) {
    out[k] = same(v, h[k]) ? null : k !== typing && save?.refused(k) != null ? "refused" : "draft";
  }
  return out;
}

/** Each member of a field that is a map (key bindings, pad buttons), both maps
 *  complete and normalised. The map is saved as ONE field: every member that
 *  differs went out together and shares its state. Reactive. */
export function memberStates(section: string, field: string, form: object, held: object): Record<string, FieldState> {
  const state = fieldStates(section, { [field]: form }, { [field]: held })[field]!;
  const f = form as Record<string, unknown>, h = held as Record<string, unknown>;
  return Object.fromEntries([...new Set([...Object.keys(f), ...Object.keys(h)])]
    .map(k => [k, same(f[k], h[k]) ? null : state]));
}

/** Each field of a dialog's form against what the dialog was opened on. */
export function changedStates(form: object, opened: object): Record<string, FieldState> {
  const o = opened as Record<string, unknown>;
  return Object.fromEntries(Object.entries(form).map(([k, v]) => [k, same(v, o[k]) ? null : "changed"]));
}

/** Why a change of the section is not saved (null: none) — `red`: the server
 *  refused it, another writer's value took its place or no answer came; else
 *  it only waits for a new entry. Reactive. */
export function sectionRefusal(section: string): { why: string; red: boolean } | null {
  void savesVersion.value;
  const save = sectionSave(section);
  const why = save?.reason() ?? null;
  return why === null ? null : { why, red: save!.status()?.state === "error" };
}
