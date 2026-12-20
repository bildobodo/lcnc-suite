// What the program's track shows that is NOT the simulation (settings split
// package 2, operator 2026-11-07, plan Codex R335 SS334-04): the live run on
// the program's track — the code panel's line (runLineState / subExecState),
// the run check's hint (runPlayhead), the cum the timeline's playhead follows
// (runCum) — and the code panel's tool-change and soft-limit marks (toolMarks
// / limitMarks). They used to be made inside ScrubBar.vue; a device whose
// simulation is off has no timeline and still sees its run and its marks.
// ThreeViewer runs both, once.
import { computed, onScopeDispose, onUnmounted, ref, shallowRef, watch } from "vue";
import { status, viewerGcode, viewerInit, gcodeContent, emitTelemetry, runBasis } from "../lcncWs";
import { connectionEpoch } from "../ws/statusStore";
import { INTERP_IDLE, TASK_MODE_AUTO } from "../lcnc";
import { simMode } from "../simMode";
import { lineRange } from "./lineIndex";
import { machineFromJoints, displayLineForPoint, atTrackEnd, lineSpanCum, programEndLine } from "./scrubTrack";
import { createRunWatcher, RUN_ESCAPE_D2 } from "./runWatcher";
import { runPlayhead } from "./runPlayhead";
import { runLineState, subExecState } from "../trackHighlight";
import { specFromWire } from "./kins";
import { epochTermsFor, type WcsTableRow } from "./wcsEpochs";
import { EVENT_NONE } from "./eventIndex";
import { limitPlaces } from "./limitPlaces";
import { limitMarks, NO_LIMIT_MARKS, type LimitMarks } from "../limitMarks";
import { toolMarks, NO_TOOL_MARKS, type ToolMarks } from "../toolMarks";
import { toolChangeLinesFromText } from "./toolChangeScan";
import type { ScrubTrack } from "../ws/bulkData";
import type { WcsTerms } from "./partFrame";

/** The offsets a track's program coordinates are converted with. `tool`: the
 *  fallback for segments before the program's first G43/M6 row
 *  (jointsForSample / the entry inverse resolve each segment's own offset
 *  from the track's tloEvents through it) — the payload's TOOL BASIS
 *  (VP-I20: previewWorker normalised those points to it), else, for a
 *  payload without a known start, the LIVE applied offset. For the
 *  program→joints direction only: the run playhead inverts LIVE joints and
 *  takes `liveWcsOf`. */
export function wcsOf(d: Record<string, any>) {
  return {
    g5x: d.g5x_offset ?? [], g92: d.g92_offset ?? [],
    rotationDeg: d.rotation_xy ?? 0, tool: viewerGcode.value?.toolBasis ?? d.tool_offset ?? [],
  };
}

/** The offsets the RUN playhead inverts the live joints with: as `wcsOf`, but
 *  `tool` is the LIVE applied offset, never the payload's tool basis. The
 *  joints are the machine's physical pose under its ACTUAL G43 state —
 *  machineFromJoints and projectOntoTrack strip exactly that; the basis is
 *  the PARSE's state (a program parsed under G49, after every LinuxCNC start
 *  and every startup-code G49, whose own G43 then applies the tool length).
 *  With the basis the pose sat a tool length off in Z and the playhead
 *  attached to any vertical move at the same XY (the operator's jumping
 *  progress bar, 2026-12-19, plan run-playhead v2). */
export function liveWcsOf(d: Record<string, any>) {
  const to = d.tool_offset;
  // A missing or partial live offset is UNKNOWN, never a zero (Codex R721
  // MT721-02): the gateway can publish joints with `tool_offset` null, and
  // `?? []` stripped nothing — the basis-50 pose landed on a vertical move
  // again. An explicit [0, 0, 0] is valid.
  if (!Array.isArray(to) || to.length < 3 || !to.slice(0, 3).every(v => typeof v === "number" && Number.isFinite(v))) {
    return null;
  }
  return { ...wcsOf(d), tool: to as number[] };
}

/** Standstill after an observed run start (plan run-playhead v3 B): every
 *  joint within this of its value at the edge — the machine has not begun. */
export const START_STILL = 0.01;
/** A time track's cum is the preview's time without acceleration: the
 *  machine gets at most this many times as far per wall-clock second (×4
 *  covers a 200 % feed override twice). */
export const START_REACH_RATE = 4;
/** …plus this many seconds of slack for a time track. */
export const START_REACH_SLACK_S = 1;
/** How long an UNARMED start guard waits for its run record while the
 *  machine stands: the gateway takes the record before it writes the start,
 *  so it rides the first running frame or the next. Past this (a start this
 *  suite did not make, a gateway without the record) the guard ends and the
 *  projection runs as before the guard. */
export const START_RECORD_WAIT_MS = 1000;

/** The TWP plane frame the MACHINE is actually holding, from the kins pins
 *  (sampled only on xyzacb-trsrn configs); null when not sampled. The RUN
 *  playhead's forward kins take it — the machine's ACTUAL switchkins state
 *  is the authority for the joints being projected. Units are the pins' own
 *  (pre-rot radians, the two angles degrees), the parse markers'
 *  convention, so both feed kinsForSegment unconverted. */
export function liveKinsFrameOf(d: Record<string, any>): [number, number, number] | null {
  const p = d.kins_pre_rot, t1 = d.kins_primary_angle, t2 = d.kins_secondary_angle;
  if (typeof p !== "number" || typeof t1 !== "number" || typeof t2 !== "number") return null;
  return [p, t1, t2];
}

/** W5: marked-span execution state for GcodePanel's inline indent view —
 *  published from both the sim scrub and the run playhead; only spans with
 *  an attributed call line anchor an expansion. */
export function publishSubExec(t: ScrubTrack, i: number, subName: string | null): void {
  const cl = t.cline?.[i] ?? 0;
  const raw = t.lines[i] ?? 0;
  subExecState.value = (subName && cl > 0 && raw > 0)
    ? { name: subName, subLine: raw, callLine: cl } : null;
}

/** Where the next line that has a move STARTS moving (lineSpanCum — its first
 *  move), from `line` on: a tool change's place on the track. */
export function spanAtOrAfterLine(t: ScrubTrack, line: number): [number, number] | undefined {
  for (let l = line; l <= t.lineIndex.maxLine; l++) {
    const span = lineSpanCum(t, l);
    if (span) return span;
  }
  return undefined;
}

/** The program's tool changes, line → tool: the parse's, completed by the
 *  text's (a line the parse names wins). */
export function toolChangeLines(textLines: Iterable<readonly [number, number]>): Map<number, number> {
  const byLine = new Map<number, number>();
  for (const [line, tool] of viewerGcode.value?.tool_change_lines ?? []) byLine.set(line, tool);
  for (const [line, tool] of textLines) if (!byLine.has(line)) byLine.set(line, tool);
  return byLine;
}

/** The cum on the program's track the live run stands at (attached), for the
 *  timeline's playhead; null outside a run. */
export const runCum = ref<number | null>(null);
/** The machine is somewhere the program never goes (toolchange park): the
 *  playhead frozen, the line suppressed. */
export const runOffPath = ref(false);

// ui.playhead_slow telemetry: the watcher self-times; anything past the
// budget is worth a trace row, rate-limited so a bad state can't flood.
const PLAYHEAD_SLOW_MS = 30;

/** The run-time display (unified timeline phase 2 + review P3). During a
 *  real run the playhead follows the LIVE POSITION: the machine pose is
 *  projected onto the program's track POSITIONALLY (projectOntoTrack — a
 *  cum-monotonic forward-biased window around the previous playhead, with a
 *  full-track rescue). motion_line is a HINT only, and only while the
 *  payload's line attribution is trusted — sub/remap-relative numbers
 *  collide with the main file's, which is what parked the old highlight on
 *  wrong lines. Display only: the machine drives the playhead, never the
 *  reverse. The watcher itself is a pure state machine
 *  (viewer/runWatcher.ts): ATTACHED = windowed projection per frame (+
 *  trusted-line hint competing on residual); a miss pays exactly ONE
 *  full-track scan (the attach / run-from-line path) and then latches
 *  OFF-PATH — playhead frozen, highlight cleared, chip shown, ≤1 Hz strided
 *  re-probe, ZERO per-frame work. A run starts with the timeline's entry
 *  track dropped: the run is on the program's own track. */
export function useRunDisplay(): void {
  const st = computed<Record<string, any>>(() => status.value?.data ?? {});
  const track = computed(() => viewerGcode.value?.scrubTrack ?? null);
  const running = computed(() => (st.value.interp_state ?? INTERP_IDLE) !== INTERP_IDLE);
  // Wire kins declaration → spec, cached: specFromWire allocates.
  const kinsSpec = computed(() => specFromWire(viewerInit.value?.kins));
  /** Per-epoch WCS re-add terms (review P2): the run playhead converts
   *  program coords through the segment's OWN epoch basis. undefined =
   *  legacy single-basis track. */
  const epochTerms = computed<WcsTerms[] | undefined>(() => {
    const evs = track.value?.wcsEvents;
    if (!evs?.length) return undefined;
    return epochTermsFor(evs, wcsOf(st.value), st.value.wcs_table as WcsTableRow[] | undefined);
  });
  // W5: the unique program-end line (M2/M30 text scan) — what the playhead
  // displays when pinned at the track's terminal vertex.
  const endLine = computed(() => programEndLine(gcodeContent.value));
  const watcher = createRunWatcher();
  let lastSlowEmit = 0;
  let wasRunning = false;
  /** The connection epoch of the newest EXPLICIT idle status (interp_state
   *  === INTERP_IDLE); null: none on any connection yet. */
  let idleConn: number | null = null;
  /** The run record a FINISHED run left (its runId), taken ONCE per idle
   *  stretch: at the run's end edge, or at the first idle status of a
   *  connection — never on a later idle frame, which may already carry the
   *  NEXT run's record (`sent` while the interpreter still reads idle). */
  let staleRunId: number | null = null;
  /** The start guard (plan run-playhead v3 B, Codex R721 MT721-01): set on an
   *  AUTO run start THIS connection saw (an explicit idle status on this
   *  connection first). Standing at the idle status's pose and not armed:
   *  nothing projected, the line suppressed — for at most
   *  START_RECORD_WAIT_MS. ARMED — the shown program's own NEW run record
   *  with a known start line, taken on any standing frame (the record can
   *  come a frame late, `sending` or after the last run's) — it seeds the
   *  watcher and caps every projection at seed + reach, standing or moving
   *  (standing opens no reach). Ended by the first attached output, a
   *  movement before it was armed, the wait, or a new track. */
  let guard: {
    jp0: number[]; armed: boolean; seedCum: number; timeBased: boolean;
    /** distance tracks: the machine path since the edge */
    travelled: number;
    /** time tracks: the wall time spent MOVING since the edge (standing —
     *  a dialog, M0, a dwell — opens nothing) */
    movingS: number;
    lastM: readonly number[] | null; lastT: number;
    /** when the guard began (the unarmed wait) */
    t0: number;
  } | null = null;
  /** The joints of the newest idle status: where the machine stood before
   *  the start — the pose a standing start is measured against (the first
   *  running frame carries the same pose; a status that starts elsewhere has
   *  moved). */
  let idleJoints: number[] | null = null;

  /** Arm the start guard from the shown program's own new run record:
   *  seeded at the BEGINNING of the start line's first attributable move (its
   *  first point already carries the move's end). false: not (yet) armable. */
  function armGuard(t: ScrubTrack): boolean {
    const rb = runBasis.value, g = viewerGcode.value;
    if (!guard || !rb || (rb.state !== "sending" && rb.state !== "sent")) return false;
    if (rb.runId === staleRunId || rb.programId == null || rb.programId !== (g?.programId ?? null)) return false;
    if (rb.startLine == null) return false;
    const seedCum = rb.startLine === 0 ? t.cum[0] ?? 0 : spanAtOrAfterLine(t, rb.startLine)?.[0];
    if (seedCum == null) return false;
    watcher.seed(t, seedCum);
    guard.armed = true;
    guard.seedCum = seedCum;
    guard.timeBased = t.timeBased;
    return true;
  }

  /** The unarmed guard's wait ends on its own: the status may stay quiet
   *  (one frame, then nothing), and the end of the wait is no frame. */
  let waitTimer: ReturnType<typeof setTimeout> | null = null;
  onScopeDispose(() => { if (waitTimer) clearTimeout(waitTimer); });
  const onStatus = (d: Record<string, any>) => {
    // A run's start and end reset the display FIRST, in this frame — a
    // separate watch on `running` ran after this one and wiped the first
    // frame's projection (an off-path start read "···" until the next frame).
    const r = running.value;
    const sawIdle = idleConn != null && idleConn === connectionEpoch();
    const ended = !r && wasRunning;
    if (r !== wasRunning) {
      wasRunning = r;
      watcher.reset();
      guard = null;
      runPlayhead.value = null;
      runOffPath.value = false;
      runCum.value = null;
      if (!r) runLineState.value = null;
      if (!r && !simMode.value) subExecState.value = null;
      // an AUTO start THIS connection saw: the guard, armed once its record
      // is there (MDI, a macro, a page joining mid-run, a reconnect: none)
      if (r && sawIdle && d.task_mode === TASK_MODE_AUTO && idleJoints) {
        const now = performance.now();
        const g = guard = { jp0: idleJoints, armed: false, seedCum: 0, timeBased: false,
                            travelled: 0, movingS: 0, lastM: null, lastT: now, t0: now };
        if (waitTimer) clearTimeout(waitTimer);
        waitTimer = setTimeout(() => {
          waitTimer = null;
          if (guard === g && !g.armed) onStatus(st.value);   // the newest status, judged again
        }, START_RECORD_WAIT_MS + 1);
      }
    }
    if (d.interp_state === INTERP_IDLE) {
      if (ended || !sawIdle) {
        const rb = runBasis.value;
        staleRunId = rb && rb.state !== "sending" ? rb.runId : null;
      }
      idleConn = connectionEpoch();
      idleJoints = Array.isArray(d.joint_pos) ? [...d.joint_pos] : null;
    }
    if (!r || simMode.value) return;
    const t = track.value;
    const jp = d.joint_pos;
    if (!t || !Array.isArray(jp)) return;
    if (guard && !guard.armed) {
      const standing = guard.jp0.length === jp.length
        && jp.every((v: number, k: number) => Math.abs(v - guard!.jp0[k]!) <= START_STILL);
      if (!standing) guard = null;     // moved before its record came: no guard
      else if (!armGuard(t) && performance.now() - guard.t0 > START_RECORD_WAIT_MS) {
        guard = null;                  // no record: the projection as before the guard
      } else if (!guard.armed) {
        // Standing where the last run left it, its record not here yet:
        // nothing projected, the line suppressed (the last run's
        // motion_line is not this run's). Armed, a standing start is
        // projected under the cap like a moving one (a tool-change dialog,
        // M0, a dwell: the run's beginning, never its end).
        runPlayhead.value = null;
        runOffPath.value = false;
        runCum.value = null;
        runLineState.value = { line: 0, trusted: false, subName: null };
        subExecState.value = null;
        return;
      }
    }
    // The LIVE tool offset (liveWcsOf): the joints are physical, never
    // inverted with the parse's tool basis. Unknown: no claim this frame.
    const live = liveWcsOf(d);
    if (!live) {
      runPlayhead.value = null;
      runOffPath.value = false;
      runCum.value = null;
      runLineState.value = null;
      subExecState.value = null;
      return;
    }
    const trusted = !viewerGcode.value?.lines_untrusted;
    const line = trusted ? (d.motion_line as number | null | undefined) : null;
    const span = line ? lineRange(t.lineIndex, line) : undefined;
    // Forward kins for the live joints: the machine's ACTUAL switchkins pin
    // and plane frame when sampled — same authority as the joints being
    // inverted; the hint span's (or track-start) segment mode stands in.
    const ktLive = d.kins_type;
    const ktNow = ktLive != null ? ktLive : (t.mode?.[span?.end ?? 0] ?? null);
    const fN = t.frame?.[span?.end ?? 0];
    const frameNow = liveKinsFrameOf(d)
      ?? ((fN != null && fN !== EVENT_NONE && t.frames) ? t.frames[fN] ?? null : null);
    const m = machineFromJoints(jp, viewerInit.value?.axes ?? [], live, kinsSpec.value, ktNow, frameNow);
    let cap: number | null = null;
    if (guard?.armed) {
      const now = performance.now();
      const step = guard.lastM
        ? Math.hypot(m[0]! - guard.lastM[0]!, m[1]! - guard.lastM[1]!, m[2]! - guard.lastM[2]!)
        : Math.hypot(...[0, 1, 2].map(k => (jp[k] ?? 0) - (guard!.jp0[k] ?? 0)));
      guard.travelled += step;
      if (step > START_STILL) guard.movingS += (now - guard.lastT) / 1000;
      guard.lastM = m;
      guard.lastT = now;
      const reach = guard.timeBased
        ? guard.movingS * START_REACH_RATE + START_REACH_SLACK_S
        : guard.travelled + Math.sqrt(RUN_ESCAPE_D2);
      cap = guard.seedCum + reach;
    }
    const out = watcher.update({
      track: t, machine: m, wcs: live, epochTerms: epochTerms.value,
      hintSpan: span ?? null, nowMs: performance.now(), cap,
    });
    if (out.phase === "attached" && out.cum != null) guard = null;
    runOffPath.value = out.phase === "offPath";
    if (out.costMs > PLAYHEAD_SLOW_MS && performance.now() - lastSlowEmit > 10_000) {
      lastSlowEmit = performance.now();
      emitTelemetry("ui.playhead_slow", { cost_ms: Math.round(out.costMs), probed: out.probed,
                                          points: t.count, phase: out.phase });
    }
    // the run check's hint (plan „Prüfung im Lauf“ 3b): attached only
    runPlayhead.value = out.phase === "attached" && out.index != null ? { track: t, index: out.index } : null;
    if (out.phase === "offPath") {
      // Frozen playhead — the machine is somewhere the program never goes
      // (toolchange park); pretending otherwise is the old bug. The
      // published state is SUPPRESS, never null: null would let App.vue fall
      // back to motion_line's colliding sub numbers. offPath (W5) lets
      // resolveCurrentLine apply the text-trusted motion_line rescue (the
      // approach executing a real main line).
      runLineState.value = { line: 0, trusted: false, subName: null, offPath: true };
      subExecState.value = null;
      return;
    }
    if (out.cum == null) return;
    runCum.value = out.cum;
    // End state (W3 P4): the playhead pinned at the terminal vertex has
    // nothing further to attribute — trailing non-motion lines (M2) are
    // unknowable, so present "end" instead of freezing on the last line.
    const i = out.index!;
    if (i === t.count - 1 && atTrackEnd(t, out.cum)) {
      // W5: the unique text-scanned program-end line displays here — the
      // track cannot know what follows the last move, the text can.
      runLineState.value = { line: endLine.value ?? 0, trusted: endLine.value != null, subName: null, atEnd: true };
      subExecState.value = null;
      return;
    }
    // Text-panel line state (W2 P6): the ONE shared gating rule (W3 P4) —
    // per-point trust from the wire when the track carries it; legacy
    // tracks fall back to the wholesale flag. The published line is the
    // GATED display line (W4: inside an attributed sub span that is the
    // CALL/trigger line, viaCall) — never the raw colliding sub number.
    const disp = displayLineForPoint(t, i, trusted);
    runLineState.value = {
      line: disp.line ?? 0, trusted: disp.line != null, subName: disp.subName,
      viaCall: disp.viaCall, subLine: disp.subName ? t.lines[i] ?? null : null,
    };
    publishSubExec(t, i, disp.subName);
  };
  watch(st, onStatus);
  // Another program (or the same one re-parsed, or none shown): the watcher
  // starts over — the old track's playhead goes with it (P2b-F1 scene). A
  // mid-run pinned re-parse lands here too: the next running status
  // re-derives the playhead on the NEW track (the watcher re-attaches), and
  // its reader (_startRunCheck) takes only a playhead of the shown track
  // (runDisplay.test.ts).
  watch(track, () => {
    watcher.reset();
    guard = null;
    runPlayhead.value = null;
    runOffPath.value = false;
    runCum.value = null;
    runLineState.value = null;
    subExecState.value = null;
  });
}

/** The code panel's marks of the program (Codex R177/R178): the soft-limit
 *  records' lines (limitMarks — found on the program's track, never a raw
 *  number) and the tool changes' lines (toolMarks — where a move follows).
 *  A re-mounted viewer (a hot reload) is built before the old one's
 *  onUnmounted runs: each clears only what it set. */
export function useProgramMarks(): void {
  const track = computed(() => viewerGcode.value?.scrubTrack ?? null);
  const place = computed(() => limitPlaces(viewerGcode.value?.violations ?? null, track.value, track.value,
                                           !viewerGcode.value?.lines_untrusted));
  let limitSet: LimitMarks | null = null;
  watch(place, p => { limitSet = p.lines; limitMarks.value = p.lines; }, { immediate: true });
  onUnmounted(() => { if (limitMarks.value === limitSet) limitMarks.value = NO_LIMIT_MARKS; });

  const textToolLines = computed(() => toolChangeLinesFromText(gcodeContent.value));
  const tools = shallowRef<ToolMarks>(NO_TOOL_MARKS);
  watch([track, viewerGcode, textToolLines], ([t]) => {
    const m = new Map<number, number>();
    if (t) for (const [line, tool] of toolChangeLines(textToolLines.value)) if (spanAtOrAfterLine(t, line)) m.set(line, tool);
    tools.value = m;
    toolMarks.value = m;
  }, { immediate: true });
  onUnmounted(() => { if (toolMarks.value === tools.value) toolMarks.value = NO_TOOL_MARKS; });
}
