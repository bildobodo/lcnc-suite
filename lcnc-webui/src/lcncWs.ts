// lcncWs — WS orchestrator (frontend split program, A1).
//
// The former 1,100-line monolith is now five leaf modules under src/ws/
// (halshowStore, bulkData, telemetry, wsTransport, statusStore) with this
// file as the single orchestrator: it owns the connection-level reactive
// state (connected/armed/serverShuttingDown/lastReply), relays worker events,
// decodes frames and dispatches them to the owning store. Consumers keep
// importing EVERYTHING from "./lcncWs" — the barrel re-exports below are the
// stable surface (pinned by lcncWs.exports.test.ts).
//
// Layering rules (ledger): ws/* modules are leaves and never import this
// file or each other; reassigned scalars stay private to their owning module
// (eslint bans `export let`); cross-module signals travel via function calls
// (noteHeartbeatSent), never shared mutable state.
import { ref } from "vue";
import { setConnKey } from "./connKey";
import { decode as msgpackDecode } from "@msgpack/msgpack";
import { type WsCommand, OPERATOR_ERROR, isQueueSafe } from "./lcnc";
import { updateServerCache, loadDisplayDefaults, registerSettingsSaver, noteOwnSaveReply, dropPendingSaves, devicesVersion, invalidateServerSettings } from "./defaults";
import { onDeviceRebind, recheckDeviceToken } from "./deviceToken";
import { noteSaveReply, noteSaveConnectionLost, noteSaveServerState } from "./settingsSaveStatus";
import { noteArmed } from "./confirmedSaves";
import { enableWakeLock, disableWakeLock } from "./wakeLock";
import { applyHalshowSnapshot, applyHalshowUpdate, resetHalshow } from "./ws/halshowStore";
import { emitTelemetry } from "./ws/telemetry";
import { sendRefusal, type StopCommand } from "./commandDirection";
import { macroFilesVersion } from "./macroFiles";
import { noteClockExchange, noteHeartbeatReply, noteHeartbeatSentAt, receiptOnPage, resetClockRelation } from "./viewerPerf";
import { ACTION_OF_CMD, noteActionConnectionLost, noteActionFire, noteActionReply, noteActionTransport,
         noteStatusReceived } from "./actionTelemetry";
import {
  buildWsUrl, captureArmedForResume, connectTransport, rebindTransport,
  persistArmedForReload, postWorkerConfig, postWorkerProbe, sendCommand, setTransportVisEpoch, terminateTransport,
} from "./ws/wsTransport";
import {
  fetchCompGrid, fetchSurfacePoints, resetBulkVersionsOnClose,
  handleToolTableChanged, handleViewerGcode, handleViewerGcodeReady, handleViewerInit,
} from "./ws/bulkData";
import {
  book, handleStatusError, handleStatusMessage, handleStatusStopped, handleStartAskVoided, noteBulkData, noteStatusLost,
  noteFrameSample, noteHeartbeatSent, notePong, pushMessage,
  rebaseStatusDelta, resetOnClose, safetyTrip, noteVisibility, noteConnectionEdge,
} from "./ws/statusStore";
export { statusFresh } from "./ws/statusStore";

// ---------- Connection-level state (owned here) ----------
export const connected = ref(false);
export const armed = ref(false);        // server-authoritative — driven by gateway messages
export const lastReply = ref<any>(null);
// Server is mid-shutdown (FastAPI lifespan teardown). Set when the gateway
// broadcasts `{type: "server_shutdown"}` immediately before closing WS
// connections. Distinguishes a planned shutdown from a network blip so the
// UI can show "Server shutting down" instead of the generic reconnect state.
// Cleared on the next successful WS open.
export const serverShuttingDown = ref(false);

// ---------- Barrel re-exports (the stable consumer surface) ----------
// Status stream, message center, timing stats (split out, A1.5).
export {
  status, lcncError, safetyTrip, tripReasonLabel, readerStale, safetyChainIncomplete, configWarning,
  previewRefresh, previewRefreshElapsedMs, previewRefreshLabel, previewRefreshPct, type PreviewRefresh,
  previewFailed, type PreviewFailed, previewInvalid, type PreviewInvalid, previewRevalidated,
  previewTableStale, previewBasisPending, previewOrigin, runBasis, rflStatus, startAskVoided, driftDecision, previewWait, statusReceiptOf,
  statusAdoptionOf, type StatusAdoption,
  startAdmitted, onStartAdmission,
  coordBasis,
  surfaceMap, scanRun, compAsk, compUnanswered,
  latency, networkLatency, timingStats, messages, unreadCount,
  resetTimingStats, getTimingCsv, dismissMessage, clearAllMessages, markMessagesRead,
  pushMessage,
  type LcncMessage, type WsStatus, type TimingComponentStats, type TimingStats,
} from "./ws/statusStore";
// Viewer payloads, preview worker, gcode text, surface/comp-grid (A1.2).
// previewLoadError is surfaced in App.vue's status banner so the operator
// sees "preview is stale" rather than a possibly outdated toolpath.
export {
  viewerInit, viewerGcode, toolTableVersion, gcodeContent, gcodeRevision, gcodeTextRevision, gcodeTextSource, previewLoadError, previewParseError,
  previewDecoding, previewDecodeFailure, previewJob,
  previewRefusal,
  gcodeProgramId, gcodeLinesBound, gcodeTextState, activeProgramId, previewWaitView,
  type ViewerPart, type KinematicsList, type ViewerInit, type ViewerGcode,
} from "./ws/bulkData";
// Browser → server telemetry batcher (A1.3). Its four lifecycle/error
// listeners live with it; the visibilitychange handler stays HERE because it
// also drives the WS worker — cross-module orchestration is this file's job.
export { emitTelemetry } from "./ws/telemetry";
// HALshow live state (A1.1).
export {
  halPins, halSignals, halParams, halInitialized,
  type HalPin, type HalSignalPin, type HalSignal, type HalParam,
} from "./ws/halshowStore";

/** A check during a run computed a real slice that began after witness tick
 *  `tick` (its word number `n`): the WS worker carries the highest such word
 *  on every heartbeat it sends after (Codex R186 — the causal link). */
export function noteWitnessDone(tick: number, n: number): void {
  postWorkerProbe({ type: "witness", tick, n });
}

/** One exchange of the page ↔ worker clock relation (viewerPerf): the age of
 *  the shown status hangs on it (status truth S2) — one as the connection
 *  opens, one per heartbeat and one with the status frames, at most every
 *  CLOCK_EVERY_MS of the worker's time. */
const CLOCK_EVERY_MS = 250;
let clockAskedRx = 0;
function probeClock(): void {
  postWorkerProbe({ type: "clock", p0: performance.timeOrigin + performance.now() });
}
function probeClockWith(rx: number | undefined): void {
  if (rx === undefined || Math.abs(rx - clockAskedRx) < CLOCK_EVERY_MS) return;
  clockAskedRx = rx;
  probeClock();
}

// Tab visibility changes — the known storm trigger.
//   1. Emit a telemetry event for the trace bus (off-band signal).
//   2. Send a `tab_visibility` WS command so the gateway can skip status
//      fan-out to this client while hidden — backgrounded tabs stop draining
//      the WS, fill the kernel TCP buffer, and stall the gateway's asyncio
//      loop. Suppressing fan-out at the source eliminates the feedback loop.
const _onVisibility = () => {
  const hidden = document.hidden;
  emitTelemetry("tab.visibility", {
    visibilityState: document.visibilityState,
    hidden,
    // on the perf rows' clock (plan guided v2 §1): the page's own edge
    t: Math.round((performance.timeOrigin + performance.now()) * 10) / 10,
  });
  // A new visibility epoch (plan checks v3 §2): the collision start
  // admission closes until a status recorded for it is adopted.
  const epoch = noteVisibility(hidden);
  setTransportVisEpoch(epoch);
  // Relay to the worker, which owns the socket. When becoming visible, also
  // request an immediate heartbeat so the gateway's last_hb is fresh at once.
  postWorkerConfig({ hidden, epoch, fireHeartbeat: !hidden });
};
if (typeof window !== "undefined") {
  document.addEventListener("visibilitychange", _onVisibility);
}

/** The connection is gone — closed, or left for another device binding:
 *  what belonged to it ends here. */
function connectionGone() {
  connected.value = false;
  noteConnectionEdge();       // its frames, flushed later, open no check start (R516 B)
  noteSaveConnectionLost();   // a settings save in flight is not saved (UX-08)
  settleAwaitedReplies();     // a request in flight has no answer coming
  armed.value = false;        // the next connection starts disarmed
  noteArmed(false);
  setConnKey(null);           // the key died with its connection (button gates BG-14)
  try { disableWakeLock(); } catch { /* ignored */ }
  resetOnClose();             // latency readouts + RTT anchors are connection-scoped
  // Bulk version sentinels are connection-scoped too: the gateway re-pings
  // versions per connection, and those pings are the only fetch trigger.
  resetBulkVersionsOnClose();
  // Server forgets per-client halshow subscription on disconnect — clear
  // so the panel honestly shows "no data" (see halshowStore.resetHalshow).
  resetHalshow();
}

export function connectWs() {
  // The worker owns reconnect; connectWs is only called for the initial
  // connection and on HMR (connectTransport tears down any prior worker).
  const wsUrl = buildWsUrl();
  // Identify the browser engine in the trace: WS-delivery behavior differs per
  // engine (WebKit proxies worker WebSocket I/O via the main thread; Chromium
  // uses a separate network process), which matters for hb-stall attribution.
  // Host only — the URL may carry the auth token, which must not hit the trace.
  emitTelemetry("ws.client_env", { ua: navigator.userAgent, ws_host: new URL(wsUrl).host });
  // The stored device token changed (another tab's first start won, R336):
  // this tab binds anew — a NEW connection, unarmed; what it had not saved
  // yet does not move to the other profile.
  onDeviceRebind(() => {
    emitTelemetry("device.rebind", {});
    // The old binding ends NOW, not when the new connection answers (Codex
    // R338 SS-I02): its unsaved changes, its saves in flight and its
    // requests end with their result; its settings stop acting (nothing is
    // saved, the simulation stops); its arm and its connection key go.
    dropPendingSaves("device binding renewed — not saved");
    invalidateServerSettings();
    connectionGone();
    rebindTransport();
  });
  connectTransport(wsUrl, onWorkerMessage);
}

// Relay of worker → main events. Reactive ref updates that used to live in
// ws.onopen / ws.onclose / ws.onmessage stay here on the main thread.
function onWorkerMessage(m: any) {
  switch (m?.type) {
    case "open":
      emitTelemetry("ws.open", { dt_ms: m.dtMs, attempt: m.attempt });
      probeClock();
      noteConnectionEdge();       // a new connection: its own status opens the start admission
      connected.value = true;
      serverShuttingDown.value = false;
      macroFilesVersion.value++;   // the macro list as this gateway has it
      recheckDeviceToken();        // a reconnect reads the stored token again (R336)
      // Acquire screen wake-lock if enabled (not gated on armed, so passive
      // viewer tabs stay awake too). Released on close.
      try {
        if (loadDisplayDefaults().keepAwake) void enableWakeLock();
      } catch { /* defaults may be unavailable pre-init; fine */ }
      break;

    case "close":
      emitTelemetry("ws.close", {
        code: m.code, reason: m.reason, clean: m.wasClean, since_attempt_ms: m.sinceAttemptMs,
      });
      // Capture armed state FIRST so the worker's NEXT reconnect hello can
      // ask the gateway to restore armed=true via a still-valid armed-resume
      // hold — connectionGone() disarms the page.
      captureArmedForResume(armed.value);
      connectionGone();
      endStopsSentOn();   // a reply sent for on this connection cannot come (R525 MT-I66)
      noteActionConnectionLost();   // passive telemetry (after the page's own handling)
      // The binding ends with its connection too (Codex R339 SS-I02): what
      // was not saved does not go to the next connection, and nothing acts
      // or saves on the device's settings until the next connection's
      // settings_init — the same profile or not (another gateway, another
      // machine configuration).
      dropPendingSaves("connection lost — not saved");
      invalidateServerSettings();
      // Server-going-away close codes double as a shutdown signal: the
      // gateway closes 1001 on lifespan teardown, uvicorn closes 1012 on
      // graceful restart. The explicit server_shutdown frame is the richer
      // path, but it cannot arrive when uvicorn cancels WS tasks before
      // lifespan runs (A1 smoke: browser saw the close with no frame) —
      // the code is then the only signal that does. 1006 (process died
      // mid-flight) is indistinguishable from a network blip by design.
      if (m.code === 1001 || m.code === 1012) serverShuttingDown.value = true;
      break;

    case "attempt":
      emitTelemetry("ws.connect.attempt", {
        attempt: m.attempt, last_close_code: m.lastCloseCode, gap_ms: m.gapMs, probed: m.probed,
      });
      break;

    case "reconnecting":
      // No-op: the subsequent "attempt" carries the telemetry on actual retry.
      break;

    case "probe":
      // The worker's HTTP reconnect gate (GET /ready) changed state: down (first
      // failed probe of an outage), still_down (≤ 1/min), up (the socket opens next).
      emitTelemetry("ws.probe", { phase: m.phase, probes: m.probes, down_ms: m.downMs });
      break;

    case "hbsent":
      noteHeartbeatSent();   // RTT anchor crossed by function call only (A1 rule)
      // the worker's own send stamp and number (viewerPerf's bound) and the
      // witness word it had by then (the R overlap's causal link, Codex R186)
      noteHeartbeatSentAt(m.at, m.seq, m.dt, m.dn);
      // one exchange of the page ↔ worker clock relation a heartbeat
      probeClock();
      break;

    case "clock":
      noteClockExchange(m.p0, m.w, performance.timeOrigin + performance.now());
      break;

    case "spawned":
      resetClockRelation();   // a new worker: a new clock relation
      // A new worker is a new connection, with or without a close event
      // (connectWs replaces the worker at the start and on HMR; a rebind
      // and a respawn too): the old one's status ends HERE, before the new
      // open (Codex R525-H1) — the kept bulk data stays (resetOnClose) —
      // and the replaced worker's words never come (R525 MT-I66).
      resetOnClose();
      _stopOwned.clear();
      break;

    case "hbslip":
      // The worker's own 1 Hz heartbeat timer fired late → the worker thread was
      // starved. This is the browser side of a gateway client-heartbeat stall
      // (safety.hb_stall_disarmed) — emit so stalls are visible end-to-end
      // (browser → gateway → HAL). framesRelayed tells busy-relaying from
      // CPU-starved (#35).
      emitTelemetry("ws.hb_slip", { gap_ms: m.gapMs, frames_relayed: m.framesRelayed });
      break;

    case "hbdeliv":
      // The worker's timer fired ON TIME but delivery looks stalled: last tick's
      // 19-byte heartbeat is still in the socket buffer after a full second
      // (buffered > 0 — send path frozen) and/or nothing has been received from
      // the gateway despite 5–30 Hz status flow (rxGapMs — inbound stalled too).
      // Distinguishes browser-send-path stalls (e.g. WebKit routing worker WS
      // through a jammed main thread) from network/VM-link stalls.
      emitTelemetry("ws.hb_delivery_stall", { buffered: m.buffered, rx_gap_ms: m.rxGapMs });
      break;

    case "bufferpressure":
      // State-transition event (start | sustained | recover), not a per-second
      // sample — see wsWorker startBufferSampler (P0).
      emitTelemetry("ws.send_buffer_pressure", {
        phase: m.phase, buffered_bytes: m.buffered,
        peak_bytes: m.peak, duration_ms: m.durationMs,
      });
      break;

    case "error":
      if (m.kind === "hello_send_failed") {
        // Hello is the foundation of session-id resume — surface loudly rather
        // than swallow, per [[no-silent-fallbacks]].
        emitTelemetry("ws.hello_send_failed", { error: m.msg });
      } else if (m.kind === "ws_error") {
        emitTelemetry("ws.error", { type: m.msg });
      } else if (m.kind === "dropped_command") {
        // A mutating command was dropped because the socket was closed
        // (issue #18). Surface to the operator and the telemetry timeline.
        // A TRACKED request (a stop whose button answers, central Abort)
        // is told at its control; the message center keeps it as protocol
        // only — ONE channel per trigger.
        emitTelemetry("ws.dropped_command", { cmd: m.msg, req_id: m.req_id ?? null });
        const tracked = noteTransport(m.req_id, "dropped");
        noteActionTransport(m.req_id, "dropped");
        pushMessage(OPERATOR_ERROR, `Command dropped — not connected: ${m.msg}`, tracked ? "log" : "notify");
      } else if (m.kind === "send_failed") {
        // send() threw on an OPEN socket (died mid-send) — the command is
        // as lost as a dropped one; give it the same operator visibility.
        emitTelemetry("ws.send_failed", { cmd: m.msg, req_id: m.req_id ?? null });
        const tracked = noteTransport(m.req_id, "send_failed");
        noteActionTransport(m.req_id, "send_failed");
        pushMessage(OPERATOR_ERROR, `Command send failed — connection lost: ${m.msg}`, tracked ? "log" : "notify");
      } else {
        emitTelemetry("ws.worker_error", { error_kind: m.kind, msg: m.msg });
      }
      break;

    case "message":
      onFrame(m.data, m.rx);
      break;

    case "sent":
      noteTransport(m.req_id, "sent");
      noteActionTransport(m.req_id, "sent");   // passive: the page's receipt of `sent`
      break;
  }
}

// Decode + dispatch one relayed frame. `data` is a string (JSON) or
// ArrayBuffer (msgpack), transferred from the worker. msgpack decode stays
// on the main thread by design. Every frame type dispatches into its owning
// module — the e2e liveness specs (frames.spec.ts) pin each path through to
// the rendered DOM, so a dead case here cannot pass the gate.
function onFrame(data: string | ArrayBuffer, rx?: number) {
    let msg: any;
    const _t0 = performance.now();
    try {
      if (typeof data === "string") {
        msg = JSON.parse(data);
      } else {
        // Binary frame (msgpack). ArrayBuffer because binaryType = "arraybuffer".
        msg = msgpackDecode(new Uint8Array(data));
      }
    } catch (e) {
      // A frame the gateway sent but we can't decode is a protocol fault,
      // not a display concern — put it on the trace bus, not just the console.
      console.error("WS: decode failed", e);
      emitTelemetry("ws.decode_failed", {
        error: String(e),
        binary: typeof data !== "string",
        bytes: typeof data === "string" ? data.length : data.byteLength,
      });
      noteStatusLost();   // it may have been a status: no delta builds on what is missing
      return;
    }
    // apart from the decoding: a measurement that throws loses no status
    book("frame_sample", () => {
      noteFrameSample("ws_bytes", typeof data === "string" ? data.length : data.byteLength);
      noteFrameSample("decode", performance.now() - _t0);
    });

    // Server-authoritative armed state — update from every message that carries
    // it, and mirror to sessionStorage (change-only) so a page reload can
    // request armed-resume against the gateway's hold.
    if (msg.armed !== undefined) {
      armed.value = msg.armed;
      // in the order of the messages: a disarm bars what still waits
      book("armed", () => { noteArmed(msg.armed === true); persistArmedForReload(msg.armed === true); });
    }

    if (msg.type === "server_shutdown") {
      // Lifespan broadcast immediately before WS close. Mark explicit so the
      // UI can distinguish from a network blip during the brief window
      // before onclose fires.
      serverShuttingDown.value = true;
      return;
    }

    if (msg.type === "pong") {
      notePong();
      return;
    }

    // Server-side status deltas: rebase onto the latest known data, then fall
    // through as a normal status (rebaseStatusDelta rewrites msg.type).
    if (msg.type === "status_delta" && !rebaseStatusDelta(msg)) {
      // a delta with no full status of THIS connection under it is never
      // adopted (R506 nostatus): the gateway's next full frame is
      emitTelemetry("ws.delta_without_base", {});
      return;
    }

    if (msg.type === "status") {
      // a heartbeat's answer: the round trip timed in the worker (viewerPerf)
      book("heartbeat_reply", () => {
        if (msg.timing) noteHeartbeatReply(rx, msg.timing.server_ms, msg.timing.hb_seq, msg.timing.g_mono_ms, msg.timing.g_pid);
      });
      probeClockWith(rx);
      book("received", () => noteStatusReceived(msg));   // its publication's stamp (the action rows' recording bound)
      // its age runs from the worker's receipt, at its earliest time on this
      // page's clock (the two-way relation, Codex R186) — none without one
      handleStatusMessage(msg, receiptOnPage(rx), typeof rx === "number" ? rx : undefined);
    } else if (msg.type === "status_error") {
      handleStatusError(msg);
    } else if (msg.type === "status_stopped") {
      handleStatusStopped(msg);
    } else if (msg.type === "reply") {
      // The hello reply names this connection's key for protected HTTP
      // writes (button gates BG-14); the same for every hello on it.
      if (typeof msg.conn_key === "string" && msg.conn_key) setConnKey(msg.conn_key);
      lastReply.value = msg;
      // A caller that WAITED for this reply (request()) reports the outcome
      // itself, where the operation began — the generic line said it twice.
      const awaited = typeof msg.req_id === "string" ? _awaited.get(msg.req_id) : undefined;
      awaited?.(msg);
      const ownedStop = noteStopReply(msg.req_id);   // a stop's button owns its reply (R525 MT-I66)
      noteActionReply(msg.req_id, msg);   // passive telemetry (Start/Pause/Resume/Abort rows)
      // A reply to one of this tab's OWN settings saves names the section's
      // new revision — or, when another writer changed it since (stale), its
      // current state (settings split, SS334-06). A save into another
      // device's profile never touches this tab's (Codex R338 SS-I01).
      if (msg.cmd === "save_settings" && typeof msg.req_id === "string") noteOwnSaveReply(msg.req_id, msg);
      // A settings save's reply moves the Settings header's status (UX-08).
      if (typeof msg.req_id === "string") noteSaveReply(msg.req_id, msg.ok !== false, msg.error);
      if (msg.ok === false && msg.error && !awaited) {
        // a stop's refusal past its button's wait: the button said "no
        // reply" — the protocol keeps what came after (R525 MT-I66)
        if (ownedStop) pushMessage(OPERATOR_ERROR, `Late reply to an earlier ${msg.cmd === "estop" ? "E-Stop" : "Abort"}: ${msg.error}`, "log");
        else pushMessage(OPERATOR_ERROR, `Command: ${msg.error}`);
      }
    } else if (msg.type === "start_ask_voided") {
      handleStartAskVoided(msg);
    } else if (msg.type === "viewer_init") {
      handleViewerInit(msg);
    } else if (msg.type === "viewer_gcode") {
      handleViewerGcode(msg);
    } else if (msg.type === "viewer_gcode_ready") {
      handleViewerGcodeReady(msg);
    } else if (msg.type === "surface_points_ready") {
      // bulkData owns versioning/abort/decode; the sink hands the value to the
      // status carry, keyed by the version the ping carried, so it survives
      // every subsequent status frame (ledger F1 — it used to last one rAF).
      const sv = msg.version ?? 0;
      fetchSurfacePoints(sv, data => noteBulkData("surface_points", sv, data));
    } else if (msg.type === "comp_grid_ready") {
      const gv = msg.version ?? 0;
      fetchCompGrid(gv, data => noteBulkData("comp_grid", gv, data));
    } else if (msg.type === "tool_table_changed") {
      handleToolTableChanged(msg);
    } else if (msg.type === "settings_changed" || msg.type === "settings_init") {
      // The full blob is the only confirmation a page-hide (sendBeacon) save
      // gets (UX-08) — judged FIRST: a draft the blob proves not saved is a
      // failed one when the cache keeps or ends it (button gates BG-19).
      noteSaveServerState(msg.settings);
      updateServerCache(msg.settings, msg.revs, msg.device, msg.type === "settings_init");
      // (M8: the gateway makes no profile on its own any more — the note
      // "A new device profile was made …" went with the automatic profiles)
    } else if (msg.type === "jog_lease_expired") {
      jogLeaseFrameHandler?.(msg);   // jogLease.ts: that one gesture ends
    } else if (msg.type === "devices_changed") {
      devicesVersion.value++;   // the device views fetch the list again
    } else if (msg.type === "macros_changed") {
      macroFilesVersion.value++;
    } else if (msg.type === "halshow_snapshot") {
      applyHalshowSnapshot(msg);
    } else if (msg.type === "halshow_update") {
      applyHalshowUpdate(msg);
    }
}

// The jog lease's frames (P1b): jogLease.ts registers its handler — this
// module never imports it (jogLease sends through send() here).
let jogLeaseFrameHandler: ((msg: { id?: unknown; axes?: unknown; stop_failed?: unknown;
  error?: unknown; late_renewal?: unknown; reason?: unknown }) => void) | null = null;
export function setJogLeaseFrameHandler(h: typeof jogLeaseFrameHandler): void {
  jogLeaseFrameHandler = h;
}

// Request correlation (UI-12): every command carries a per-tab monotonic
// `req_id`; the gateway echoes it on EVERY reply path (ok, ok:false,
// preempted, superseded, queue-full), so a dialog matches the reply to the
// command IT sent — `lastReply.cmd` alone cannot tell two sessions apart.
const _tabId = Math.random().toString(36).slice(2, 8);
let _reqSeq = 0;
export function nextReqId(): string {
  return `${_tabId}-${++_reqSeq}`;
}

/**
 * Send a command. Returns the `req_id` it went out with, or null when
 * NOTHING was handed to the transport (no worker yet) — a null never
 * creates a pending state in a caller.
 */
export function send(obj: WsCommand): string | null {
  // An old status decides nothing (status truth S3): one place for every
  // command, whatever its control showed; a stop always goes out.
  _refused = sendRefusal(obj);
  _refusedCmd = obj;
  if (_refused !== null) { sayRefused(obj.cmd, _refused); return null; }
  // Classify here (main thread) where the structured command is visible.
  // Mutating/motion commands must not be queued+replayed across a reconnect
  // (issue #18); the worker drops them if the socket is closed.
  const req_id = nextReqId();
  // a Start / Pause / Resume / Abort: the worker says `sent` for it too (the
  // action row's receipt, plan guided v3 §4) — nothing else changes for it
  const action = ACTION_OF_CMD[obj.cmd] !== undefined;
  const posted = sendCommand(JSON.stringify({ ...obj, req_id }), obj.cmd, !isQueueSafe(obj.cmd),
                             action ? req_id : undefined, action);
  if (action) noteActionFire(obj.cmd, posted ? req_id : null);   // after the hand-over
  return posted ? req_id : null;
}

let _refused: string | null = null;
let _refusedCmd: WsCommand | null = null;
/** Why the last `send()` sent nothing, when it was the status or the shown
 *  position; null: it was not. Read right after a null. A caller whose sender
 *  may hold a command back BEFORE `send()` (App's `fire`: the gate, the busy
 *  latch) names the command: another one's reason is never its own. */
export function lastSendRefusal(cmd?: WsCommand): string | null { return cmd && _refusedCmd !== cmd ? null : _refused; }
// Said once per text and REFUSED_EVERY_MS, in the status line. A continuous
// jog says it at its own control (jogLease.ts).
const REFUSED_EVERY_MS = 3000;
let _refusedSaid: { text: string; at: number } | null = null;
function sayRefused(cmd: string, text: string): void {
  if (cmd === "jog_cont" || cmd === "jog_cont_multi" || cmd === "jog_change" || cmd === "jog_renew") return;
  const now = performance.now();
  if (_refusedSaid?.text === text && now - _refusedSaid.at < REFUSED_EVERY_MS) return;
  _refusedSaid = { text, at: now };
  pushMessage(OPERATOR_ERROR, `Not sent — ${text.charAt(0).toLowerCase()}${text.slice(1)}`);
}

// Replies a caller WAITS for, by req_id — a map, not a watch on lastReply:
// two replies in one tick would overwrite each other there.
const _awaited = new Map<string, (reply: any) => void>();

function settleAwaitedReplies(): void {
  for (const resolve of [..._awaited.values()]) resolve(null);
}

/**
 * Send a command and wait for ITS reply. Resolves `null` when nothing was
 * sent, on the timeout, or when the connection closes — never a guessed
 * success (after a timeout the command may still run: say "no reply", never
 * "not sent"). The caller reports a refusal itself; the generic "Command:"
 * line is left out. A command that depends on another's outcome belongs in
 * ONE gateway command (`mdi` with `vars`, Codex R16), not after an await.
 */
export function request(obj: WsCommand, timeoutMs = 5000): Promise<any | null> {
  return awaitReply(send(obj), timeoutMs);
}

/**
 * Wait for the reply to a command ALREADY sent — its req_id, what fire()
 * returns. Same contract as request(): `null` when nothing was sent, on the
 * timeout or a closed connection; the waiting caller reports a refusal
 * itself (no generic "Command:" line). Register in the same turn as the
 * send: a reply arrives through the worker, a task later at the earliest.
 */
export function awaitReply(reqId: string | null, timeoutMs = 5000): Promise<any | null> {
  if (reqId === null) return Promise.resolve(null);
  return new Promise(resolve => {
    const done = (reply: any) => { clearTimeout(timer); _awaited.delete(reqId); resolve(reply); };
    const timer = setTimeout(() => done(null), timeoutMs);
    _awaited.set(reqId, done);
  });
}

// ---------- A stop whose button answers (central Abort, plan v2 §4) ----------
// The page's view of ONE stop request, from the release that sent it to its
// end: the worker's transport outcome for exactly this `req_id` (sent /
// dropped / send failed), then the gateway's reply. What each proves (Codex
// R505/R506): a reply `ok` the NML write — never standstill; `joined` a
// place in a pending job whose outcome is not reported to this request —
// checked BEFORE the generic `ok: false`; a drop or no worker "not sent";
// a send that failed, or a send without a reply in time, "no reply". Never
// "sent" from the mere post to the worker, never "not sent" from a timeout.
export type StopOutcome =
  | { kind: "ok" }
  | { kind: "not_sent" }
  | { kind: "no_reply" }
  | { kind: "joined"; error: string }
  | { kind: "refused"; error: string };
const STOP_REPLY_MS = 3000;

type Transport = "sent" | "dropped" | "send_failed";
const _transport = new Map<string, (t: Transport) => void>();

// The button OWNS its request's feedback beyond the promise's end (Codex
// R525 MT-I66): a timeout leaves the outcome open, and a late transport word
// or a late refusal is still that press's — never an ordinary unowned error.
// Late, it is a protocol entry (quiet, uncounted); the button already said
// "no reply". Bounded and connection-scoped: an entry ends with the word it
// waits for — a drop or failed send (no reply can follow), the reply — with
// the close of the connection it was SENT on (its reply died there), with
// the worker it was posted to (a replaced worker's words never come), and
// past the bound, the oldest first.
const STOP_OWNED_MAX = 64;
const _stopOwned = new Map<string, { sent: boolean }>();

function ownStop(reqId: string): void {
  _stopOwned.set(reqId, { sent: false });
  while (_stopOwned.size > STOP_OWNED_MAX) _stopOwned.delete(_stopOwned.keys().next().value!);
}

/** The connection closed: what was SENT on it gets no reply any more; what
 *  the worker has not sent yet may still be dropped (its word follows). */
function endStopsSentOn(): void {
  for (const [id, o] of _stopOwned) if (o.sent) _stopOwned.delete(id);
}

/** The worker named a tracked request's transport outcome: true when the
 *  request is one this page's control owns (its word is not a generic one). */
function noteTransport(reqId: unknown, t: Transport): boolean {
  if (typeof reqId !== "string") return false;
  const owned = _stopOwned.get(reqId);
  if (owned !== undefined) {
    if (t === "sent") owned.sent = true;
    else _stopOwned.delete(reqId);   // dropped / failed: no reply can follow
  }
  const f = _transport.get(reqId);
  f?.(t);
  return f !== undefined || owned !== undefined;
}

/** A reply to an owned stop: the ownership ends. True when it was owned. */
function noteStopReply(reqId: unknown): boolean {
  return typeof reqId === "string" && _stopOwned.delete(reqId);
}

/**
 * Send a stop and follow ITS request to its outcome. Resolves exactly once:
 * the reply (joined first, then a refusal, else ok), or the transport's drop
 * ("not sent"), or a failed send / no reply within `timeoutMs` ("no reply").
 * A connection that closes before the reply waits for the worker's word on
 * the send (it may still be "not sent"). Each press is its own request — no
 * press waits for another, none is debounced.
 */
export function sendStop(obj: StopCommand, timeoutMs = STOP_REPLY_MS): Promise<StopOutcome> {
  const reqId = nextReqId();
  return new Promise<StopOutcome>(resolve => {
    let settled = false;
    let transport: Transport | null = null;
    let replyGone = false;
    const finish = (o: StopOutcome) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      _awaited.delete(reqId);
      _transport.delete(reqId);
      resolve(o);
    };
    const timer = setTimeout(() => finish({ kind: "no_reply" }), timeoutMs);
    _awaited.set(reqId, (reply: any) => {
      if (reply === null) {             // the connection closed before a reply
        _awaited.delete(reqId);
        if (transport === null) { replyGone = true; return; }
        finish(transport === "dropped" ? { kind: "not_sent" } : { kind: "no_reply" });
        return;
      }
      if (reply.joined !== undefined && reply.joined !== null) {
        finish({ kind: "joined", error: String(reply.error ?? "") });
      } else if (reply.ok === false) {
        finish({ kind: "refused", error: String(reply.error ?? "") });
      } else {
        finish({ kind: "ok" });
      }
    });
    ownStop(reqId);
    _transport.set(reqId, (t: Transport) => {
      transport = t;
      if (t === "dropped") finish({ kind: "not_sent" });
      else if (t === "send_failed") finish({ kind: "no_reply" });
      else if (replyGone) finish({ kind: "no_reply" });
    });
    const posted = sendCommand(JSON.stringify({ ...obj, req_id: reqId }), obj.cmd, !isQueueSafe(obj.cmd), reqId, true);
    noteActionFire(obj.cmd, posted ? reqId : null);   // passive, after the hand-over
    if (!posted) finish({ kind: "not_sent" });   // no worker: nothing can come back (R506)
  });
}

export function saveSettings(section: string, data: any, baseRev: number): string | null {
  return send({ cmd: "save_settings", section, data, base_rev: baseRev });
}
// Let defaults.ts flush settings through us without importing this module (P6).
registerSettingsSaver(saveSettings, () => { send({ cmd: "get_settings" }); });

export function acknowledgeSafetyTrip() {
  // No optimistic clear (Codex R321–R322, F-TRIP.S1b): the trip stays on the
  // page until the gateway's next status frame comes without it — a send that
  // never arrives must not hide a trip the gateway still holds.
  //
  // The acknowledgement names the trip the banner shows (package 3a, Codex
  // R363 Q363-2): a late click on an older banner can never clear a newer
  // trip — the gateway refuses an id that is not its current trip's.
  const id = safetyTrip.value?.id;
  if (id === undefined) {
    pushMessage(OPERATOR_ERROR, "Safety trip has no id — reload the page to acknowledge it");
    return;
  }
  send({ cmd: "safety_trip_ack", id });
}

// Note: becoming-visible fires an immediate heartbeat via the worker — the
// `fireHeartbeat` flag in the visibilitychange handler above (updateConfig) —
// so last_hb is fresh right away without waiting up to 1 s for the timer.

// Clean up the WS worker on Vite HMR to prevent ghost clients.
if (import.meta.hot) {
  import.meta.hot.dispose(() => {
    terminateTransport();
    // Remove module-level listeners so a hot reload doesn't stack them (#32).
    // ws/telemetry.ts disposes its own four lifecycle/error listeners.
    if (typeof window !== "undefined") {
      document.removeEventListener("visibilitychange", _onVisibility);
    }
  });
}
