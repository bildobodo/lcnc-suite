// WS worker transport (frontend split, A1.4 — extracted from lcncWs.ts).
//
// The WebSocket lives inside a dedicated Worker (wsWorker.ts) so the 1 Hz
// heartbeat is generated AND sent off the main thread — immune to main-thread
// jank (fast editor typing, heavy 30 Hz reactive updates) that previously
// starved the send and caused spurious disarms. The worker is a transparent
// transport proxy; all message interpretation + reactive state stay in lcncWs
// (the orchestrator), which receives every worker event via the onEvent
// callback handed to connectTransport.
//
// Leaf module: imports ../auth and ../deviceToken only; never imports lcncWs
// or its peers. No telemetry from here — the orchestrator emits around the
// calls. Reassigned scalars (worker handle, resume flag) are private by
// design (A1 rule).
import { withToken } from "../auth";
import { deviceStorage, deviceToken } from "../deviceToken";

// ---- Session id (per-tab, for armed-resume across brief reconnects) ----
// Persisted in sessionStorage so Ctrl-R keeps the same id; tab close clears
// it (intentional: a new tab means a fresh arming session). The gateway
// matches this id against an armed-resume hold registered on disconnect;
// if it matches within ~10 s, the new connection silently inherits
// armed=true. See gateway.py _armed_resume_holds.
const SESSION_STORAGE_KEY = "lcnc-session-id";
function _initSessionId(): string {
  try {
    const existing = sessionStorage.getItem(SESSION_STORAGE_KEY);
    if (existing) return existing;
    const fresh = (typeof crypto !== "undefined" && "randomUUID" in crypto)
      ? crypto.randomUUID()
      : `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    sessionStorage.setItem(SESSION_STORAGE_KEY, fresh);
    return fresh;
  } catch {
    // sessionStorage unavailable (Safari private mode etc.) — generate a
    // per-page-load id; resume won't survive a reconnect but everything
    // else still works.
    return `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  }
}
const _sessionId = _initSessionId();

// Tracks whether this tab was armed at the time its WS last closed. On the
// next WS open, the worker sends {resume_armed: _prevArmed} so the gateway
// can decide whether to inherit armed state from the prior connection.
// Reset after use.
//
// Boot value comes from sessionStorage: a page RELOAD destroys this module's
// state, so without persistence a reloaded tab could never REQUEST resume —
// the gateway only checks its hold when hello carries resume_armed=true
// (holds were registered, requests never sent; found in A1 smoke). The
// gateway stays fully authoritative: a stale "1" just asks, and the hold
// grace window + unacked-trip gate decide. Tab close clears sessionStorage
// (intentional: a new tab is a fresh arming session).
const ARMED_STORAGE_KEY = "lcnc-armed";
function _initPrevArmed(): boolean {
  try { return sessionStorage.getItem(ARMED_STORAGE_KEY) === "1"; } catch { return false; }
}
let _prevArmed = _initPrevArmed();

// Mirror of the last value written, so the 5–30 Hz status path only touches
// sessionStorage on an actual armed-state CHANGE (sync storage writes are
// not free on the hot path).
let _lastPersistedArmed: boolean | null = null;

/**
 * Mirror the server-confirmed armed state for reload-resume. Called by the
 * orchestrator on every armed-bearing frame; writes only on change.
 */
export function persistArmedForReload(armedNow: boolean): void {
  if (armedNow === _lastPersistedArmed) return;
  _lastPersistedArmed = armedNow;
  try {
    sessionStorage.setItem(ARMED_STORAGE_KEY, armedNow ? "1" : "0");
  } catch { /* private mode — resume degrades to same-page reconnects only */ }
}

let wsWorker: Worker | null = null;

// Worker supervision (2026-09-23). A page once emitted ws.client_env and then
// made no connection attempt for four minutes — the worker never started and
// nothing said so (Worker had no error handler). A worker that fails to load,
// or has not spoken within WORKER_START_TIMEOUT_MS, is reported and respawned
// with a doubling delay. An error AFTER the worker has spoken is reported only:
// it is alive and its socket owns its own reconnect.
const WORKER_START_TIMEOUT_MS = 8000;
const WORKER_RESPAWN_MIN_MS = 2000;
const WORKER_RESPAWN_MAX_MS = 10_000;
let _url = "";
let _onEvent: ((m: any) => void) | null = null;
let _startTimer: ReturnType<typeof setTimeout> | null = null;
let _respawnTimer: ReturnType<typeof setTimeout> | null = null;
let _respawnDelay = WORKER_RESPAWN_MIN_MS;

/**
 * Compute the WS endpoint URL. In dev the page is served by Vite (:5173), and
 * a proxied /ws would relay the client heartbeat through the single-threaded
 * node dev server. That proxy hop caused false disarms: a page-reload
 * transform storm delayed relayed WS frames > 3 s while browser AND gateway
 * were demonstrably healthy (worker hb_slip=0, no buffer pressure, no gateway
 * HB-WAKE — the frames sat in node). The deadman heartbeat must not ride a
 * dev-only proxy: connect the WS straight to the gateway. The gateway's dev
 * origin rule explicitly admits :5173 origins for this. Production builds
 * (import.meta.env.DEV=false) keep location.host — there the gateway serves
 * the page itself and there is no proxy.
 *
 * The token rides in the URL so the worker replays it for free on every
 * reconnect (browsers can't set WS headers). Empty token ⇒ unchanged URL.
 */
export function buildWsUrl(): string {
  const wsProto = location.protocol === "https:" ? "wss:" : "ws:";
  const wsHost = import.meta.env.DEV
    ? `${location.hostname}:${import.meta.env.VITE_GATEWAY_PORT ?? 8000}`
    : location.host;
  return withToken(`${wsProto}//${wsHost}/ws`);
}

/**
 * Spawn the WS worker and connect. The worker owns reconnect; this is only
 * called for the initial connection and on HMR (any prior worker is torn
 * down first — HMR safety). Every worker event is relayed to onEvent.
 */
export function connectTransport(url: string, onEvent: (m: any) => void): void {
  terminateTransport();
  _url = url;
  _onEvent = onEvent;
  _respawnDelay = WORKER_RESPAWN_MIN_MS;
  spawnWorker();
}

function clearStartTimer(): void {
  if (_startTimer !== null) { clearTimeout(_startTimer); _startTimer = null; }
}

function spawnWorker(): void {
  const w = new Worker(new URL("../wsWorker.ts", import.meta.url), { type: "module" });
  wsWorker = w;
  // a new context: its clock relation to the page is a new one (Codex R186)
  _onEvent?.({ type: "spawned" });
  let heard = false;
  w.onmessage = (ev: MessageEvent) => {
    // a replaced worker's word already on its way (a rebind, a respawn) is
    // no one's: the page belongs to the current connection (Codex R338 SS-I02)
    if (w !== wsWorker) return;
    if (!heard) {
      heard = true;
      clearStartTimer();
      _respawnDelay = WORKER_RESPAWN_MIN_MS;
    }
    _onEvent?.(ev.data);
  };
  w.onerror = (ev: ErrorEvent) => {
    const msg = String(ev?.message || "worker failed to load");
    if (heard) {
      _onEvent?.({ type: "error", kind: "worker_uncaught", msg });
    } else {
      ev?.preventDefault?.();
      failWorker(w, "worker_load_failed", msg);
    }
  };
  w.onmessageerror = () => {
    _onEvent?.({ type: "error", kind: "worker_messageerror", msg: "undeserializable message from worker" });
  };
  _startTimer = setTimeout(() => {
    _startTimer = null;
    if (!heard) failWorker(w, "worker_start_timeout", `no message within ${WORKER_START_TIMEOUT_MS} ms`);
  }, WORKER_START_TIMEOUT_MS);
  w.postMessage({
    type: "connect",
    url: _url,
    session: _sessionId,
    resumeArmed: _prevArmed,
    hidden: typeof document !== "undefined" ? document.hidden : false,
    epoch: _visEpoch,
    // The device profile the connection binds to with its hello (settings
    // split): the token, or why there is none.
    deviceToken: deviceToken(),
    deviceStorage: deviceStorage(),
  });
  _prevArmed = false; // handed to the worker; reset for the next close→open
}

function failWorker(w: Worker, kind: string, msg: string): void {
  if (w !== wsWorker) return;   // superseded by a newer spawn or a teardown
  clearStartTimer();
  _onEvent?.({ type: "error", kind, msg: `${msg}; respawn in ${_respawnDelay} ms` });
  try { w.terminate(); } catch { /* safe-silent: it is being replaced either way */ }
  wsWorker = null;
  _respawnTimer = setTimeout(() => {
    _respawnTimer = null;
    if (_onEvent) spawnWorker();
  }, _respawnDelay);
  _respawnDelay = Math.min(_respawnDelay * 2, WORKER_RESPAWN_MAX_MS);
}

/**
 * Post a structured command for the socket. Mutating/motion commands must not
 * be queued+replayed across a reconnect (issue #18); the caller classifies
 * (it sees the structured command) and the worker drops dropIfClosed sends
 * when the socket is closed. No-op when no worker exists. `reqId` names the
 * request in the worker's drop / failure; `track` also asks for its `sent`
 * (central Abort: the transport outcome per request). False: nothing was
 * handed to a worker.
 */
export function sendCommand(payload: string, cmd: string, dropIfClosed: boolean,
                            reqId?: string, track = false): boolean {
  if (wsWorker) {
    try {
      wsWorker.postMessage({ type: "send", payload, cmd, dropIfClosed, req_id: reqId, track });
    } catch {
      // a worker mid-teardown takes nothing: nothing was handed over (a
      // tracked stop answers "Not sent" at once — Codex R506)
      return false;
    }
    return true;
  }
  return false;
}

/** Hand the worker a message of the browser-PC instruments: a witness word
 *  (`{type: "witness", tick, n}`) or one half of the clock exchange
 *  (`{type: "clock", p0}`). No-op when no worker exists. */
export function postWorkerProbe(m: { type: "witness"; tick: number; n: number } | { type: "clock"; p0: number }): void {
  if (wsWorker) {
    try { wsWorker.postMessage(m); } catch { /* safe-silent: worker mid-teardown — a lost probe is a missing proof, never a false one */ }
  }
}

/** The page's visibility epoch (statusStore.noteVisibility): a new
 *  connection's `tab_visibility` names it (plan checks v3 §2.1). */
let _visEpoch = 0;
export function setTransportVisEpoch(epoch: number): void {
  _visEpoch = epoch;
}

/** Relay config to the worker (hidden state, immediate heartbeat, resume). */
export function postWorkerConfig(cfg: Record<string, unknown>): void {
  if (wsWorker) {
    try { wsWorker.postMessage({ type: "updateConfig", ...cfg }); } catch { /* safe-silent: worker mid-teardown; next connect re-sends full config */ }
  }
}

/**
 * WS close: capture whether the tab was armed so the worker's NEXT reconnect
 * hello can ask the gateway to restore armed=true via a still-valid
 * armed-resume hold.
 */
export function captureArmedForResume(armedNow: boolean): void {
  _prevArmed = armedNow;
  postWorkerConfig({ resumeArmed: _prevArmed });
  _prevArmed = false;
}

/** A NEW connection for another device profile (settings split, R336): the
 *  stored token changed, so this tab binds anew — never a profile swap inside
 *  the old connection. It starts DISARMED (no resume: the arm session does
 *  not move to another device). */
export function rebindTransport(): void {
  const onEvent = _onEvent;
  if (!onEvent) return;
  _prevArmed = false;
  persistArmedForReload(false);
  connectTransport(_url, onEvent);
}

/** Tear down the worker (HMR dispose, reconnect-from-scratch). */
export function terminateTransport(): void {
  clearStartTimer();
  if (_respawnTimer !== null) { clearTimeout(_respawnTimer); _respawnTimer = null; }
  _onEvent = null;
  if (wsWorker) {
    try { wsWorker.postMessage({ type: "close" }); } catch { /* ignore */ }
    wsWorker.terminate();
    wsWorker = null;
  }
}
