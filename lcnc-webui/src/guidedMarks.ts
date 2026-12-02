// The page's own phase marks (plan guided v2 §1, v3 §2, v4 §3; Codex
// R562–R565) — passive product telemetry, always on, the same in a baseline
// and a check: `browser.mark` rows stamped on the clock of the `viewer.perf`
// rows (performance.timeOrigin + performance.now(), never Date.now), so an
// evaluator reads a phase's window from the page that was measured, with no
// conversion.
//
//   camera  — one row per HELD gesture (OrbitControls start … end), built
//             from the camera's real `change` events INSIDE the gesture,
//             coalesced per animation frame (the viewer's RAF tick calls
//             `noteCameraFrame`): its start / end, the number of changes,
//             the first and last change, the largest gap and every gap over
//             BREAK_MS ([before, after]) — the activity intervals are the
//             evaluator's. A press without a change is a gesture with no
//             change; disjoint gestures are never one row. A long gesture's
//             gaps go out in parts (`part`, `final`). A wheel's start and end
//             come in ONE task: consecutive wheel events closer than
//             WHEEL_SERIES_MS are one `wheel` series (its gaps never exceed
//             that bound, so no activity is made of a pause). A change
//             outside a gesture (a programmatic view) is not camera activity.
//             `camera_start` says a gesture is held (the idle reference needs
//             to know none is open at its entry).
//   dialog  — a dialog opened / closed (the modal registry's stack): its id,
//             kind and title, and how many are open after it.
//   sim     — this device's simulation switch as ADOPTED (the `simulationOn`
//             edge — not the click).
//
// Every mark and every `browser.action` row carries the page's ONE sequence
// number (`seq`); the perf row carries the latest (`marks.seq`) with the
// state the marks imply (dialogs open, a gesture held, the simulation) — so
// absence is proven by an unchanged counter, not by missing rows.
import type { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { emitTelemetry } from "./ws/telemetry";

/** The perf rows' clock (HR-Time: the page's timeOrigin + now). */
export function pageClock(now: number = performance.now()): number {
  return performance.timeOrigin + now;
}
const r1 = (x: number) => Math.round(x * 10) / 10;

let _seq = 0;
/** The next number of the page's mark/action sequence. */
export function nextMarkSeq(): number { return ++_seq; }

function mark(kind: string, fields: Record<string, unknown>, t: number = pageClock()): void {
  // never a throw into the camera, a dialog or the settings (telemetry only)
  // the mark's own keys win over a field of the same name (as the envelope's do)
  try { emitTelemetry("mark", { ...fields, mark: kind, seq: nextMarkSeq(), t: r1(t) }); } catch { /* telemetry only */ }
}

// ── camera gestures ──
export const BREAK_MS = 100;          // a gap between two changes past this is listed
export const BREAKS_PER_PART = 40;    // a part's gaps (a row stays far below the trace's line cap)
export const WHEEL_SERIES_MS = 250;   // wheel events closer than this are one series

interface Gesture {
  id: number; kind: "pointer" | "wheel"; start: number; end: number | null; starts: number;
  changes: number; first: number | null; last: number | null; maxGap: number;
  breaks: Array<[number, number]>; part: number;
  /** A change seen since the last frame (its time), recorded at the frame. */
  pending: number | null;
}
let _gid = 0;
let _g: Gesture | null = null;             // the held pointer gesture
let _wheel: Gesture | null = null;         // the open wheel series
let _wheelTimer: ReturnType<typeof setTimeout> | null = null;
let _sync = false;                         // a start whose end has not left its task yet
let _stray = 0;                            // changes outside any gesture (programmatic)

function newGesture(kind: "pointer" | "wheel", t: number): Gesture {
  return { id: ++_gid, kind, start: t, end: null, starts: 1, changes: 0, first: null, last: null, maxGap: 0,
           breaks: [], part: 0, pending: null };
}

function recordChange(g: Gesture, t: number): void {
  if (g.last !== null) {
    const gap = t - g.last;
    if (gap > g.maxGap) g.maxGap = gap;
    if (gap > BREAK_MS) {
      g.breaks.push([r1(g.last), r1(t)]);
      if (g.breaks.length >= BREAKS_PER_PART) emitGesture(g, false);
    }
  } else g.first = t;
  g.last = t;
  g.changes++;
}

function emitGesture(g: Gesture, final: boolean): void {
  g.part++;
  mark("camera", {
    gesture: g.id, input: g.kind, part: g.part, final, start: r1(g.start), end: g.end === null ? null : r1(g.end),
    starts: g.starts, changes: g.changes, first_change: g.first === null ? null : r1(g.first),
    last_change: g.last === null ? null : r1(g.last), max_change_gap_ms: r1(g.maxGap), breaks: g.breaks,
  });
  g.breaks = [];
}

function closeWheel(): void {
  if (_wheelTimer !== null) { clearTimeout(_wheelTimer); _wheelTimer = null; }
  if (_wheel) { const w = _wheel; _wheel = null; emitGesture(w, true); }
}

/** OrbitControls `start` (a pointer down, a wheel's start). */
export function noteCameraStart(t: number = pageClock()): void {
  if (_g) { _g.starts++; return; }          // a second finger: the same gesture
  _g = newGesture("pointer", t);
  _sync = true;
  queueMicrotask(() => {
    _sync = false;
    // still held after its task: a pointer gesture — say it is open
    if (_g && _g.end === null && _g.kind === "pointer") mark("camera_start", { gesture: _g.id }, _g.start);
  });
}

/** OrbitControls `change`: counted only inside a gesture, once per frame. */
export function noteCameraChange(t: number = pageClock()): void {
  const g = _g;
  if (!g) { _stray++; return; }
  if (g.pending === null) g.pending = t;
}

/** The viewer's RAF tick: a change of this frame is recorded once. */
export function noteCameraFrame(): void {
  const g = _g;
  if (g && g.pending !== null) { recordChange(g, g.pending); g.pending = null; }
}

/** OrbitControls `end`. */
export function noteCameraEnd(t: number = pageClock()): void {
  const g = _g;
  if (!g) return;
  _g = null;
  if (g.pending !== null) { recordChange(g, g.pending); g.pending = null; }
  g.end = t;
  if (_sync) {
    // start and end in ONE task: a wheel event — into the open series when
    // it follows closely, else a new series
    _sync = false;
    if (_wheel && _wheel.end !== null && g.start - _wheel.end <= WHEEL_SERIES_MS) {
      _wheel.starts++;
      if (g.first !== null) recordChange(_wheel, g.first);
      _wheel.end = t;
    } else {
      closeWheel();
      g.kind = "wheel";
      _wheel = g;
    }
    if (_wheelTimer !== null) clearTimeout(_wheelTimer);
    _wheelTimer = setTimeout(closeWheel, WHEEL_SERIES_MS + 1);
    return;
  }
  closeWheel();
  emitGesture(g, true);
}

/** The controls go away (unmount): an open gesture is said as unended. */
export function detachCamera(): void {
  closeWheel();
  if (_g) { const g = _g; _g = null; emitGesture(g, true); }
}

/** Listen to the viewer's OrbitControls; returns the detach. */
export function attachCameraMarks(controls: Pick<OrbitControls, "addEventListener" | "removeEventListener">): () => void {
  const s = () => noteCameraStart(), c = () => noteCameraChange(), e = () => noteCameraEnd();
  controls.addEventListener("start", s);
  controls.addEventListener("change", c);
  controls.addEventListener("end", e);
  return () => {
    controls.removeEventListener("start", s);
    controls.removeEventListener("change", c);
    controls.removeEventListener("end", e);
    detachCamera();
  };
}

// ── dialogs ──
let _dialogs = 0;
/** A dialog joined (open) or left (closed) the modal registry's stack. */
export function noteDialog(state: "open" | "closed", d: { id: string; kind: string; title?: string | null }, openNow: number): void {
  _dialogs = openNow;
  mark("dialog", { state, id: d.id, dialog_kind: d.kind, title: d.title ?? null, open: openNow });
}

// ── the simulation switch ──
let _sim: boolean | null = null;
/** This device's simulation as adopted (the computed's edge; `initial` for
 *  the first value the page holds). */
export function noteSimulationAdopted(on: boolean, initial = false): void {
  if (_sim === on) return;
  _sim = on;
  mark("sim", { on, ...(initial ? { initial: true } : {}) });
}

// ── the measured browser (plan guided v2 §3: the browser, its renderer,
// the viewport and the machine recorded) ──
/** Once, when the viewer's WebGL context exists: the user agent, the cores,
 *  the renderer as the browser names it (a sanitized string where it hides
 *  the GPU), the viewport and the device pixel ratio. */
export function noteEnvironment(gl: WebGLRenderingContext | WebGL2RenderingContext | null): void {
  try {
    let renderer: string | null = null;
    if (gl) {
      const ext = gl.getExtension("WEBGL_debug_renderer_info");
      renderer = String(ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER));
    }
    mark("env", { ua: typeof navigator !== "undefined" ? navigator.userAgent : null,
                  cores: typeof navigator !== "undefined" ? navigator.hardwareConcurrency ?? null : null,
                  renderer, viewport: typeof window !== "undefined" ? [window.innerWidth, window.innerHeight] : null,
                  dpr: typeof window !== "undefined" ? window.devicePixelRatio : null, build: buildId() });
  } catch { /* telemetry only */ }
}

// ── the page's state for the perf row ──
/** The served build: the entry module's file name (the content hash of a
 *  production build — `index-<hash>.js`, checkable against the tree's
 *  dist/index.html), `dev:<path>` under the dev server. */
export function buildId(doc: Document | undefined = typeof document !== "undefined" ? document : undefined): string | null {
  try {
    if (!doc || typeof doc.querySelectorAll !== "function") return null;
    const path = (s: HTMLScriptElement) => new URL(s.src, "http://x/").pathname;
    const scripts = [...doc.querySelectorAll<HTMLScriptElement>('script[type="module"][src]')];
    const entry = scripts.find(s => /\/index-[^/]+\.js$/.test(path(s)));
    if (entry) return path(entry).split("/").pop() ?? null;
    const dev = scripts.find(s => !s.src.includes("/@vite/"));
    return dev ? `dev:${path(dev)}` : null;
  } catch {
    return null;   // a row never fails on its build field
  }
}

/** What the marks say now — rides every perf row. */
export function markState(): { seq: number; dialogs: number; gesture: boolean; sim: boolean | null; stray_changes: number } {
  return { seq: _seq, dialogs: _dialogs, gesture: _g !== null, sim: _sim, stray_changes: _stray };
}

/** Test helper: forget everything. */
export function resetGuidedMarks(): void {
  if (_wheelTimer !== null) clearTimeout(_wheelTimer);
  _wheelTimer = null;
  _g = null; _wheel = null; _sync = false; _stray = 0; _gid = 0; _seq = 0; _dialogs = 0; _sim = null;
}
