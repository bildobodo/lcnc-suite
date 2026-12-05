// One passive row per Start / Pause / Resume / Abort the PAGE sends or a
// tap on its button that sent nothing (plan guided v2 §1, v3 §4; Codex
// R562 MT562-02, R563, R566 MT-I84) — `browser.action`, always on, the same
// in a baseline and a check. Times on the perf rows' clock (guidedMarks
// `pageClock`):
//
//   t_down / t_up — the CONCRETE gesture that dispatched the command: the
//                   button's pointerdown / pointerup (or pointercancel) of
//                   the pointer whose click or hold-fire ran the handler
//                   (`dispatchFromControl`, called by MachineBtn around its
//                   handler) — never a press guessed by time; a cancelled or
//                   disabled press is never bound; a command without such a
//                   dispatch (a key, the gamepad) has no press (`via`);
//   t_fire        — the command handed to the transport (`send` / `sendStop`);
//   t_sent_seen   — the page's RECEIPT of the WS worker's `sent` frame for
//                   that req_id (a receipt, never the send time);
//   t_reply       — the gateway's reply to that req_id received;
//   t_status      — the flush that ADOPTS the first status showing the
//                   effect AFTER the fire — of the same connection, of the
//                   matching run (pause / resume / abort: the run the page
//                   knew at the fire — of an MDI motion, no run at the fire
//                   nor now and the task in MDI; start: a NEW run record,
//                   sent, in AUTO) and of a publication the page had not received at
//                   the fire — with its publication `gen` / `t_pub` and the
//                   latest publication received before it (`prev_*`: the
//                   poller reads a publication's status only after the
//                   previous one was published — the recording's lower
//                   bound); `status2` the next adopted status of a later
//                   publication still showing it (its own lower bound is the
//                   first one's publication — the evaluator decides with the
//                   clock relation whether an observation was recorded after
//                   the fire).
//
// The row goes out once its lifecycle is complete: the outcome decided AND
// the bound press released or cancelled (a hold fires while held; its row
// waits for the release, at most RELEASE_WAIT_MS — then it says so). A tap
// whose command was not sent (a closed gate, a hold let go early) is
// `not_fired`; a send the transport did not take `unsent` / `dropped` /
// `send_failed`; no reply or no effect within FINISH_MS is said as such. The
// driver's own commands go through no page and can never fill a row. That an
// effect was CAUSED by this tap is beyond these data (a natural end, another
// client's command) — the evaluator says so.
//
// Fire-and-forget: every hook is called AFTER the command was handed over,
// inside a try/catch — nothing here delays, merges or awaits a stop.
import { emitTelemetry } from "./ws/telemetry";
import { nextMarkSeq, pageClock } from "./guidedMarks";
import { INTERP_IDLE, INTERP_PAUSED, INTERP_READING, INTERP_WAITING, TASK_MODE_AUTO, TASK_MODE_MDI } from "./lcnc";
import { connectionEpoch, onStatusAdopted, runBasis, status } from "./ws/statusStore";

export type ActionName = "start" | "pause" | "resume" | "abort";
/** The commands a row is kept for. */
export const ACTION_OF_CMD: Readonly<Record<string, ActionName>> = {
  cycle_start: "start", cycle_pause: "pause", cycle_resume: "resume", abort: "abort",
};
/** The catalog's button types (MachineBtn `data-control`) of those actions. */
export const ACTION_OF_CONTROL: Readonly<Record<string, ActionName>> = {
  start: "start", startAsk: "start", pause: "pause", resume: "resume", abort: "abort", bannerAbort: "abort",
};
/** A record ends this long after its fire without reply and effect. */
export const FINISH_MS = 10_000;
/** A decided row waits this long for its bound press's release. */
export const RELEASE_WAIT_MS = 30_000;
/** An unbound press says `not_fired` this long after its release. */
const PRESS_BIND_MS = 1500;

const r1 = (x: number | null | undefined) => (x == null ? null : Math.round(x * 10) / 10);

export interface StatusLike { data?: Record<string, any>; trip_basis?: { gen?: unknown; t_pub?: unknown } }
interface RunLike { id: number; state: string }

/** Does this status show the action's effect? (start / resume: running —
 *  a start in AUTO, never an MDI preparation) */
export function showsEffect(action: ActionName, st: StatusLike | null | undefined): boolean {
  const d = st?.data;
  if (!d) return false;
  const interp = d.interp_state;
  const paused = d.paused ?? interp === INTERP_PAUSED;
  const running = !paused && (interp === INTERP_READING || interp === INTERP_WAITING);
  if (action === "pause") return paused === true;
  if (action === "abort") return interp === INTERP_IDLE && !paused;
  if (action === "start") return running && d.task_mode === TASK_MODE_AUTO;
  return running;   // resume
}

/** Is `now` the run the effect must belong to? pause / resume / abort: the
 *  run known at the fire (a sent one); start: a NEW sent run. */
export function runMatches(action: ActionName, atFire: RunLike | null, now: RunLike | null): boolean {
  if (!now || now.state !== "sent") return false;
  if (action === "start") return !atFire || atFire.id !== now.id;
  return !!atFire && atFire.state === "sent" && atFire.id === now.id;
}

/** An MDI motion has no program run: a pause / resume / abort of it counts by
 *  the status alone — no run sent at the fire nor now (a program run is
 *  matched by its run, runMatches), and the task in MDI at the fire and in
 *  the status (machine day 2026-12-05, M2: a paused MDI move was `no_effect`). */
export function mdiMotionMatches(action: ActionName, before: Record<string, unknown> | null,
                                 st: StatusLike | null | undefined, atFire: RunLike | null, now: RunLike | null): boolean {
  if (action === "start") return false;
  const noRun = (r: RunLike | null) => !r || r.state !== "sent";
  if (!noRun(atFire) || !noRun(now)) return false;
  return before?.task_mode === TASK_MODE_MDI && st?.data?.task_mode === TASK_MODE_MDI;
}

function stateOf(st: StatusLike | null | undefined): Record<string, unknown> | null {
  const d = st?.data;
  if (!d) return null;
  return { interp: d.interp_state ?? null, paused: d.paused ?? null, task_mode: d.task_mode ?? null, task_state: d.task_state ?? null };
}

interface Press { action: ActionName; control: string; el: Element; pointer: number; t_down: number; t_up: number | null;
  cancelled: boolean; disabled: boolean; bound: boolean; rec: Rec | null; timer: ReturnType<typeof setTimeout> | null }
interface Obs { gen: number | null; t_pub_ms: number | null; prev_gen: number | null; prev_t_pub_ms: number | null;
  state: Record<string, unknown> | null; run: RunLike | null; conn: number | null; t: number }
interface Rec {
  action: ActionName; cmd: string; req_id: string | null; via: string; press: Press | null;
  t_fire: number; t_sent_seen: number | null; t_reply: number | null; reply: Record<string, unknown> | null;
  transport: string | null; status: Obs | null; status2: Obs | null;
  before: Record<string, unknown> | null; effect_at_fire: boolean; gen_at_fire: number | null; gen_received_at_fire: number | null;
  run: RunLike | null; conn: number | null; timer: ReturnType<typeof setTimeout> | null;
  decided: string | null; emitted: boolean;
}

/** What the page holds now: the adopted status, the run it knows, the
 *  connection epoch (statusStore — read, never written). */
const _page = {
  status: (): StatusLike | null => status.value as StatusLike | null,
  run: (): RunLike | null => runBasis.value ? { id: runBasis.value.runId, state: runBasis.value.state } : null,
  conn: (): number | null => connectionEpoch(),
};

const _presses: Press[] = [];
const _pending = new Map<string, Rec>();
/** Publications received (gen → t_pub, gateway monotonic s): the lower
 *  bound of a status' recording is the latest one before it. */
const _pubs: Array<{ gen: number; t_pub: number }> = [];
const PUBS_KEEP = 64;

/** The row, once; a failing sink is swallowed here (every path — a timer's
 *  too — goes through this: telemetry never throws into the page). */
function emitRec(rec: Rec, outcome: string, release?: string): void {
  if (rec.emitted) return;
  rec.emitted = true;
  if (rec.timer) clearTimeout(rec.timer);
  if (rec.req_id) _pending.delete(rec.req_id);
  const p = rec.press;
  if (p) { const i = _presses.indexOf(p); if (i >= 0) _presses.splice(i, 1); if (p.timer) clearTimeout(p.timer); }
  try { emitTelemetry("action", {
    seq: nextMarkSeq(), action: rec.action, cmd: rec.cmd, req_id: rec.req_id, via: rec.via, outcome,
    t_down: r1(p?.t_down), t_up: r1(p?.t_up), ...(p ? { press_cancelled: p.cancelled, release: release ?? "released" } : {}),
    t_fire: r1(rec.t_fire), t_sent_seen: r1(rec.t_sent_seen),
    t_reply: r1(rec.t_reply), reply: rec.reply, transport: rec.transport, t_status: r1(rec.status?.t), status: rec.status,
    status2: rec.status2, before: rec.before, effect_at_fire: rec.effect_at_fire, gen_at_fire: rec.gen_at_fire,
    gen_received_at_fire: rec.gen_received_at_fire, run: rec.run, conn: rec.conn,
  }); } catch { /* telemetry only */ }
}

/** The outcome is known: the row goes out — once its bound press was
 *  released (a hold fires while held), at most RELEASE_WAIT_MS later. */
function decide(rec: Rec, outcome: string): void {
  if (rec.decided !== null || rec.emitted) return;
  rec.decided = outcome;
  if (rec.timer) { clearTimeout(rec.timer); rec.timer = null; }
  if (rec.req_id) _pending.delete(rec.req_id);
  if (rec.press && rec.press.t_up === null) {
    rec.timer = setTimeout(() => emitRec(rec, outcome, "missing"), RELEASE_WAIT_MS);
    return;
  }
  emitRec(rec, outcome);
}

function settle(rec: Rec): void {
  const r = rec.reply;
  if (r === null) return;
  // the start question (`ask`): the consent is its own send — its own row
  if (r.ask === true) { decide(rec, "ask"); return; }
  if (r.joined === true) { decide(rec, "joined"); return; }
  if (r.ok === false) { decide(rec, "refused"); return; }
  if (rec.status2 !== null) decide(rec, "done");
}

// ── presses (a passive capture listener that only reads) ──
function controlOf(e: Event): { el: Element; control: string; action: ActionName } | null {
  const t = e.target as Element | null;
  const el = t?.closest?.("[data-control]") ?? null;
  const control = el?.getAttribute("data-control") ?? "";
  const action = ACTION_OF_CONTROL[control];
  return el && action ? { el, control, action } : null;
}

function endPress(p: Press): void {
  const i = _presses.indexOf(p);
  if (i >= 0) _presses.splice(i, 1);
  if (p.timer) clearTimeout(p.timer);
  if (!p.bound) {
    try {
      emitTelemetry("action", { seq: nextMarkSeq(), action: p.action, control: p.control, outcome: "not_fired",
                                t_down: r1(p.t_down), t_up: r1(p.t_up), cancelled: p.cancelled, disabled: p.disabled,
                                conn: _page.conn() });
    } catch { /* telemetry only */ }
  }
}

export function onPointerDown(e: PointerEvent): void {
  try {
    const c = controlOf(e);
    if (!c) return;
    const disabled = (c.el as HTMLButtonElement).disabled === true || c.el.getAttribute("aria-disabled") === "true";
    _presses.push({ action: c.action, control: c.control, el: c.el, pointer: e.pointerId, t_down: pageClock(e.timeStamp), t_up: null,
                    cancelled: false, disabled, bound: false, rec: null, timer: null });
    while (_presses.length > 8) { const old = _presses[0]!; if (old.rec) emitRec(old.rec, old.rec.decided ?? "evicted", "missing"); else endPress(old); }
  } catch { /* telemetry never disturbs a press */ }
}

export function onPointerUp(e: PointerEvent): void {
  try {
    for (const p of [..._presses]) {
      if (p.pointer !== e.pointerId || p.t_up !== null) continue;
      p.t_up = pageClock(e.timeStamp);
      p.cancelled = e.type === "pointercancel";
      if (p.bound) {
        // a hold fired while held: its row is complete with the release
        if (p.rec && p.rec.decided !== null) emitRec(p.rec, p.rec.decided);
      } else p.timer = setTimeout(() => endPress(p), PRESS_BIND_MS);
    }
  } catch { /* telemetry never disturbs a press */ }
}

// ── the concrete gesture of a dispatch ──
interface Dispatch { el: Element | null; pointerId: number | null; keyboard: boolean }
let _dispatching: Dispatch | null = null;

function dispatchOf(ev: Event | null | undefined): Dispatch | null {
  if (!ev) return null;
  const t = ev.target as Element | null;
  const el = t?.closest?.("[data-control]") ?? null;
  const pid = (ev as PointerEvent).pointerId;
  const pointerId = typeof pid === "number" && pid >= 0 ? pid : null;
  // a keyboard activation's click has detail 0 (and no pointer)
  const keyboard = ev.type === "click" && (ev as MouseEvent).detail === 0 && pointerId === null;
  return { el, pointerId, keyboard };
}

/** Run a control's handler with ITS gesture known (MachineBtn: the click, or
 *  the hold's fire with its pointerdown): a command sent inside it is bound
 *  to that gesture. The handler runs exactly as without it (errors pass). */
export function dispatchFromControl<T>(ev: Event | null | undefined, fn: () => T): T {
  let d: Dispatch | null;
  try { d = dispatchOf(ev); } catch { d = null; }
  const prev = _dispatching;
  _dispatching = d;
  try { return fn(); } finally { _dispatching = prev; }
}

/** The press of the dispatch under way: the same control and pointer, not
 *  yet bound, neither cancelled nor disabled. A pointer click without a
 *  pointer id (a browser whose click is no PointerEvent): the press on that
 *  control whose release came last. */
function pressOf(d: Dispatch, action: ActionName): Press | null {
  if (!d.el || d.keyboard) return null;
  for (let i = _presses.length - 1; i >= 0; i--) {
    const p = _presses[i]!;
    if (p.el !== d.el || p.action !== action || p.bound || p.cancelled || p.disabled) continue;
    if (d.pointerId !== null ? p.pointer === d.pointerId : p.t_up !== null) return p;
  }
  return null;
}

// ── the command's life ──
/** `cmd` was handed to the transport (req_id) or not (null). Called after
 *  the send returned. */
export function noteActionFire(cmd: string, reqId: string | null): void {
  try {
    const action = ACTION_OF_CMD[cmd];
    if (!action) return;
    const now = pageClock();
    const d = _dispatching;
    const press = d ? pressOf(d, action) : null;
    const via = press ? "pointer" : d ? (d.keyboard ? "key" : "control") : "other";
    const st = _page.status();
    const gen = typeof st?.trip_basis?.gen === "number" ? st.trip_basis.gen : null;
    const rec: Rec = { action, cmd, req_id: reqId, via, press, t_fire: now, t_sent_seen: null,
                       t_reply: null, reply: null, transport: null, status: null, status2: null, before: stateOf(st),
                       effect_at_fire: showsEffect(action, st), gen_at_fire: gen,
                       gen_received_at_fire: _pubs.length ? _pubs[_pubs.length - 1]!.gen : null, run: _page.run(),
                       conn: _page.conn(), timer: null, decided: null, emitted: false };
    if (press) {
      press.bound = true;
      press.rec = rec;
      if (press.timer) { clearTimeout(press.timer); press.timer = null; }
    }
    if (reqId === null) { decide(rec, "unsent"); return; }
    _pending.set(reqId, rec);
    // the bound: no reply, no effect — or an effect seen once (no later
    // publication still showing it: the evaluator has only the first)
    rec.timer = setTimeout(() => decide(rec, rec.reply === null ? "no_reply" : rec.status === null ? "no_effect" : "done"), FINISH_MS);
    while (_pending.size > 16) { const first = _pending.values().next().value as Rec; decide(first, "evicted"); }
  } catch { /* telemetry never disturbs a send */ }
}

/** The WS worker's transport word for a req_id. */
export function noteActionTransport(reqId: unknown, t: "sent" | "dropped" | "send_failed"): void {
  try {
    const rec = typeof reqId === "string" ? _pending.get(reqId) : undefined;
    if (!rec) return;
    if (t === "sent") { rec.t_sent_seen = pageClock(); rec.transport = "sent"; return; }
    rec.transport = t;
    decide(rec, t);
  } catch { /* telemetry only */ }
}

/** The gateway's reply to a req_id. */
export function noteActionReply(reqId: unknown, msg: Record<string, any>): void {
  try {
    const rec = typeof reqId === "string" ? _pending.get(reqId) : undefined;
    if (!rec) return;
    rec.t_reply = pageClock();
    rec.reply = { ok: msg.ok !== false, ...(msg.error ? { error: String(msg.error).slice(0, 120) } : {}),
                  ...(msg.ask ? { ask: true } : {}), ...(msg.joined != null ? { joined: true } : {}) };
    settle(rec);
  } catch { /* telemetry only */ }
}

/** A status frame received (before its flush): its publication's stamp. */
export function noteStatusReceived(msg: StatusLike): void {
  try {
    const gen = msg.trip_basis?.gen, tp = msg.trip_basis?.t_pub;
    if (typeof gen !== "number" || typeof tp !== "number") return;
    if (_pubs.length && _pubs[_pubs.length - 1]!.gen >= gen) {
      // a new gateway (gen restarts): only this one's publications count
      if (_pubs[_pubs.length - 1]!.gen > gen) _pubs.length = 0; else return;
    }
    _pubs.push({ gen, t_pub: tp });
    if (_pubs.length > PUBS_KEEP) _pubs.shift();
  } catch { /* telemetry only */ }
}

const ms = (s: number | null) => (s === null ? null : Math.round(s * 1e6) / 1e3);

/** The flush adopted `st` (now `status.value`) — statusStore calls it. An
 *  effect counts only from this connection, the matching run and a
 *  publication the page had not received at the fire. */
export function noteStatusAdopted(st: StatusLike): void {
  if (_pending.size === 0) return;
  try {
    const now = pageClock();
    const gen = typeof st.trip_basis?.gen === "number" ? st.trip_basis.gen : null;
    const tp = typeof st.trip_basis?.t_pub === "number" ? st.trip_basis.t_pub : null;
    const conn = _page.conn(), run = _page.run();
    let prev: { gen: number; t_pub: number } | null = null;
    if (gen !== null) for (const p of _pubs) if (p.gen < gen && (!prev || p.gen > prev.gen)) prev = p;
    for (const rec of [..._pending.values()]) {
      if (rec.decided !== null || gen === null || conn !== rec.conn) continue;
      if (rec.gen_received_at_fire !== null && gen <= rec.gen_received_at_fire) continue;   // published before the fire
      if (!showsEffect(rec.action, st)) continue;
      if (!runMatches(rec.action, rec.run, run) && !mdiMotionMatches(rec.action, rec.before, st, rec.run, run)) continue;
      const obs: Obs = { gen, t_pub_ms: ms(tp), prev_gen: prev?.gen ?? null, prev_t_pub_ms: ms(prev?.t_pub ?? null),
                         state: stateOf(st), run, conn, t: now };
      if (rec.status === null) rec.status = obs;
      else if (gen > (rec.status.gen ?? Infinity)) rec.status2 = obs;
      settle(rec);
    }
  } catch { /* telemetry only */ }
}

/** The connection closed: what waits for a reply gets none on it. */
export function noteActionConnectionLost(): void {
  try { for (const rec of [..._pending.values()]) decide(rec, rec.reply === null ? "connection_lost" : "no_effect"); }
  catch { /* telemetry only */ }
}

const _offAdopted = onStatusAdopted(st => noteStatusAdopted(st as StatusLike));
if (typeof window !== "undefined") {
  window.addEventListener("pointerdown", onPointerDown, { capture: true, passive: true });
  window.addEventListener("pointerup", onPointerUp, { capture: true, passive: true });
  window.addEventListener("pointercancel", onPointerUp, { capture: true, passive: true });
}
if (import.meta.hot) {
  import.meta.hot.dispose(() => {
    _offAdopted();
    window.removeEventListener("pointerdown", onPointerDown, { capture: true });
    window.removeEventListener("pointerup", onPointerUp, { capture: true });
    window.removeEventListener("pointercancel", onPointerUp, { capture: true });
  });
}

/** Test helper. */
export function resetActionTelemetry(): void {
  for (const p of [..._presses]) if (p.timer) clearTimeout(p.timer);
  _presses.length = 0;
  for (const r of _pending.values()) if (r.timer) clearTimeout(r.timer);
  _pending.clear();
  _pubs.length = 0;
  _dispatching = null;
}
