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

export type FieldState = "draft" | "refused" | null;

const same = (a: unknown, b: unknown) => Object.is(a, b) || stableJson(a) === stableJson(b);

/** Each field of `form` against what the server HOLDS of the section
 *  (`held`, fallbacks merged in). Reactive. */
export function fieldStates(section: string, form: object, held: object): Record<string, FieldState> {
  void savesVersion.value;
  const save = sectionSave(section);
  const h = held as Record<string, unknown>;
  const out: Record<string, FieldState> = {};
  for (const [k, v] of Object.entries(form)) {
    out[k] = same(v, h[k]) ? null : save?.refused(k) != null ? "refused" : "draft";
  }
  return out;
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
