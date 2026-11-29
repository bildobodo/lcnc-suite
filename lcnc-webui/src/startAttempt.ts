// ONE start attempt at a time, owned from its SEND (start message, plan v2
// §4.1 / v3 §D.4, Codex R502 MT502-04, R504 points 5–6). A start from idle
// (Start, Step, Run from line — the button, Space and the gamepad alike)
// goes out through `request`; the gateway answers ok, an error, or `ask`
// (the start question). States:
//
//   idle ─send→ awaiting ─ask→ asking ─press→ submitting ─ok→ started
//          awaiting/submitting ─ok rfl:"accepted"→ sequence ─rfl_status→ started | refused
//          awaiting/submitting ─error→ refused, ─no reply→ no_reply
//          asking ─Cancel→ cancelled; any live state ─program/connection/run→ superseded
//
// A gesture during awaiting/submitting/sequence sends nothing; in asking the
// open dialog is the only way on. A reply counts only for the attempt's
// latest send on the same connection (and, an ask, its program and action);
// a late reply after a terminal state changes nothing. No reply within the
// bound: the outcome is unknown, said, never retried. Pure but for the
// injected deps (send, awaitReply, clock) — the state is a Vue shallowRef.
import { shallowRef, type ShallowRef } from "vue";
import type { ConsentKind, StartAction, StartAsk } from "./startCheck";

export type AttemptState = "awaiting" | "asking" | "submitting" | "sequence"
  | "started" | "refused" | "cancelled" | "no_reply" | "superseded";

export interface Attempt {
  id: number;
  state: AttemptState;
  action: StartAction;
  /** The frozen command (Run from line: the whole confirmed job) — every
   *  send of this attempt carries exactly it, plus attempt, claim, consent. */
  base: Record<string, unknown>;
  programId: string | null;
  /** The connection the attempt was sent on (connKey); another one ends it. */
  conn: string | null;
  reqId: string | null;
  ask: StartAsk | null;
  seqId: number | null;
  /** Why it ended (refused / superseded / no_reply), the gateway's words. */
  error: string | null;
  /** The ground changed while a send of it was on its way (a program change,
   *  a run that began — Codex R517 MT-I55): its own ok / accepted still
   *  decides, a QUESTION it brings back is about the old ground. */
  overtaken: string | null;
  /** The sent run record known when this attempt was sent (its id; null:
   *  none) — that run is no new event for it (Codex R524). */
  knownRunId: number | null;
}

/** An `rfl_status` as the status carries it. */
export interface RflStatusLite { phase: string; ok: boolean; error?: string; seq_id?: number; attempt?: number | null }

export interface StartAttemptDeps {
  /** fire(): the req_id, or null when nothing was sent (gate, latch). */
  send(cmd: Record<string, unknown>): string | null;
  awaitReply(reqId: string, ms: number): Promise<Record<string, unknown> | null>;
  connKey(): string | null;
  activeProgramId(): string | null;
  /** The page's claim of its own check at THIS moment (`check`). */
  claim(): Record<string, unknown>;
  /** The terminal states a caller reports (message center). */
  report?(a: Attempt): void;
  /** The id of the run record the status shows SENT now (null: none) — the
   *  run known at a send (Codex R524). */
  knownRunId?(): number | null;
}

/** The question an Abort or E-Stop voided (R505 S3), at the start control. */
export const VOIDED_WORDS = "Aborted — press Start again";

/** How long a start's reply may take before its outcome is unknown. */
export const START_REPLY_MS = 10_000;

const LIVE: ReadonlySet<AttemptState> = new Set(["awaiting", "asking", "submitting", "sequence"]);
const SENT: ReadonlySet<AttemptState> = new Set(["awaiting", "submitting"]);

export function createStartAttempts(deps: StartAttemptDeps) {
  const current: ShallowRef<Attempt | null> = shallowRef(null);
  let seq = 0;
  /** The last rfl_status seen — a sequence's status may come BEFORE its
   *  `accepted` reply (R504 point 6): evaluated once the seq_id is known. */
  let lastRfl: RflStatusLite | null = null;

  const set = (a: Attempt, patch: Partial<Attempt>) => {
    if (current.value?.id !== a.id) return;
    const next = { ...current.value, ...patch };
    current.value = next;
    if (!LIVE.has(next.state)) deps.report?.(next);
  };
  const live = () => !!current.value && LIVE.has(current.value.state);

  function emit(a: Attempt, extra: Record<string, unknown>): void {
    const cmd = { ...a.base, attempt: a.id, check: deps.claim(), ...(a.programId ? { program_id: a.programId } : {}), ...extra };
    const reqId = deps.send(cmd);
    if (!reqId) { set(a, { state: "refused", reqId: null, error: "not sent" }); return; }
    set(a, { reqId });
    void deps.awaitReply(reqId, START_REPLY_MS).then(r => onReply(a.id, reqId, r));
  }

  /** A start gesture. Returns what happened to it: "sent", or why nothing
   *  was sent ("pending" — an attempt is on its way, "asking" — the open
   *  question is the way on). */
  function request(action: StartAction, base: Record<string, unknown>): "sent" | "pending" | "asking" {
    const c = current.value;
    if (c && c.state === "asking") return "asking";
    if (c && LIVE.has(c.state)) return "pending";
    const a: Attempt = { id: ++seq, state: "awaiting", action, base: { ...base }, programId: deps.activeProgramId(),
                         conn: deps.connKey(), reqId: null, ask: null, seqId: null, error: null, overtaken: null,
                         knownRunId: deps.knownRunId?.() ?? null };
    current.value = a;
    emit(a, {});
    return "sent";
  }

  /** The dialog's action: the consent it shows (null: an ordinary start). */
  function confirm(kind: ConsentKind | null): void {
    const a = current.value;
    if (!a || a.state !== "asking" || !a.ask) return;
    set(a, { state: "submitting" });
    emit(current.value!, kind ? { consent: { ask_id: a.ask.ask_id, kind } } : {});
  }

  function cancel(): void {
    const a = current.value;
    if (a && a.state === "asking") set(a, { state: "cancelled" });
  }

  /** The program changed, or a PROGRAM run began — a run record that turned
   *  SENT, by its identity, even when seen only at idle (App's programRunId →
   *  `runSent`, which leaves out the run known at the send and another
   *  connection's view; Codex R524). An open question is about another ground —
   *  it closes. A SENT start's own reply decides its outcome (never a watcher:
   *  ok / accepted — the run that began may be its own, R504 point 6), but
   *  the change is RECORDED: a question that reply brings back is about the
   *  old ground and opens nothing (Codex R517 MT-I55). */
  function supersede(why: string): void {
    const a = current.value;
    if (!a) return;
    if (a.state === "asking") set(a, { state: "superseded", error: why });
    else if (SENT.has(a.state) && !a.overtaken) set(a, { overtaken: why });
  }

  /** A run record turned SENT (App: its identity — even when the frame shows
   *  the interpreter idle again, a short foreign run or `sending` → `sent`
   *  both at idle, Codex R524): a PROGRAM run began. The run known when this
   *  attempt was sent is no new event; another connection's view counts for
   *  nothing (the attempt ends by its own path there). Then as `supersede`:
   *  an open question closes, a SENT start records it — its own ok /
   *  accepted still decides (the run may be its own, R504 point 6). */
  function runSent(id: number): void {
    const a = current.value;
    if (!a || deps.connKey() !== a.conn || a.knownRunId === id) return;
    supersede("a run began");
  }

  /** The interpreter left idle — ANY reason, MDI included. An open question
   *  closes, as ever. A SENT start records nothing (Codex R522 MT-I64): its
   *  own preparation writes MDI (the skip flag, the toolsetter values) before
   *  the record and the AUTO write, and their question stays this start's; a
   *  busy interpreter alone is no proof of a foreign run — a program run is
   *  (`supersede`). */
  function machineBusy(why: string): void {
    const a = current.value;
    if (a && a.state === "asking") set(a, { state: "superseded", error: why });
  }

  /** The connection ended: an open question closes; a SENT start's outcome
   *  is unknown — said, never retried (MT502-04). */
  function connectionLost(): void {
    const a = current.value;
    if (!a || !live()) return;
    if (a.state === "asking") set(a, { state: "superseded", error: "connection lost" });
    else set(a, { state: "no_reply", error: "connection lost" });
  }

  function onReply(id: number, reqId: string, r: Record<string, unknown> | null): void {
    const a = current.value;
    if (!a || a.id !== id || a.reqId !== reqId || !SENT.has(a.state)) return;   // a late or foreign reply
    if (deps.connKey() !== a.conn) { set(a, { state: "superseded", error: "connection changed" }); return; }
    if (r === null) { set(a, { state: "no_reply", error: "no reply" }); return; }
    if (r.attempt !== undefined && r.attempt !== a.id) return;
    if (r.ok === true) {
      if (r.rfl === "accepted" && typeof r.seq_id === "number") {
        set(a, { state: "sequence", seqId: r.seq_id });
        if (lastRfl) onRflStatus(lastRfl);   // a status that came before the reply
        return;
      }
      set(a, { state: "started" });
      return;
    }
    const ask = r.ask as StartAsk | undefined;
    if (ask && typeof ask === "object" && typeof ask.ask_id === "number") {
      if (ask.attempt !== a.id || ask.program_id !== a.programId || ask.action !== a.action) {
        set(a, { state: "refused", error: "the question names another start" });
        return;
      }
      // the ground moved while this send was on its way (Codex R517 MT-I55):
      // a question — and above all the run from line's automatic consent —
      // only on the ground it was sent on. An ask means this start's AUTO was
      // not written (its own preparation may have run MDI — no run, R522
      // MT-I64), so a PROGRAM run that began meanwhile is not its own
      const moved = a.overtaken ?? (deps.activeProgramId() !== a.programId ? "program changed" : null);
      if (moved) { set(a, { state: "superseded", error: moved }); return; }
      // Run from line (v3 §D.1, Codex R503 Q-C7): the dialog's hold already
      // authorised the unchecked run of exactly this job — an ask AT THE
      // ENTRY that names it is answered once, with the identical job
      if (a.action === "rfl" && a.state === "awaiting" && ask.at === "entry" && ask.offers.includes("unchecked")
          && ask.version === a.base.version && ask.start_line === a.base.line) {
        set(a, { state: "submitting", ask });
        emit(current.value!, { consent: { ask_id: ask.ask_id, kind: "unchecked" } });
        return;
      }
      set(a, { state: "asking", ask });
      return;
    }
    set(a, { state: "refused", error: typeof r.error === "string" ? r.error : "refused" });
  }

  /** `start_ask_voided` (Codex R505 S3): an Abort or E-Stop voided the
   *  gateway's open ask. Only the MATCHING attempt and ask close — a late
   *  frame closes no fresh question; a sent consent of it is answered by a
   *  reply this attempt no longer takes (it cannot reopen). A hold still
   *  running sends nothing: `confirm` needs `asking`. */
  function onVoided(askId: number, attempt: number): void {
    const a = current.value;
    if (!a || a.id !== attempt || !a.ask || a.ask.ask_id !== askId) return;
    if (a.state === "asking" || a.state === "submitting") set(a, { state: "superseded", error: VOIDED_WORDS });
  }

  /** Every rfl_status the status carries (statusStore). */
  function onRflStatus(st: RflStatusLite): void {
    lastRfl = st;
    const a = current.value;
    if (!a || a.state !== "sequence" || st.seq_id !== a.seqId) return;
    if (st.phase === "running") set(a, { state: "started" });
    else if (st.ok === false) set(a, { state: "refused", error: st.error || st.phase });
  }

  return { current, request, confirm, cancel, supersede, runSent, machineBusy, connectionLost, onRflStatus, onVoided };
}

export type StartAttempts = ReturnType<typeof createStartAttempts>;
