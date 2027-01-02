// Status stream store (frontend split, A1.5 — extracted from lcncWs.ts).
//
// Owns everything the gateway's status fan-out feeds: the rAF-batched status
// ref, sticky safety-trip / reader-stale / config-warning sync, the message
// center (+ localStorage persistence), latency anchors and the timing-stats
// ring buffers. lcncWs (the orchestrator) decodes frames and dispatches into
// the handlers here; consumers keep importing the refs from "./lcncWs" via
// the barrel re-export.
//
// Leaf module: imports vue + the lcnc constants and runBasis parsing leaves
// only; never imports lcncWs or its ws/ peers. All reassigned scalars (rAF
// buffer, RTT anchors, dedupe sentinels) are private by design (A1 rule) —
// cross-module access is function-call only (noteHeartbeatSent/notePong/...),
// never shared state.
import { computed, ref, shallowRef } from "vue";
import { OPERATOR_DISPLAY, OPERATOR_ERROR, OPERATOR_TEXT } from "../lcnc";
import { parsePreviewOrigin, parseRunBasis, type PreviewOrigin, type RunBasis } from "../runBasis";
import { parseDriftDecision, type DriftDecision } from "../viewer/driftWait";
import { parseCoordBasis, type CoordBasis } from "../coordBasisView";
import { parseSurfaceMap, type SurfaceMap } from "../surfaceMap";
import { parseScanRun, type ScanRun } from "../scanRun";
import { parseCompAsk, type CompAsk } from "../compAsk";
import { emitTelemetry } from "./telemetry";
import { errorDue } from "../displayGuard";
import type { CalCandidate, ProbeCalibration } from "../calibrationView";
import type { ProbeBooking } from "../probeMachine";

export interface LcncMessage {
  id: number;
  kind: number;     // See NML_ERROR..OPERATOR_DISPLAY constants in lcnc.ts
  text: string;
  ts: number;       // Date.now() when received
  /** A quiet protocol entry ("log" mode): never takes over the status line. */
  quiet?: boolean;
  /** Never counted as unread ("status" and "log" modes) — also not when the
   *  history is restored after a reload (implementation review UI-DI03). */
  uncounted?: boolean;
  /** Seen in the message center: kept with the entry, or a reload counts it
   *  as unread again (the mill, 2027-01-02). */
  read?: boolean;
  /** Where it came from: LinuxCNC's error channel (task, interpreter, a
   *  program's (MSG, …)) or the WebUI itself. Absent on a message stored
   *  before origins were kept (operator 2026-10-04: the center's filter). */
  source?: "linuxcnc" | "webui";
  /** The event an entry records ONCE (`safety-trip:<id>`,
   *  `safety-trip-ack:<id>`): a repeated frame, a reconnect and a reload
   *  find it in the history and add none (operator Q323-1). */
  event?: string;
}

/**
 * How a UI message reaches the operator (design wave D1, UI-K18/N22):
 *  - "notify" — the message center counts it and the status line shows it
 *    for a few seconds (errors, events the operator must notice — and every
 *    MACHINE message, e.g. a program's (MSG, …), arrives this way);
 *  - "status" — the status line shows it, uncounted (run-from-line progress);
 *  - "log"    — a quiet protocol entry: uncounted, never on the status line
 *    (a local confirmation the operator has moved on from, e.g. an editor
 *    save that finished after its session closed). A dimmed control's
 *    reason is NOT logged at all — it is told at the control; the log is
 *    for machine information (operator, D1 live look).
 */
export type MessageMode = "notify" | "status" | "log";

export interface WsStatus {
  data?: Record<string, any>;
  clients?: { ip: string; armed: boolean }[];
  surface_points?: [number, number, number][];
  comp_grid?: any;
  probe_results?: Record<string, number>;
  type?: string;
  timing?: any;
  // Sibling of `data` — gateway injects on tool change / library edit.
  // Lives at envelope top-level so the shared msgpack encode of `data` stays
  // valid every tick (delta-off path).
  tool_meta?: Record<string, any> | null;
  // Versions of the HTTP-fetched bulk channels folded in by the carry
  // (noteBulkData), keyed by field name. Consumers react on the version EDGE:
  // the values themselves are on every frame, so presence means nothing.
  bulk_versions?: Record<string, number>;
  // The gateway's toolsetter booking (P2, Codex R308–R309 FI308-04): sent on
  // a connection's first frame and on every change, carried in between,
  // dropped with the connection. The toolsetter form projects its state from it.
  toolsetter_booking?: ToolsetterBooking | null;
  // P5: the gateway's active calibration record, a calibration run's candidate
  // and what the machine holds of the probing parameters — on a connection's
  // first frame and on every change, carried in between, dropped with it.
  probe_calibration?: ProbeCalibration | null;
  cal_candidate?: CalCandidate | null;
  probe_booking?: ProbeBooking | null;
  // The run record (`_run_basis_status`) as THIS frame carried it — the run
  // display reads it from the adopted status itself (plan run-playhead B rule
  // 7); `runBasis` follows the receipt, before the frame is adopted.
  run_basis?: unknown;
  // The gateway's number of this status and when it was published.
  trip_basis?: { gen?: number; t_pub?: number };
}

/** Per parameter number, what the gateway knows the interpreter holds and
 *  where from: applied (an MDI it took), read (a confirmed read-back),
 *  assumed (the parameter file, unconfirmed), unknown. */
export interface ToolsetterBooking {
  version: number;
  keys: Record<string, { value: number | null; origin: string }>;
}

export const status = shallowRef<WsStatus | null>(null);
export const lcncError = ref<string | null>(null);
// Human labels for gateway trip reason codes (status_msg.safety_trip.reason).
// Unknown codes fall through verbatim — never mask a reason we can't name.
const TRIP_REASON_LABELS: Record<string, string> = {
  hal_heartbeat_timeout: "gateway heartbeat to HAL watchdog lost",
};
export function tripReasonLabel(reason: string): string {
  return TRIP_REASON_LABELS[reason] ?? reason;
}

// Sticky safety trip: populated when the gateway includes a `safety_trip`
// field in a status message, cleared by the first status without it (after the
// operator's acknowledgement reached the gateway). Survives
// reload + multi-tab because the gateway re-broadcasts it on every status
// until acknowledged. While non-null, the server rejects {cmd:"arm",armed:true}.
export const safetyTrip = ref<{ reason: string; id?: string } | null>(null);
// HAL reader staleness: gateway sets `reader_stale: true` on status messages
// when no snapshot has arrived from hal_reader.py within ~2 s. Auto-clears
// when snapshots resume — distinct from safety_trip which requires operator
// ack. UI surfaces this as a non-blocking banner so display values that
// depend on the reader (spindle RPM, eoffset, probe input, comp state) are
// known to be stale rather than silently frozen.
export const readerStale = ref(false);
// Safety-chain completeness (review B1): gateway sets `safety_chain_incomplete`
// (a reason string) when the suite's advertised safety components aren't in
// place — watchdog socket down, trip latch (webui-hb-latch) absent from a
// fresh reader snapshot, or the estop-loop signal has no writer. Auto-clears
// when the flag stops riding the frames. Distinct from safety_trip (a chain
// that EXISTS and fired) — this is the chain not existing at all.
export const safetyChainIncomplete = ref<string | null>(null);
// A run from line started the spindle and did not hand it to its program, and
// nothing the gateway saw since proves it off (3b-2 C). Said once, as a plain
// message (operator 2026-12-22: no banner for an edge case).
let _rflSpindleOpen = false;
// Config fallback (issue #21): gateway sets `config_warning` on status messages
// when it falls back to a default unit system or default machine geometry —
// both unit-ambiguous and unsafe to apply silently. Latches server-side until a
// subsequent successful read; surfaced as a non-blocking banner.
export const configWarning = ref<{ reason: string; units: boolean } | null>(null);
// The published payload's tool table is stale and no re-parse can fix it
// before idle (Codex R41 MR-I04: a random tool changer cannot be re-parsed
// pinned during a run, or no start state is known): the gateway rides
// `preview_table_stale` {reason, why} until the next publish or unload, so
// the viewer keeps the path muted whichever tool changed.
export const previewTableStale = ref<{ reason: string; why: string } | null>(null);
// The verified TOOL BASIS of the published payload (VP-I20, plan Fassungen
// 4–6): present after a verify at the actual start offset found the payload,
// normalised to it, the same for every consumer — bound to the file and
// version it was verified for. bulkData re-decodes that version at it.
export const previewToolBasis = ref<{ file: string; version: number; xyz: number[] } | null>(null);
// A changed tool basis not yet APPLIED to the view (VP-I23, Codex R58): set
// when the status brings a different basis, cleared by bulkData once the
// payload decoded at it is on screen — or at once when nothing is to be
// re-decoded (another file or version). Only the matching reply clears it,
// never an older one or a worker error. While set, the preview counts as
// being refreshed (previewRefresh, reason "tool_offset").
export const previewBasisPending = ref(false);
// Where the published preview comes from (plan „Prüfung im Lauf“ 1b): its
// version, file, text, reason, whether it was a pinned mid-run parse and the
// run it belongs to. Rides every status frame while a preview is published.
export const previewOrigin = ref<PreviewOrigin | null>(null);
// The run's basis (plan 1a), taken by the gateway before the start was
// written; rides every frame until the next start — a client connecting
// mid-run has it too.
export const runBasis = ref<RunBasis | null>(null);
/** The run-from-line sequence's latest status (`rfl_status`, start message
 *  v3 §D.2): its phase and the sequence it belongs to. */
/** The last `start_ask_voided` frame (start message, Codex R505 S3): an
 *  Abort or E-Stop voided this connection's open start question. */
export const startAskVoided = shallowRef<{ askId: number; attempt: number; by: string; n: number } | null>(null);
let _voidSeq = 0;
/** A `start_ask_voided` frame from the gateway. */
export function handleStartAskVoided(msg: any): void {
  if (typeof msg?.ask_id !== "number" || typeof msg?.attempt !== "number") return;
  startAskVoided.value = { askId: msg.ask_id, attempt: msg.attempt, by: String(msg.by ?? ""), n: ++_voidSeq };
}
export const rflStatus = shallowRef<{ phase: string; ok: boolean; error: string; seq_id?: number; attempt: number | null } | null>(null);
// The gateway's first drift decision after an idle transition or an input
// action's end (P2b-2): what an idle collision check waits for. Null: the
// frame carried none (a gateway without decisions).
export const driftDecision = ref<DriftDecision | null>(null);
let _driftDecisionKey = "";
// The coordinate basis (F-G5X step 1): what the gateway knows of the frame
// LinuxCNC's interpreter applies against its status — on every frame,
// reassigned only when it changes. Null: the frame carried none.
export const coordBasis = ref<CoordBasis | null>(null);
let _coordBasisKey = "";
/** The map the compensation may be switched on with; null: none, or not read. */
export const surfaceMap = ref<SurfaceMap | null>(null);
let _surfaceMapKey = "";
/** The surface scan that runs, or ran last on this connection; null: none seen. */
export const scanRun = ref<ScanRun | null>(null);
let _scanRunKey = "";
/** The compensation's open question; null: none. */
export const compAsk = ref<CompAsk | null>(null);
let _compAskKey = "";
/** An ON or OFF compensation.py has not answered for seconds: OFF is offered,
 *  whatever its pin says. */
export const compUnanswered = ref(false);
// The wait for the active program's own preview (P2b-F1-3, Codex R449
// MT449-03): every reason that holds its parse, while it holds — the gateway
// rides it on every frame. Null: no such wait (a publication of it exists,
// its parse is scheduled or running, or no program is proven).
export interface PreviewWait {
  programId: string;
  file: string;
  reasons: string[];
  sinceMs: number | null;
  lastEnd: { job: number; why: string } | null;
}
export const previewWait = ref<PreviewWait | null>(null);
let _previewWaitKey = "";
/** `preview_wait` from the envelope; null when absent or malformed. Pure. */
export function parsePreviewWait(raw: unknown): PreviewWait | null {
  if (!raw || typeof raw !== "object") return null;
  const w = raw as Record<string, unknown>;
  if (typeof w.program_id !== "string" || !w.program_id || !Array.isArray(w.reasons)) return null;
  const e = w.last_end && typeof w.last_end === "object" ? (w.last_end as Record<string, unknown>) : null;
  return {
    programId: w.program_id, file: typeof w.file === "string" ? w.file : "",
    reasons: w.reasons.filter((r): r is string => typeof r === "string"),
    sinceMs: typeof w.since_ms === "number" ? w.since_ms : null,
    lastEnd: e && typeof e.job === "number" && typeof e.why === "string" ? { job: e.job, why: e.why } : null,
  };
}
let _previewOriginKey = "";
let _runBasisKey = "";
let _frameHadRefresh = false;
/** bulkData: the view shows the requested basis (or needs none). */
export function endPreviewBasisPending(): void {
  if (!previewBasisPending.value) return;
  previewBasisPending.value = false;
  if (!_frameHadRefresh && previewRefresh.value !== null) {
    previewRefresh.value = null;
    _syncPreviewRefreshTimer();
  }
}
// A preview re-parse is RUNNING (2026-09-05): the gateway rides
// `preview_refresh` on every status frame while its parse worker runs —
// reason (the edge that scheduled it), file, expected duration (its last
// measured publish for that file, else size-based), whether a restart is
// already queued behind it, and how many parses this one superseded.
// Absent = nothing running. `seenAt` is THIS client's clock at first sight
// of the parse (started_ms identity) — elapsed time is measured locally,
// never from the gateway's wall clock (VM clock steps).
export interface PreviewRefresh {
  reason: string;
  file: string;
  /** The program identity this parse publishes for (P2b-F1-1), null when
   *  not named; `first`: no publication of it yet — a load's own preview;
   *  `phase`: "starting" from its schedule, "running" once begun (F1-3). */
  programId: string | null;
  first: boolean;
  phase: string;
  expected_ms: number | null;
  started_ms: number | null;
  queued: boolean;
  superseded: number;
  seenAt: number;
}
export const previewRefresh = ref<PreviewRefresh | null>(null);
/** M1 (machine day 2026-12-05): the current program's last preview parse
 *  FAILED — no progress for the stall time, a work bound reached, or the
 *  worker failed — and is not tried again until an input changes or the
 *  program is reloaded (`preview_failed`; absent: nothing failed). */
export interface PreviewFailed { programId: string; file: string; why: string; detail: string; job: number | null;
  /** The publication the attempt failed to replace; null: none existed (its first parse). */
  version: number | null }
export const previewFailed = ref<PreviewFailed | null>(null);
/** M1 (Codex R586 MT-I95 B): the current program's publication a parse
 *  attempt failed to replace (`preview_invalid`): not current until a
 *  publication, a verify-same or an unload — whatever the attempt lock does
 *  meanwhile. Absent: none. */
export interface PreviewInvalid { programId: string; version: number }
export const previewInvalid = ref<PreviewInvalid | null>(null);
/** M1 (Codex R587): a verify-same proved this version current again
 *  (`preview_revalidated`); the page releases its own memory of the shown
 *  version's invalidity for exactly that version. Absent: none. */
export const previewRevalidated = ref<PreviewInvalid | null>(null);
// Elapsed ms of the running re-parse, ticked here (one timer, shared by the
// banner and the viewer HUD); 0 when nothing runs.
export const previewRefreshElapsedMs = ref(0);
let _previewRefreshTimer: ReturnType<typeof setInterval> | null = null;
function _syncPreviewRefreshTimer(): void {
  const pr = previewRefresh.value;
  if (pr && _previewRefreshTimer === null) {
    _previewRefreshTimer = setInterval(() => {
      const cur = previewRefresh.value;
      previewRefreshElapsedMs.value = cur ? Math.max(0, performance.now() - cur.seenAt) : 0;
    }, 250);
  } else if (!pr && _previewRefreshTimer !== null) {
    clearInterval(_previewRefreshTimer);
    _previewRefreshTimer = null;
    previewRefreshElapsedMs.value = 0;
  }
}

// Elapsed over expected as a bar width, 0–97 %: the bar never completes on
// its own — only the publish ends it (an honest countdown, never a fake
// finish); 0 without an expectation. ONE derivation for the status banner
// and the viewer HUD (operator, 2026-09-12: the banner drew a bar while the
// HUD printed seconds — two units for the same parse).
export const previewRefreshPct = computed(() => {
  const e = previewRefresh.value?.expected_ms;
  if (!e) return 0;
  return Math.min(97, (previewRefreshElapsedMs.value / e) * 100);
});

/** Operator wording for a re-parse reason (the gateway's edge names). Pure. */
export function previewRefreshLabel(reason: string | null | undefined): string {
  const r = String(reason ?? "");
  if (r.startsWith("wcsoff:")) {
    const [, row, key] = r.split(":");
    return `touch-off (${row ?? "fixture"}${key ? " " + key.toUpperCase() : ""})`;
  }
  if (r.startsWith("rotary:")) return `rotary pose (${r.slice(7) || "moved"})`;
  if (r === "kins:type") return "kinematics mode change";
  if (r === "kins:frame") return "plane change";
  // The TLO drift edge's own reasons (evaluate_tlo_drift) — they reached the
  // banner raw ("table_mtime") — and the mid-run tool-table edge, which
  // re-parses DURING a run with the program's start state pinned.
  if (r.startsWith("midrun:")) return "tool measured (program running)";
  if (r === "table_mtime" || r === "table_row") return "tool table change";
  // VP-I20: a parse AT the changed start offset, published only if a
  // consumer would see a difference — "checking", not a re-parse claim.
  if (r === "tool_offset") return "tool offset changed — checking";
  if (r === "start_unknown") return "start tool offset";
  if (r === "tool_loaded") return "tool change";
  if (r.startsWith("tlo")) return "tool length change";
  if (r === "file") return "program load";
  if (r === "reparse") return "operator reparse";
  if (r === "schema") return "suite upgrade";
  if (r === "drift") return "machine state change";
  // M600 (plan section 2): the toolsetter values the routine reads changed
  if (r === "toolsetter") return "toolsetter values changed";
  // P2b-3: a parse discarded because an input was written while it ran
  if (r.startsWith("discarded:")) return "inputs written during the last parse";
  return r || "machine state change";
}

export const latency = ref<number | null>(null);        // round-trip: heartbeat → next status
export const networkLatency = ref<number | null>(null);  // pure network: heartbeat → pong

// ---------- Message center (per-tab by design) ----------
// Message history is intentionally per-tab (localStorage, not server-synced).
// Rationale: different tabs/browsers represent different user sessions;
// federating error/status messages across sessions would cause confusing
// cross-talk (notifications from one operator's arm-reject showing up for
// another's read-only session). Keep this local.
const MSG_STORAGE_KEY = "lcnc-messages";
const MSG_MAX = 200;

function loadStoredMessages(): LcncMessage[] {
  try {
    const raw = localStorage.getItem(MSG_STORAGE_KEY);
    if (raw) return JSON.parse(raw);
  } catch (e) {
    console.warn("[messages] localStorage parse failed", e);
  }
  return [];
}

function persistMessages(msgs: LcncMessage[]) {
  const trimmed = msgs.slice(-MSG_MAX);
  try {
    localStorage.setItem(MSG_STORAGE_KEY, JSON.stringify(trimmed));
  } catch (e) {
    console.warn("[messages] localStorage write failed", e);
  }
}

const _stored = loadStoredMessages();
export const messages = ref<LcncMessage[]>(_stored);
// A restored history counts what was counted when it arrived: the
// uncounted modes stay uncounted across a reload (UI-DI03; `quiet` alone
// marks a "log" entry persisted before the `uncounted` flag).
export const unreadCount = ref(_stored.filter(m => !m.uncounted && !m.quiet && !m.read).length);
let _nextMsgId = _stored.length > 0 ? Math.max(..._stored.map(m => m.id)) + 1 : 1;

/** Append to the message center in one of the three modes (MessageMode). */
export function pushMessage(kind: number, text: string, mode: MessageMode = "notify", event?: string): void {
  const entry: LcncMessage = { id: _nextMsgId++, kind, text, ts: Date.now(), source: "webui" };
  if (event) entry.event = event;
  if (mode === "log") entry.quiet = true;
  if (mode !== "notify") entry.uncounted = true;
  messages.value = [...messages.value, entry];
  if (mode === "notify") unreadCount.value++;
  persistMessages(messages.value);
}

// A safety trip in the message center (operator Q323-1, Codex R323): ONE
// entry per trip and ONE per CONFIRMED acknowledgement, keyed by the
// gateway's trip id. The acknowledgement is the gateway's
// `safety_trip_acked` — never the click, never a trip's mere absence (a
// restarted gateway drops its trip unacknowledged) — and is recorded only
// for a trip this tab recorded. `_tripEvents` keeps an event recorded in this
// page even after the history was cleared; the history keeps it across a
// reload.
const _tripEvents = new Set<string>();
function _tripRecorded(event: string): boolean {
  return _tripEvents.has(event) || messages.value.some(m => m.event === event);
}
function _recordTripEvent(event: string, kind: number, text: string): void {
  if (!_tripRecorded(event)) pushMessage(kind, text, "log", event);
  _tripEvents.add(event);
}

export function dismissMessage(id: number) {
  messages.value = messages.value.filter(m => m.id !== id);
  persistMessages(messages.value);
}

export function clearAllMessages() {
  messages.value = [];
  unreadCount.value = 0;
  persistMessages(messages.value);
}

export function markMessagesRead() {
  if (unreadCount.value === 0) return;
  unreadCount.value = 0;
  // in place: the list stays the same list for whoever shows it
  for (const m of messages.value) if (!m.read) m.read = true;
  persistMessages(messages.value);
}

// ---------- Timing stats ----------
export interface TimingComponentStats {
  last: number; min: number; max: number; mean: number; std: number;
}

export interface TimingStats {
  rt: TimingComponentStats;
  network: TimingComponentStats;
  server: TimingComponentStats;
  cycle: TimingComponentStats;
  poll: TimingComponentStats;
  errors: TimingComponentStats;
  parse: TimingComponentStats;
  overhead: TimingComponentStats;
  encode: TimingComponentStats;   // server: wire-format encode time per status msg
  sharedEncode: TimingComponentStats; // server: one-per-tick shared msgpack encode (fan-out optimization)
  decode: TimingComponentStats;   // client: JSON.parse / msgpack.decode per message
  ws_bytes: TimingComponentStats; // server: encoded payload size (bytes)
  count: number;
}

export const timingStats = ref<TimingStats | null>(null);

const TIMING_MAX_SAMPLES = 300;

type TimingKey = "rt" | "network" | "server" | "cycle" | "poll" | "errors" | "parse" | "overhead" | "encode" | "sharedEncode" | "decode" | "ws_bytes";
const _timingSamples: Record<TimingKey, number[]> = {
  rt: [], network: [], server: [], cycle: [], poll: [], errors: [], parse: [], overhead: [],
  encode: [], sharedEncode: [], decode: [], ws_bytes: [],
};

function _computeComponentStats(arr: number[]): TimingComponentStats {
  if (arr.length === 0) return { last: 0, min: 0, max: 0, mean: 0, std: 0 };
  const last = arr[arr.length - 1]!;
  let min = Infinity, max = -Infinity, sum = 0, sumSq = 0;
  for (const v of arr) {
    if (v < min) min = v;
    if (v > max) max = v;
    sum += v;
    sumSq += v * v;
  }
  const mean = sum / arr.length;
  const variance = sumSq / arr.length - mean * mean;
  const std = Math.sqrt(Math.max(0, variance));
  return {
    last: Math.round(last * 10) / 10,
    min: Math.round(min * 10) / 10,
    max: Math.round(max * 10) / 10,
    mean: Math.round(mean * 10) / 10,
    std: Math.round(std * 10) / 10,
  };
}

function _pushSample(key: TimingKey, value: number) {
  const arr = _timingSamples[key];
  arr.push(value);
  if (arr.length > TIMING_MAX_SAMPLES) arr.shift();
}

function _recomputeTimingStats() {
  const keys: TimingKey[] = ["rt", "network", "server", "cycle", "poll", "errors", "parse", "overhead", "encode", "sharedEncode", "decode", "ws_bytes"];
  const stats = {} as Record<TimingKey, TimingComponentStats>;
  for (const k of keys) stats[k] = _computeComponentStats(_timingSamples[k]);
  timingStats.value = { ...stats, count: _timingSamples.rt.length };
}

export function resetTimingStats() {
  for (const k of Object.keys(_timingSamples) as TimingKey[]) _timingSamples[k] = [];
  timingStats.value = null;
}

export function getTimingCsv(): string {
  const keys: TimingKey[] = ["rt", "network", "server", "cycle", "poll", "errors", "parse", "overhead", "encode", "sharedEncode", "decode", "ws_bytes"];
  const maxLen = Math.max(...keys.map(k => _timingSamples[k].length));
  const lines = [keys.join(",")];
  for (let i = 0; i < maxLen; i++) {
    lines.push(keys.map(k => _timingSamples[k][i] ?? "").join(","));
  }
  return lines.join("\n");
}

/** Frame-level samples pushed by the orchestrator's decode path. */
export function noteFrameSample(key: "ws_bytes" | "decode", value: number): void {
  _pushSample(key, value);
}

// ---------- RTT anchors ----------
let _heartbeatSentAt = 0;   // used for network latency (pong)
let _rtSentAt = 0;           // used for round-trip latency (next status)

/**
 * Heartbeat left the worker ("hbsent"). This is the arrival time of the
 * worker's post (a sub-ms hop after the real send); under heavy main jank
 * the latency readout may slightly overstate RTT, but the heartbeat itself
 * went out on time on the worker thread. Diagnostic only.
 */
export function noteHeartbeatSent(): void {
  _heartbeatSentAt = _rtSentAt = performance.now();
}

/** Pure network latency: heartbeat → immediate pong reply (diagnostic only). */
export function notePong(): void {
  if (_heartbeatSentAt > 0) {
    networkLatency.value = Math.round(performance.now() - _heartbeatSentAt);
    _heartbeatSentAt = 0;
  }
}

// ---------- Status stream ----------
// Status batching + one-shot tool_meta carry-over. Module scope so they
// persist across the relay (previously closure-locals inside connectWs).
let _pendingStatus: any = null;
let _lastRflTs = 0;
const PROBE_STATE_KEYS = ["probe_calibration", "cal_candidate", "probe_booking"] as const;
let _probeState: Partial<Record<typeof PROBE_STATE_KEYS[number], unknown>> = {};   // carried (P5)
let _tsBooking: ToolsetterBooking | null = null;   // carried toolsetter booking (P2)   // dedupe for rfl_status frames (same phase repeats per tick)
let _flushScheduled = false;
// The oldest socket receipt among the frames folded into the pending status,
// and per flushed status object the receipt it carries (Codex R182 VP182-01:
// the receipt travels with the buffered status — the viewer's apply of an
// older flush never takes the receipt of a frame still waiting here).
let _pendingRx = 0;
const _rxOf = new WeakMap<object, number>();
// The receipt of the frame that SUPPLIES the pending status (the last one
// buffered before the flush; Codex R742 Q742-1 (i)): on the worker's clock
// for the start guard's gap (worker minus worker only — `receiptOnPage`
// subtracts a bound that changes) and on the page's clock for the lag to the
// adoption (telemetry). Undefined when that frame carried no stamp — never an
// older frame's.
let _pendingLastRx: number | undefined;
let _pendingLastRxPage: number | undefined;

// The status of THIS connection (central Abort, plan v2 §5; Codex R506): a
// connection generation, bumped when a connection ends; the pending status
// carries the generation it arrived on, and `statusFresh` turns true only
// when the rAF ADOPTS a status of the current generation — together with the
// status itself, so no reader ever sees the old connection's state as fresh
// (a freshness bit set at receipt would have legitimised the old adopted
// state until the next frame). Before that the banner reads WAITING FOR
// MACHINE STATUS and the machine permissions are read as absent. A merge
// patch (status_error's clients) or a bulk value never makes a status fresh.
let _connGen = 0;
let _pendingGen = -1;
/** A status of the current connection was adopted (see above). */
export const statusFresh = ref(false);

// ---------- Is what is SHOWN still the machine? (status truth, plan v5 S2) ----------
// Two questions, kept apart (Codex R806 MT806-01):
// - DECIDE, now: `statusValidNow()`, asked at the press and in `send()` — a
//   function, never a stored value: a click between two looks of a timer
//   would act on an old state.
// - SHOW: `statusCurrent` (state words, dimmed gates) and `statusStale` (the
//   banner, after two looks) — statusWatch.ts moves them.
// The age runs from the receipt of the frame that supplied the ADOPTED
// status, on the page's clock: frames that wait in the page, or that no
// animation frame adopts, make it older, never younger.
/** How old the adopted status may be for a decision (ms). */
export const STATUS_MAX_AGE_MS = 2000;
interface ShownStatus { conn: number; epoch: number | null; err: number; rx: number | undefined; at: number }
let _shown: ShownStatus | null = null;
/** Counts the breaks in the status' sequence — a `status_error`, a frame that
 *  was lost: a status received before one never reopens anything, whenever it
 *  is adopted. */
let _errSeq = 0;
let _pendingErrSeq = -1;
let _run = 0;
/** The number of this unbroken run of valid status: every gap — an error, a
 *  closed connection, a hidden page, an adoption that came too late or proves
 *  nothing (another epoch's, no receipt; Codex R808 MT-I289) — begins another
 *  one. A press that began in one run is no press of the next. */
export function statusRun(): number { return _run; }
const _pageNow = () => performance.timeOrigin + performance.now();
/** How long ago the adopted status was received (page's clock, an upper
 *  bound); undefined without a status or without its stamp. */
export function statusAgeMs(): number | undefined {
  return _shown?.rx === undefined ? undefined : _pageNow() - _shown.rx;
}
/** The adopted status says what the machine is NOW: this connection's, this
 *  visible epoch's, no `status_error` since, no `status_stopped` standing,
 *  received at most `maxAge` ago. Whatever is not known makes it false. */
export function statusValidNow(maxAge: number = STATUS_MAX_AGE_MS): boolean {
  const s = _shown;
  if (!s || statusStopped.value || !statusFresh.value || s.conn !== _conn || _pageHidden || s.epoch !== _visEpoch || s.err !== _errSeq) return false;
  const age = statusAgeMs();
  return age !== undefined && age <= maxAge;
}
/** The adopted status as the page SHOWS it: the decision's own rule — and for
 *  `maxAge` after the page's return or a connection's edge the last picture
 *  too, so a look at another tab dims nothing. Never longer: a page that shows
 *  "current" while every press is refused would say no reason (Fable F1). */
export function statusShownCurrent(maxAge: number = STATUS_MAX_AGE_MS): boolean {
  if (statusValidNow(maxAge)) return true;
  const s = _shown, now = _pageNow();
  return !!s && !statusStopped.value && statusFresh.value && s.err === _errSeq && now - _edgeAt <= maxAge
    && now - Math.max(s.rx ?? s.at, _edgeAt) <= maxAge;
}
/** When the page last returned, or a connection opened or closed. */
let _edgeAt = 0;
/** What the state words and the gates go by (statusWatch.ts). */
export const statusCurrent = ref(false);

/** The number of the status the page shows (`trip_basis.gen` of the adopted
 *  frame): what a jog names so that the gateway can tell how old it is;
 *  undefined before the first. */
export function shownStatusNumber(): number | undefined {
  const gen = status.value?.trip_basis?.gen;
  return typeof gen === "number" ? gen : undefined;
}

/** The newest status data RECEIVED on this connection — the one that still
 *  waits for its frame, else the adopted one; undefined before the first. For
 *  a decision at a press (machineState.ts, Codex R801 MT-I284), never for a
 *  display: what is shown changes with the adoption. */
export function newestStatusData(): Record<string, any> | undefined {
  if (_pendingStatus && _pendingGen === _connGen) return _pendingStatus.data;
  return statusFresh.value ? status.value?.data : undefined;
}

/** The oldest socket receipt (global clock) of the frames folded into this
 *  flushed status object; undefined for a status no frame carried (a merge
 *  patch, a frame without a stamp). */
export function statusReceiptOf(st: unknown): number | undefined {
  return st && typeof st === "object" ? _rxOf.get(st) : undefined;
}

/** How a flushed status object was ADOPTED (plan run-playhead B rule 1,
 *  Codex R727 MT727-03): the connection its frames came on, the visibility
 *  epoch it echoes (null: none), whether it qualifies — this connection, this
 *  epoch, the page visible AND a socket receipt — the oldest receipt of its
 *  frames and the moment of the adoption (both on the page's clock,
 *  `performance.timeOrigin + now`), and the receipt of the frame that supplied
 *  it (Codex R742 Q742-1 (i)): `lastReceipt` on the WS worker's clock (the
 *  start guard compares two of them, never with a page-clock time),
 *  `lastReceiptPage` the same receipt on the page's clock (its lag to the
 *  adoption). The run display arms its start guard only on a fresh observed
 *  start. Nothing new on the wire. */
export interface StatusAdoption {
  conn: number;
  epoch: number | null;
  qualifies: boolean;
  receipt: number | undefined;
  adoptedAt: number;
  lastReceipt: number | undefined;
  lastReceiptPage: number | undefined;
}
const _adoptionOf = new WeakMap<object, StatusAdoption>();
/** The adoption of this status object; undefined for one no flush adopted. */
export function statusAdoptionOf(st: unknown): StatusAdoption | undefined {
  return st && typeof st === "object" ? _adoptionOf.get(st) : undefined;
}
let _lastToolMeta: { num: number; meta: any } | null = null;
/** A frame was received and not stored: a delta has no base until the next
 *  full status (its changes would be missing for good). */
let _baseLost = false;
/** … and the shown status may already be past: nothing is decided by it — nor
 *  by one that waits since before (Codex R807 MT807-01) — until a full status
 *  received after the loss is adopted. The gates follow at once too. */
export function noteStatusLost(): void {
  _baseLost = true;
  _errSeq++;
  _run++;
  statusCurrent.value = false;
}

// ---------- The collision check's start admission (plan checks v3 §2, R516 B) ----------
// A hidden tab gets no status (the gateway's storm guard), so its view of
// the machine stops at the hide. After a show, a NEW check may start only
// once a status RECORDED for this connection and this visibility epoch is
// adopted — never on `document.hidden` turning false, an old frame flushed
// at the show, or a client-list patch. The page counts its visibility
// epochs (each change) and its connection edges (each open and close); the
// WS worker sends the epoch with `tab_visibility`, the gateway echoes it as
// `vis_epoch` only on a status recorded after that show; the frame keeps the
// connection it came on, and the flush that ADOPTS a qualifying frame opens
// the admission — in the same task. Hiding again or a connection edge
// closes it (the epoch or the connection no longer match).
let _visEpoch = 0;
let _pageHidden = typeof document !== "undefined" ? document.hidden : false;
let _conn = 0;
let _pendingConn = -1;
let _admitted: { conn: number; epoch: number } | null = null;
const _admitListeners = new Set<() => void>();

/** The page's visibility changed: a new epoch (returned — the worker sends
 *  it with `tab_visibility`); the admission closes until a status of it. */
export function noteVisibility(hidden: boolean): number {
  _visEpoch++;
  _run++;
  _pageHidden = hidden;
  _edgeAt = _pageNow();
  _admitted = null;
  return _visEpoch;
}
/** The epoch the page is in (what a new connection's `tab_visibility` says). */
export function currentVisEpoch(): number {
  return _visEpoch;
}
/** A connection opened or closed: frames of another connection, adopted
 *  later, open nothing. */
export function noteConnectionEdge(): void {
  _conn++;
  _run++;
  _edgeAt = _pageNow();
  _admitted = null;
}
/** The page's connection epoch (each open and close counts) — telemetry
 *  binds a row to the connection it was made on. */
export function connectionEpoch(): number {
  return _conn;
}
/** Called in every flush that ADOPTS a status (after `status.value` is it),
 *  for passive telemetry (actionTelemetry.ts). Returns the unsubscribe. */
const _adoptListeners = new Set<(st: WsStatus) => void>();
export function onStatusAdopted(fn: (st: WsStatus) => void): () => void {
  _adoptListeners.add(fn);
  return () => { _adoptListeners.delete(fn); };
}
/** May a NEW collision check start now (plan checks v3 §2.2)? */
export function startAdmitted(): boolean {
  return !!_admitted && _admitted.conn === _conn && _admitted.epoch === _visEpoch && !_pageHidden;
}
/** Called in the flush that opens the admission (synchronously, after the
 *  qualifying status is `status.value`). Returns the unsubscribe. */
export function onStartAdmission(fn: () => void): () => void {
  _admitListeners.add(fn);
  return () => { _admitListeners.delete(fn); };
}

/**
 * status_delta frame: merge incoming changed fields onto the most recent
 * known data, then the caller falls through as a normal status. Server
 * forces a full snapshot every N cycles and on reconnect, so any drift
 * self-heals within a few seconds. (Mutates msg in place — same object then
 * flows into handleStatusMessage.)
 */
export function rebaseStatusDelta(msg: any): boolean {
  // the base is THIS connection's: the pending full status, or the adopted
  // one once fresh — never the previous connection's machine state (R506).
  // Without one the delta is not adopted (false): the gateway's first frame
  // of a connection is a full status.
  if (_baseLost) return false;
  const base = _pendingStatus?.data ?? (statusFresh.value ? status.value?.data : undefined);
  if (base === undefined) return false;
  msg.data = { ...base, ...(msg.data ?? {}) };
  msg.type = "status";
  return true;
}

/** One block of a frame's bookkeeping. What throws in it ends there: the
 *  status itself is always stored (24.12.2026, review F3 — ~240 lines of
 *  bookkeeping ran before it, one throw per frame kept the page on its last
 *  state with the connection up). Said once per part and 10 s. */
export function book(part: string, block: () => void): boolean {
  try { block(); return true; } catch (e) {
    const n = errorDue(`status:${part}`, performance.now());
    if (!n) return false;
    console.error(`[status] ${part}:`, e);
    const err = e as { message?: unknown; stack?: unknown } | null;
    emitTelemetry("error.status_part", { part, msg: String(err?.message ?? e).slice(0, 300), stack: String(err?.stack ?? "").slice(0, 1500), n });
    return false;
  }
}

/** The full former `status` branch of onFrame — behavior preserved verbatim.
 *  `rx` is the frame's socket receipt in the WS worker on the page's clock:
 *  the oldest receipt folded into a flush travels with it (`statusReceiptOf`).
 *  `rxWorker` is the same receipt on the worker's own clock: the frame that
 *  supplies the flush names its receipt in the adoption (`lastReceipt`). */
export function handleStatusMessage(msg: any, rx?: number, rxWorker?: number): void {
  if (typeof rx === "number" && rx > 0 && (_pendingRx === 0 || rx < _pendingRx)) _pendingRx = rx;
  book("timing", () => {
    // Only act on status messages that carry timing (heartbeat-triggered).
    // Plain status messages arrive first and must NOT consume _rtSentAt.
    if (msg.timing) {
      if (_rtSentAt > 0) {
        const rtMs = performance.now() - _rtSentAt;
        latency.value = Math.round(rtMs);
        _rtSentAt = 0;
        _pushSample("rt", rtMs);
        _pushSample("server", msg.timing.server_ms);
        _pushSample("network", rtMs - msg.timing.server_ms);
      }
      const t = msg.timing;
      if (t.cycle_ms != null) _pushSample("cycle", t.cycle_ms);
      if (t.poll_ms != null) _pushSample("poll", t.poll_ms);
      if (t.errors_ms != null) _pushSample("errors", t.errors_ms);
      if (t.parse_ms != null) _pushSample("parse", t.parse_ms);
      if (t.overhead_ms != null) _pushSample("overhead", t.overhead_ms);
      if (t.encode_ms != null) _pushSample("encode", t.encode_ms);
      if (t.shared_encode_ms != null) _pushSample("sharedEncode", t.shared_encode_ms);
      _recomputeTimingStats();
    }
  });

  book("messages", () => {
    // Extract errors BEFORE rAF buffer to prevent message loss when
    // a newer status overwrites _pendingStatus before the frame fires.
    const errs: [number, string][] = msg.errors;
    if (Array.isArray(errs) && errs.length > 0) {
      for (const [kind, text] of errs) {
        messages.value = [...messages.value, { id: _nextMsgId++, kind, text, ts: Date.now(), source: "linuxcnc" }];
        unreadCount.value++;
      }
      persistMessages(messages.value);
    }
  });

  const carried = book("carried", () => {
    // Preserve tool_meta across batched messages — gateway sends it only
    // once per tool change, so if a second status overwrites _pendingStatus
    // before the rAF fires, the one-shot tool_meta would be lost forever.
    // tool_meta lives at top level; tool_number stays inside data (it comes
    // from linuxcnc.stat).
    // The toolsetter booking rides only on a change: carried until the next
    // one, connection-scoped (resetOnClose) — an old connection's booking
    // never confirms a new instance (P2).
    if (msg.toolsetter_booking !== undefined) _tsBooking = msg.toolsetter_booking;
    else if (_tsBooking) msg.toolsetter_booking = _tsBooking;
    // The calibration record, its candidate and the probe booking (P5): the
    // same rule — null is a value (no candidate), absent is "as before".
    for (const k of PROBE_STATE_KEYS) {
      if (msg[k] !== undefined) _probeState[k] = msg[k];
      else if (k in _probeState) msg[k] = _probeState[k];
    }
    if (msg.tool_meta && msg.data?.tool_number != null) {
      _lastToolMeta = { num: msg.data.tool_number, meta: msg.tool_meta };
    } else if (_lastToolMeta && msg.data?.tool_number === _lastToolMeta.num && !msg.tool_meta) {
      msg.tool_meta = _lastToolMeta.meta;
    }

    // NOTE: the HTTP-fetched bulk channels are folded in at FLUSH time, not
    // here — see _flushPending. Stamping on arrival would freeze whatever the
    // carry held when the frame arrived, so a fetch that resolved while this
    // frame sat in the rAF buffer would be overwritten by the older value.
  });
  if (!carried) {
    // what could not be carried is unknown — never an old value as this frame's
    _tsBooking = null; _probeState = {}; _lastToolMeta = null;
    for (const k of ["toolsetter_booking", "tool_meta", ...PROBE_STATE_KEYS]) delete msg[k];
  }

  book("trip", () => {
    // Sync sticky safety-trip state from every status message. Gateway
    // includes the field while _unacked_trip is set; absence = no trip.
    // Update synchronously (not via the rAF buffer) so the dialog opens
    // on the first status after a trip without a frame of delay.
    // Only reassign when the value actually changes (P4.3) — reassigning the ref
    // each status allocated a fresh object AND re-triggered every watcher, even
    // when the trip reason was identical.
    if (msg.safety_trip) {
      const trip = msg.safety_trip;
      const id = typeof trip.id === "string" ? trip.id : undefined;
      const before = safetyTrip.value;
      if (before?.reason !== trip.reason || before?.id !== id) {
        safetyTrip.value = id === undefined ? { reason: trip.reason } : { reason: trip.reason, id };
      }
      const text = `Safety trip — ${tripReasonLabel(trip.reason)}`;
      if (id !== undefined) _recordTripEvent(`safety-trip:${id}`, OPERATOR_ERROR, text);
      // a gateway without trip ids: recorded where this page saw it begin
      else if (before === null) pushMessage(OPERATOR_ERROR, text, "log");
    } else if (safetyTrip.value !== null) {
      safetyTrip.value = null;
    }
    const acked = msg.safety_trip_acked?.id;
    if (typeof acked === "string" && _tripRecorded(`safety-trip:${acked}`)) {
      _recordTripEvent(`safety-trip-ack:${acked}`, OPERATOR_TEXT, "Safety trip acknowledged");
    }
  });

  book("preview", () => {
    const tb = msg.preview_tool_basis;
    if (tb && typeof tb === "object" && Array.isArray(tb.xyz) && tb.xyz.length >= 3) {
      const cur = previewToolBasis.value;
      const xyz = [Number(tb.xyz[0]), Number(tb.xyz[1]), Number(tb.xyz[2])];
      if (!cur || cur.version !== Number(tb.version) || cur.file !== String(tb.file ?? "")
          || cur.xyz.some((v, i) => v !== xyz[i])) {
        previewToolBasis.value = { file: String(tb.file ?? ""), version: Number(tb.version), xyz };
        previewBasisPending.value = true;     // until bulkData applied (or needs nothing)
      }
    } else if (previewToolBasis.value !== null) {
      previewToolBasis.value = null;
      previewBasisPending.value = true;
    }
    // Preview re-parse in flight — present while the gateway's worker runs,
    // and (VP-I23) while the client still re-decodes the payload at a basis
    // the gateway verified: the check is not over for the operator until the
    // view shows its result — the same line, the same muted path.
    const pfWire = msg.preview_failed;
    const pf: PreviewFailed | null = pfWire && typeof pfWire === "object" && typeof pfWire.detail === "string"
      && typeof pfWire.program_id === "string"
      ? { programId: pfWire.program_id, file: String(pfWire.file ?? ""), why: String(pfWire.why ?? ""),
          detail: pfWire.detail, job: typeof pfWire.job === "number" ? pfWire.job : null,
          version: typeof pfWire.version === "number" ? pfWire.version : null }
      : null;
    const curPf = previewFailed.value;
    if ((pf === null) !== (curPf === null) || (pf && curPf && (pf.job !== curPf.job || pf.programId !== curPf.programId
        || pf.detail !== curPf.detail || pf.version !== curPf.version))) previewFailed.value = pf;
    const piWire = msg.preview_invalid;
    const pi: PreviewInvalid | null = piWire && typeof piWire === "object" && typeof piWire.program_id === "string"
      && typeof piWire.version === "number" ? { programId: piWire.program_id, version: piWire.version } : null;
    const curPi = previewInvalid.value;
    if ((pi === null) !== (curPi === null) || (pi && curPi && (pi.programId !== curPi.programId || pi.version !== curPi.version)))
      previewInvalid.value = pi;
    const rvWire = msg.preview_revalidated;
    const rv: PreviewInvalid | null = rvWire && typeof rvWire === "object" && typeof rvWire.program_id === "string"
      && typeof rvWire.version === "number" ? { programId: rvWire.program_id, version: rvWire.version } : null;
    const curRv = previewRevalidated.value;
    if ((rv === null) !== (curRv === null) || (rv && curRv && (rv.programId !== curRv.programId || rv.version !== curRv.version)))
      previewRevalidated.value = rv;
    const prWire = msg.preview_refresh;
    _frameHadRefresh = !!(prWire && typeof prWire === "object");
    _noteParseSeen(_frameHadRefresh ? prWire : null, rx);
    const pr = _frameHadRefresh ? prWire : (previewBasisPending.value
      ? { reason: "tool_offset", file: previewToolBasis.value?.file ?? previewRefresh.value?.file ?? "",
          expected_ms: null, started_ms: previewRefresh.value?.started_ms ?? null, queued: false, superseded: 0,
          program_id: previewRefresh.value?.programId ?? null, first: false, phase: "running" }
      : null);
    if (pr && typeof pr === "object") {
      const cur = previewRefresh.value;
      const sameParse = !!cur && cur.started_ms === (pr.started_ms ?? null) && cur.file === String(pr.file ?? "");
      const prId = typeof pr.program_id === "string" && pr.program_id ? pr.program_id : null;
      const prPhase = typeof pr.phase === "string" ? pr.phase : "running";
      if (!sameParse || cur!.reason !== String(pr.reason ?? "") || cur!.queued !== !!pr.queued
          || cur!.superseded !== Number(pr.superseded ?? 0) || cur!.programId !== prId
          || cur!.first !== (pr.first === true) || cur!.phase !== prPhase) {
        previewRefresh.value = {
          reason: String(pr.reason ?? ""), file: String(pr.file ?? ""),
          programId: prId, first: pr.first === true, phase: prPhase,
          expected_ms: typeof pr.expected_ms === "number" ? pr.expected_ms : null,
          started_ms: typeof pr.started_ms === "number" ? pr.started_ms : null,
          queued: !!pr.queued, superseded: Number(pr.superseded ?? 0),
          seenAt: sameParse ? cur!.seenAt : performance.now(),
        };
        _syncPreviewRefreshTimer();
      }
    } else if (previewRefresh.value !== null) {
      previewRefresh.value = null;
      _syncPreviewRefreshTimer();
    }
  });

  book("records", () => {
    // preview_origin / run_basis: reassigned only when the value changes (a
    // watcher keyed on them must not fire 30 times a second).
    const poKey = msg.preview_origin ? JSON.stringify(msg.preview_origin) : "";
    if (poKey !== _previewOriginKey) {
      _previewOriginKey = poKey;
      previewOrigin.value = parsePreviewOrigin(msg.preview_origin);
    }
    const ddKey = msg.drift_decision ? JSON.stringify(msg.drift_decision) : "";
    if (ddKey !== _driftDecisionKey) {
      _driftDecisionKey = ddKey;
      driftDecision.value = parseDriftDecision(msg.drift_decision);
    }
    const pwKey = msg.preview_wait ? JSON.stringify(msg.preview_wait) : "";
    if (pwKey !== _previewWaitKey) {
      _previewWaitKey = pwKey;
      previewWait.value = parsePreviewWait(msg.preview_wait);
    }
    const cbKey = msg.coord_basis ? JSON.stringify(msg.coord_basis) : "";
    if (cbKey !== _coordBasisKey) {
      _coordBasisKey = cbKey;
      coordBasis.value = parseCoordBasis(msg.coord_basis);
    }
    const smKey = msg.surface_map ? JSON.stringify(msg.surface_map) : "";
    if (smKey !== _surfaceMapKey) {
      _surfaceMapKey = smKey;
      surfaceMap.value = parseSurfaceMap(msg.surface_map);
    }
    const srKey = msg.surface_scan ? JSON.stringify(msg.surface_scan) : "";
    if (srKey !== _scanRunKey) {
      _scanRunKey = srKey;
      scanRun.value = parseScanRun(msg.surface_scan);
    }
    const caKey = msg.comp_ask ? JSON.stringify(msg.comp_ask) : "";
    if (caKey !== _compAskKey) {
      _compAskKey = caKey;
      compAsk.value = parseCompAsk(msg.comp_ask);
    }
    compUnanswered.value = msg.comp_unanswered === true;
    const rbKey = msg.run_basis ? JSON.stringify(msg.run_basis) : "";
    if (rbKey !== _runBasisKey) {
      _runBasisKey = rbKey;
      runBasis.value = parseRunBasis(msg.run_basis);
    }
  });

  book("flags", () => {
    const ts = msg.preview_table_stale;
    if (ts && typeof ts === "object") {
      const reason = String(ts.reason ?? ""), why = String(ts.why ?? "");
      if (previewTableStale.value?.reason !== reason || previewTableStale.value?.why !== why) {
        previewTableStale.value = { reason, why };
      }
    } else if (previewTableStale.value !== null) {
      previewTableStale.value = null;
    }
    // Reader staleness — set when gateway flag present, clear otherwise.
    const stale = msg.reader_stale === true;
    if (readerStale.value !== stale) readerStale.value = stale;

    // Safety-chain completeness — reason string when present, null otherwise.
    const sci = typeof msg.safety_chain_incomplete === "string" ? msg.safety_chain_incomplete : null;
    if (safetyChainIncomplete.value !== sci) safetyChainIncomplete.value = sci;
  });

  book("run_from_line", () => {
    const spindleOpen = msg.rfl_spindle_open != null;
    if (spindleOpen && !_rflSpindleOpen) pushMessage(OPERATOR_DISPLAY, "Run from line: the spindle may still be running — check it");
    _rflSpindleOpen = spindleOpen;

    // RFL guard progress (rfl_status rides the status fanout; ts dedupes —
    // the same phase repeats on every frame until the next one). Failures →
    // operator error; key progress phases → display message, so the operator
    // sees what the machine is doing during the pre-measure sequence.
    const rfl = msg.rfl_status;
    if (rfl && rfl.ts !== _lastRflTs) {
      _lastRflTs = rfl.ts;
      // the sequence's id and attempt (start message v3 §D.2): the page's
      // start attempt ends on ITS sequence's status only
      rflStatus.value = { phase: String(rfl.phase ?? ""), ok: rfl.ok !== false, error: typeof rfl.error === "string" ? rfl.error : "",
                          seq_id: typeof rfl.seq_id === "number" ? rfl.seq_id : undefined,
                          attempt: typeof rfl.attempt === "number" ? rfl.attempt : null };
      const phaseText: Record<string, string> = {
        measuring: "Run-from-line: measuring tool via MDI…",
        safe_z: "Run-from-line: retracting to safe Z…",
        starting: "Run-from-line: starting program…",
      };
      if (rfl.ok === false) {
        pushMessage(OPERATOR_ERROR, `Run-from-line ${rfl.phase}: ${rfl.error || "failed"}`);
      } else if (phaseText[rfl.phase]) {
        pushMessage(OPERATOR_DISPLAY, phaseText[rfl.phase]!, "status");
      }
    }
  });

  book("config", () => {
    const cw = msg.config_warning;
    if (cw) {
      const units = cw.units === true;
      if (configWarning.value?.reason !== cw.reason || configWarning.value?.units !== units) {
        configWarning.value = { reason: cw.reason, units };
      }
    } else if (configWarning.value !== null) {
      configWarning.value = null;
    }
  });

  // Buffer status as plain data — flush to reactive ref once per rAF.
  // When messages queue up, only the latest triggers Vue reactivity.
  _pendingStatus = msg;
  _baseLost = false;
  // its own receipt, or none — never an older frame's (Codex R742 Q742-1)
  _pendingLastRx = typeof rxWorker === "number" && rxWorker > 0 ? rxWorker : undefined;
  _pendingLastRxPage = _pendingLastRx !== undefined && typeof rx === "number" && rx > 0 ? rx : undefined;
  _pendingConn = _conn;   // the connection it came on — checked at the flush (R516 B)
  _pendingGen = _connGen;
  _pendingErrSeq = _errSeq;
  if (!_flushScheduled) {
    _flushScheduled = true;
    requestAnimationFrame(_flushPending);
  }
}

// The gateway's parse in flight as this page SAW it (Codex R183 VP183-01):
// each parse's first and last status frames, by the frame's socket receipt
// on this page's clock. The gateway names the parse by its job (the trace's
// `job`, Codex R185 — no match on its start time; `started_ms`, its wall
// clock, rides along). Information beside the report's proof, which orders
// the parse's own bounds against paired heartbeats (viewerPerf `hb_pairs`).
let _parseSeen: { key: string; job: number | null; started: number | null; reason: string } | null = null;
function _parseSeenOff(rxMs: number | null, why?: string): void {
  if (_parseSeen) emitTelemetry("preview.parse_seen", { state: "off", job: _parseSeen.job, started_ms: _parseSeen.started,
                                                        rx_ms: rxMs, ...(why ? { why } : {}) });
  _parseSeen = null;
}
function _noteParseSeen(pr: any, rx: number | undefined): void {
  const rxMs = typeof rx === "number" && rx > 0 ? Math.round((rx - performance.timeOrigin) * 10) / 10 : null;
  if (!pr) { _parseSeenOff(rxMs); return; }
  const job = typeof pr.job === "number" ? pr.job : null;
  const started = typeof pr.started_ms === "number" ? pr.started_ms : null;
  const key = job !== null ? `j${job}` : `s${started}`;
  if (_parseSeen && _parseSeen.key === key) return;
  _parseSeenOff(rxMs);
  _parseSeen = { key, job, started, reason: String(pr.reason ?? "") };
  emitTelemetry("preview.parse_seen", { state: "on", job, started_ms: started, reason: _parseSeen.reason, rx_ms: rxMs });
}

// Hoisted rAF callback (WS-E): one module-level function instead of a fresh
// closure per scheduled flush on the 30 Hz status path.
function _flushPending(): void {
  _flushScheduled = false;
  if (_pendingStatus) {
    // Fold the bulk carry in HERE — the last moment before the object becomes
    // `status.value`, so it always carries the freshest fetched value even if
    // that fetch resolved while this frame was sitting in the buffer.
    const carry = _pendingStatus;
    book("bulk", () => _applyBulkCarry(carry));
    const rx = _pendingRx > 0 ? _pendingRx : undefined;
    if (rx !== undefined) _rxOf.set(_pendingStatus, rx);
    _pendingRx = 0;
    const lastRx = _pendingLastRx, lastRxPage = _pendingLastRxPage;
    _pendingLastRx = undefined; _pendingLastRxPage = undefined;
    const st = _pendingStatus;
    // a status recorded for THIS connection and THIS epoch, adopted now (an
    // older frame, another connection's, a hidden page's opens nothing)
    const qualifies = _pendingConn === _conn && typeof st.vis_epoch === "number" && st.vis_epoch === _visEpoch && !_pageHidden;
    _adoptionOf.set(st, {
      conn: _pendingConn, epoch: typeof st.vis_epoch === "number" ? st.vis_epoch : null,
      qualifies: qualifies && rx !== undefined, receipt: rx, adoptedAt: performance.timeOrigin + performance.now(),
      lastReceipt: lastRx, lastReceiptPage: lastRxPage,
    });
    status.value = st;
    // adopted together: the status and that it is this connection's
    statusFresh.value = _pendingGen === _connGen;
    const now = _pageNow();
    if (_shown && now - (_shown.rx ?? _shown.at) > STATUS_MAX_AGE_MS) _run++;
    _shown = { conn: _pendingConn, epoch: typeof st.vis_epoch === "number" ? st.vis_epoch : null,
               err: _pendingErrSeq, rx: lastRxPage, at: now };
    if (!statusValidNow()) _run++;   // (the one that ends a `status_stopped` too: asked before it is taken back)
    // an error ends with the ADOPTION of a status received after it: until
    // then the page shows the state from before it (MT806-01)
    if (_pendingErrSeq === _errSeq) lcncError.value = null;
    if (statusStopped.value && _publishedAfter(st, statusStopped.value.at)) statusStopped.value = null;
    if (statusShownCurrent()) statusCurrent.value = true;
    _pendingStatus = null;
    for (const fn of _adoptListeners) {
      try { fn(st); } catch (e) { console.error("[status] adoption listener failed:", e); }
    }
    if (qualifies && !startAdmitted()) {
      _admitted = { conn: _conn, epoch: _visEpoch };
      for (const fn of _admitListeners) {
        try { fn(); } catch (e) { console.error("[status] start admission listener failed:", e); }
      }
    }
  }
}

/** The gateway has a connection to LinuxCNC and publishes no status (its
 *  `status_stopped`, after 5 s): which part of its cycle stands, and why. While
 *  it stands no status decides anything or is shown as current, however late
 *  it was received (Codex R818 MT-I302): one buffered here or held up in a
 *  send was published before. It ends with the adoption of a status PROVEN to
 *  be published after `at` (the gateway's clock), or with the connection. */
export const statusStopped = ref<{ part: string; why: string; at: number | null } | null>(null);
export function handleStatusStopped(msg: { part?: unknown; why?: unknown; at?: unknown }): void {
  statusStopped.value = { part: String(msg.part ?? ""), why: String(msg.why ?? ""),
                          at: typeof msg.at === "number" ? msg.at : null };
  _run++;
  statusCurrent.value = false;
}
function _publishedAfter(st: any, at: number | null): boolean {
  const pub = st.trip_basis?.t_pub;
  return at === null || (typeof pub === "number" && pub > at);
}

/** status_error frame: surface the error; clients list still updates. */
export function handleStatusError(msg: any): void {
  _errSeq++;
  _run++;
  statusCurrent.value = false;
  lcncError.value = msg.error;
  if (msg.clients != null) {
    mergeStatusPatch({ clients: msg.clients });
  }
}

/**
 * Merge fields into the CURRENT status object.
 *
 * Only for values the SERVER re-sends on every status envelope (the
 * status_error clients list), because the next full status frame replaces the
 * whole object and anything not re-sent is gone. Bulk channels that are
 * fetched over HTTP — surface points, comp grid — must use noteBulkData()
 * instead, or they survive at most one animation frame (ledger F1).
 */
export function mergeStatusPatch(patch: Record<string, any>): void {
  status.value = { ...(status.value ?? {}), ...patch };
}

/**
 * HTTP-fetched bulk channels, carried across status frames.
 *
 * These arrive out of band: the gateway pings a version over the socket and
 * the client fetches the payload separately, so the value is NOT part of any
 * status envelope. Writing it into `status.value` alone lasted at most one rAF
 * — the next frame replaced the whole object — which left
 * `status.value.surface_points` permanently `undefined` for any consumer that
 * was not already latching it in a watcher.
 *
 * Same shape as the `tool_meta` carry above: the value is folded into the
 * INCOMING message before it becomes `_pendingStatus`, so it is part of the
 * object that survives the flush. The stored value is reused BY REFERENCE —
 * consumers watch these arrays by identity, and a fresh copy per tick would
 * rebuild an InstancedMesh 30 times a second. The version rides alongside so
 * consumers can act on the EDGE rather than on every frame.
 */
const _bulkCarry = new Map<string, { version: number; value: any }>();

export function noteBulkData(key: string, version: number, value: any): void {
  _bulkCarry.set(key, { version, value });
  // Land it on the current object too, so a consumer watching status.value
  // sees it in this tick rather than waiting for the next status frame.
  status.value = {
    ...(status.value ?? {}),
    [key]: value,
    bulk_versions: _bulkVersions(),
  };
}

/**
 * Drop every carried bulk value.
 *
 * Test isolation only — the carry is module-level and deliberately outlives a
 * reconnect (resetOnClose does NOT touch it), so without this a suite's tests
 * would leak values into each other. Production has no caller.
 */
export function clearBulkCarry(): void {
  _bulkCarry.clear();
}

function _bulkVersions(): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [k, v] of _bulkCarry) out[k] = v.version;
  return out;
}

function _applyBulkCarry(msg: any): void {
  if (_bulkCarry.size === 0) return;
  for (const [k, v] of _bulkCarry) {
    if (msg[k] === undefined) msg[k] = v.value;   // by reference, see above
  }
  msg.bulk_versions = _bulkVersions();
}

/** WS close: latency readouts and RTT anchors are connection-scoped. */
export function resetOnClose(): void {
  scanRun.value = null; _scanRunKey = "";
  compAsk.value = null; _compAskKey = "";     // its question is the gateway's: the next frame says it
  compUnanswered.value = false;
  statusStopped.value = null;
  // the connection's status ends with it: a status still waiting for its
  // rAF is the closed connection's and is never adopted; nothing is fresh
  // until the next connection's first status is (R506)
  _connGen++;
  _pendingStatus = null;
  _pendingRx = 0;
  _pendingLastRx = undefined; _pendingLastRxPage = undefined;
  // … and so does the collision start admission, at the SAME boundary (Codex
  // R555 MT-I81): a replaced worker (`spawned`, no close) left it open on the
  // old connection's adopted status until the new one's open
  noteConnectionEdge();
  statusFresh.value = false;
  statusCurrent.value = false;
  _shown = null;
  _baseLost = false;   // the next connection begins with a full status
  // a parse seen on the closed socket: its end is not seen here (a restarted
  // gateway numbers its jobs from 1 again)
  _parseSeenOff(null, "closed");
  latency.value = null;
  networkLatency.value = null;
  _tsBooking = null;   // the booking was this connection's (P2)
  _probeState = {};    // and so were these (P5)
  // the run record and the publication origin were this connection's
  // (start message path 2, P6-d v4 P2.9 / C4, Codex R462): cleared WITH
  // their keys, so the same record on the next connection is taken again
  runBasis.value = null;
  previewOrigin.value = null;
  _runBasisKey = "";
  _previewOriginKey = "";
  rflStatus.value = null;
  _heartbeatSentAt = _rtSentAt = 0;
  // The carry deliberately SURVIVES a reconnect: the surface map on screen did
  // not stop being true because the socket blipped, and the gateway re-pings
  // its version on the new connection anyway.
}
