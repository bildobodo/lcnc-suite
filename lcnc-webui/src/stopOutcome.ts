// The banner Abort's answer AT the button (central Abort, plan v1 §3.4 +
// v2 §4 + §7; Codex R505 / R506): what a press's own request did NOT prove,
// in words ≤ 60 characters — nothing at all for a written stop (the banner
// shows what the controller then reports; a reply proves the NML write,
// never standstill). ONE channel per trigger: the hint at the control.
import type { StopOutcome } from "./lcncWs";

export const STOP_OUTCOME_WORDS = {
  /** nothing went to the gateway: the socket was closed, or no worker */
  notSent: "Not sent — no connection to the gateway",
  /** sent (or its send failed) and no reply in time: the effect is unknown */
  noReply: "No reply from the gateway — press E-Stop if it moves",
  /** the gateway's write failed or it refused (its reply said so) */
  notTaken: "Abort not taken — press E-Stop if it still moves",
  /** joined a pending Abort past its origin bound: queued, no outcome of its
   *  own will follow (R506 Q2-C2 — never "ok") */
  joined: "Abort queued — outcome not reported",
} as const;

export function stopOutcomeText(o: StopOutcome): string | null {
  switch (o.kind) {
    case "ok": return null;
    case "not_sent": return STOP_OUTCOME_WORDS.notSent;
    case "no_reply": return STOP_OUTCOME_WORDS.noReply;
    case "joined": return STOP_OUTCOME_WORDS.joined;
    case "refused": return STOP_OUTCOME_WORDS.notTaken;
  }
}

/** The LATEST press owns the button's answer (plan v2 §4): each press takes
 *  a number at its release; an outcome is shown only while its press is
 *  still the newest — an older press's late outcome never replaces it. */
export function latestPress(): { begin(): number; isLatest(n: number): boolean } {
  let seq = 0;
  return { begin: () => ++seq, isLatest: (n: number) => n === seq };
}
