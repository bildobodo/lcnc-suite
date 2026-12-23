// What the machine holds of the probing values (P5-2 c, plan v6; texts by the
// operator 2026-11-23/24; package 5b): ONE line in Probing and one in Settings
// › Probing. The machine's half compares the gateway's booking
// (`probe_booking`) with the values the next job SENDS (probeJob.ts) — over
// EVERY key that job writes; the first half names their source: what the
// server holds ("Saved"), the defaults where it holds none, or an own input
// not saved yet, which counts as shown. A setting of Settings › Probing that
// is open or refused is named instead: the job runs without it. A machine
// that holds another value is never "on the machine" (Codex R470 MT-I40).
// Pure.
import type { FieldState } from "./fieldState";

export interface ProbeBookingEntry {
  value: number | null;
  /** null: only a refused write is known of it. */
  outcome: "applied" | "read" | "unknown" | null;
  /** When it was booked, ms. */
  t: number;
  job?: string | null;
  /** A value whose write was refused before it began. */
  refused?: number;
}
export interface ProbeBooking { version: number; keys: Record<string, ProbeBookingEntry> }

/** Where the job's values stand with the server. */
export type FormValues = "saved" | "draft" | "defaults";
export type ProbeMachineState =
  | { kind: "unread" }                                  // no server settings or no booking on this connection yet
  | { kind: "machine"; at: number; values: FormValues } // every value applied or read back, equal
  | { kind: "unknown"; values: FormValues }             // a value the machine may hold otherwise
  | { kind: "partly"; values: FormValues }              // some taken, some refused: the next probe writes the rest
  | { kind: "next"; values: FormValues };               // the next probe writes it

const six = (v: number) => Number(v.toFixed(6));   // the number a parameter MDI sends

/** Where the job's values come from: `draft` = an own input of it is not held
 *  by the server yet. */
export function valuesSource(stored: boolean, own: readonly FieldState[]): FormValues {
  return own.some(Boolean) ? "draft" : stored ? "saved" : "defaults";
}

/** `vars`: what the next job sends — null before the server's settings were
 *  read on this connection. */
export function probeMachineState(vars: Record<string, number> | null, values: FormValues,
                                  booking: ProbeBooking | null | undefined): ProbeMachineState {
  if (!vars || !booking) return { kind: "unread" };
  let at = 0, unknown = false, taken = 0, refused = 0, other = 0;
  for (const [k, v] of Object.entries(vars)) {
    const e = booking.keys[k];
    if (e?.outcome === "unknown") { unknown = true; continue; }
    if (e && (e.outcome === "applied" || e.outcome === "read") && e.value !== null && six(e.value) === six(v)) {
      taken++; at = Math.max(at, e.t);
    } else if (e?.refused !== undefined && six(e.refused) === six(v)) refused++;
    else other++;
  }
  if (unknown) return { kind: "unknown", values };
  if (taken && !refused && !other) return { kind: "machine", at, values };
  if (taken && refused && !other) return { kind: "partly", values };
  return { kind: "next", values };
}

const two = (n: number) => String(n).padStart(2, "0");
/** The booking's time of day, as the clock on the wall shows it. */
export function timeOfDay(ms: number): string {
  const d = new Date(ms);
  return `${two(d.getHours())}:${two(d.getMinutes())}`;
}

const STAND: Record<FormValues, string> = { saved: "Saved", draft: "Not saved yet", defaults: "Defaults" };

export function probeMachineText(s: ProbeMachineState): string {
  if (s.kind === "unread") return "Machine state not read yet";
  const stand = STAND[s.values];
  switch (s.kind) {
    case "machine": return `${stand} · on the machine · ${timeOfDay(s.at)}`;
    case "unknown": return `${stand} · machine value unknown`;
    // a draft's line is the longest: it says the state alone, or it ran out of the narrow pane
    case "partly": return `${stand} · partly on the machine${s.values === "draft" ? "" : " · next probe writes it"}`;
    case "next": return `${stand} · the next probe writes ${s.values === "defaults" ? "them" : "it"}`;
  }
}

/** A setting of Settings › Probing is open or refused: what a job runs with. */
export function settingsOpenText(stored: boolean): string {
  return `Probe settings not saved — the ${stored ? "saved ones" : "defaults"} apply`;
}

/** The section's ONE line: a refusal reason, else what the machine holds. */
export function probeSectionLine(refusal: { why: string; red: boolean } | null, machine: ProbeMachineState): { text: string; refused: boolean } {
  return refusal ? { text: `Not saved: ${refusal.why}`, refused: refusal.red } : { text: probeMachineText(machine), refused: false };
}
