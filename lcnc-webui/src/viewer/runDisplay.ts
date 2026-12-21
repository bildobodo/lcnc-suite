// What the program's track shows that is NOT the simulation (settings split
// package 2, operator 2026-11-07, plan Codex R335 SS334-04): the live run on
// the program's track — the code panel's line (runLineState / subExecState),
// the run check's hint (runPlayhead), the cum the timeline's playhead follows
// (runCum) — and the code panel's tool-change and soft-limit marks (toolMarks
// / limitMarks). They used to be made inside ScrubBar.vue; a device whose
// simulation is off has no timeline and still sees its run and its marks.
// ThreeViewer runs both, once.
import { computed, onUnmounted, ref, shallowRef, watch } from "vue";
import { status, viewerGcode, viewerInit, gcodeContent, emitTelemetry, statusAdoptionOf } from "../lcncWs";
import { INTERP_IDLE, TASK_MODE_AUTO } from "../lcnc";
import { parseRunBasis } from "../runBasis";
import { simMode } from "../simMode";
import { lineRange } from "./lineIndex";
import { machineFromJoints, displayLineForPoint, atTrackEnd, lineSpanCum, programEndLine } from "./scrubTrack";
import { createRunWatcher } from "./runWatcher";
import { runPlayhead } from "./runPlayhead";
import { runLineState, subExecState, type RunLineState } from "../trackHighlight";
import { guardDecision, jointTolerances, movedFrom, ownLineSegments, poseOf, startCumOf, type Adoption, type IdleRef } from "./runStartGuard";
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
/** The run's position while the start guard hides the last run's (plan
 *  run-playhead B rule 7): null = nothing hidden (runCum governs); `{ cum:
 *  null }` = no position — the bar shows none, no time, no percent; `{ cum:
 *  c }` = the PROVEN start of this run. A new object per derivation (a track
 *  change re-derives it, also to the same number). Ends at this run's first
 *  own position. */
export const runStartPos = shallowRef<{ cum: number | null } | null>(null);

/** The code panel's line while the start guard stands or the last run's
 *  hint is locked (rules 3, 4, 6): no claim and no motion_line rescue — no
 *  `offPath`. One object: re-publishing it triggers nothing. */
const SUPPRESS: RunLineState = Object.freeze({ line: 0, trusted: false, subName: null });

/** A positive integer program line, else null. */
const lineNo = (v: unknown): number | null => (typeof v === "number" && Number.isInteger(v) && v > 0 ? v : null);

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
/** The fields of one observed AUTO edge (Codex R742 Q742-2): the decision,
 *  the gap between the two supplying receipts (worker clock), each side's lag
 *  from that receipt to its adoption and the old rule's age (page clock) —
 *  never a difference across the two clocks. null: not known. */
export function startGuardFields(why: string, idle: IdleRef | null, edge: Adoption | undefined): Record<string, unknown> {
  const r1 = (v: number | null) => (v == null || !Number.isFinite(v) ? null : Math.round(v * 10) / 10);
  const lag = (adoptedAt: number | undefined, rx: number | undefined) => (adoptedAt != null && rx != null ? r1(adoptedAt - rx) : null);
  return {
    decision: why,
    gap_ms: idle && edge?.lastReceipt != null ? r1(edge.lastReceipt - idle.lastReceipt) : null,
    idle_lag_ms: idle ? lag(idle.adoptedAt, idle.lastReceiptPage) : null,
    edge_lag_ms: edge ? lag(edge.adoptedAt, edge.lastReceiptPage) : null,
    old_age_ms: idle && edge ? r1(edge.adoptedAt - idle.receipt) : null,
    idle_seen: idle != null,
    edge_qualifies: edge?.qualifies ?? null,
    same_conn: idle && edge ? idle.conn === edge.conn : null,
    same_epoch: idle && edge ? idle.epoch === edge.epoch : null,
  };
}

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
  // The start guard (plan run-playhead B v8, viewer/runStartGuard.ts): per
  // configured joint its tolerance from viewer_init (null: no guard, A).
  const tolerances = computed(() => jointTolerances(viewerInit.value as Record<string, unknown> | null));
  /** The last status seen EXPLICITLY idle whose adoption qualified (rule 1). */
  let idleRef: IdleRef | null = null;
  /** This run's guard while it stands: the idle pose (rules 3, 5). */
  let guard: { pose: number[]; tol: number[] } | null = null;
  /** The last run's motion_line, treated as absent until a new positive line (rule 6).
   *  After a change of owner (`first`) the first positive line seen behind it
   *  is stale too (`also`): the gap may have hidden the old run's tail, whose
   *  last line the new run still carries (Fable R743 F1). Every line locked so
   *  far stays locked until the release — a second change before it adds its
   *  first line, never replaces one (Codex R744 MT-I201). */
  let lock: { stale: number | null; also?: Set<number>; first?: boolean } | null = null;
  /** The last run's position hidden until this run's first own (rule 7):
   *  the PROVEN start line, null when not proven. `guarded`: the hide of a
   *  guarded start — its first own position comes ONLY from the run's own
   *  line (rule 8); a run whose start was not seen (MT-I195) waits the same
   *  way (Codex R741 MT-I200); a first view in the middle of a run is A. */
  let hide: { startLine: number | null; guarded: boolean } | null = null;
  /** Each line's own segments on the shown track (rule 8), checked once per
   *  line: a recurring or very long line costs its check once, not per frame. */
  const ownCache = new Map<number, { from: number; to: number } | null>();
  let ownCacheTrack: ScrubTrack | null = null;
  const ownSegs = (t: ScrubTrack, line: number) => {
    if (t !== ownCacheTrack) { ownCache.clear(); ownCacheTrack = t; }
    let v = ownCache.get(line);
    if (v === undefined) {
      v = ownLineSegments(t, line, !!viewerGcode.value?.lines_untrusted);
      ownCache.set(line, v);
    }
    return v;
  };
  /** A frame without a claim keeps the line SUPPRESSED while the last run's
   *  line is locked (rule 4) or a guarded start waits for its own line
   *  (rule 8, Codex R740 MT-I198): null would let the code panel and the bar
   *  fall back to the raw motion_line — a sub's number lighting a main row. */
  const holdsLine = () => !!lock || !!hide?.guarded;
  /** The last positive motion_line of this run's frames BEFORE the current
   *  one (Codex R741/R742 MT-I200): a change of owner locks that line. */
  let lastLine: number | null = null;
  const startPos = (h: { startLine: number | null }) => ({
    cum: h.startLine == null ? null : startCumOf(track.value, h.startLine, !!viewerGcode.value?.lines_untrusted),
  });
  /** The connection, visibility epoch and run record this run's state was
   *  observed under (Codex R738 MT-I195); null when the edge had no adoption. */
  let runOwner: { conn: number; epoch: number | null; runId: number | null } | null = null;
  const runIdOf = (): number | null => {
    const rid = (status.value?.run_basis as { run_id?: unknown } | null | undefined)?.run_id;
    return typeof rid === "number" ? rid : null;
  };
  const ownerOf = (): typeof runOwner => {
    const a = statusAdoptionOf(status.value);
    return a ? { conn: a.conn, epoch: a.epoch, runId: runIdOf() } : null;
  };
  /** No claim this frame (rule 3), the line suppressed. */
  const noClaim = (line: RunLineState | null) => {
    runPlayhead.value = null;
    runOffPath.value = false;
    runCum.value = null;
    runLineState.value = line;
    subExecState.value = null;
  };

  watch(st, (d) => {
    // The idle reference (rule 1): the NEWEST explicit idle, adopted on this
    // connection, in this visibility epoch, visible, with its receipts — an
    // idle that cannot be the reference leaves none, never an older one.
    if (d.interp_state === INTERP_IDLE) {
      const a = statusAdoptionOf(status.value);
      if (a?.qualifies && a.epoch != null && a.receipt != null && a.lastReceipt != null) {
        const tol = tolerances.value;
        const rid = (status.value?.run_basis as { run_id?: unknown } | null | undefined)?.run_id;
        idleRef = {
          conn: a.conn, epoch: a.epoch, receipt: a.receipt,
          lastReceipt: a.lastReceipt, lastReceiptPage: a.lastReceiptPage, adoptedAt: a.adoptedAt,
          pose: tol ? poseOf(d.joint_pos, tol.length) : null,
          motionLine: lineNo(d.motion_line),
          runId: typeof rid === "number" ? rid : null,
        };
      } else idleRef = null;
    }
    // A run's start and end reset the display FIRST, in this frame — a
    // separate watch on `running` ran after this one and wiped the first
    // frame's projection (an off-path start read "···" until the next frame).
    const r = running.value;
    // The run's state belongs to the connection, the visibility epoch and the
    // run record it was observed under (Codex R738 MT-I195). Another of them
    // between two running frames — an idle the display never adopted (a
    // reconnect, a hidden page, folded frames) — is a run whose start was not
    // seen: its state is dropped, nothing re-arms from an idle before the gap,
    // and the run waits for its own main line with NO position (the old
    // run's time never stays; MT-I200 below). A record
    // that only changes state (sending → sent) is the same run; a record
    // arriving after an edge without one is taken, not a change.
    if (r && wasRunning) {
      const now = ownerOf();
      if (runOwner && now && (now.conn !== runOwner.conn || now.epoch !== runOwner.epoch
                              || (now.runId != null && runOwner.runId != null && now.runId !== runOwner.runId))) {
        // The pose, the idle reference, the start and the projection go
        // (MT-I195); the run WAITS for its own main line like a guarded
        // start (rule 8, Codex R741 MT-I200 / Fable F3): A here brought the
        // old end back (549.9 of 550) when the gap fell in an opening M600.
        // A still locked line stays locked; otherwise the last positive line
        // before the gap is the stale one, shown end or not (Codex R742: no
        // B run's last frame reached the end exactly — 399.98 before the gap
        // put the new run at 549.9). The first positive line seen behind the
        // change is stale too when it differs (Fable R743 F1: the gap hid the
        // old run's tail — line 30 before it, the old 229 after it put the
        // new run at 550); a positive line that is neither releases. A
        // second change before the release keeps every line locked so far
        // and adds its own first one (Codex R744 MT-I201: replacing it let
        // the old 229 back at 549.9 after 30, 229 without the epoch, 248
        // with it). The price: a run that goes on behind the change waits
        // one more line. No start from the old idle.
        watcher.reset();
        guard = null; idleRef = null;
        if (lock) lock.first = true;
        else lock = { stale: lastLine, first: true };
        hide = { startLine: null, guarded: true };
        noClaim(SUPPRESS);
        runStartPos.value = startPos(hide);
        runOwner = now;
      } else if (runOwner && now && runOwner.runId == null && now.runId != null) {
        runOwner.runId = now.runId;
      }
    }
    if (r !== wasRunning) {
      wasRunning = r;
      watcher.reset();
      runPlayhead.value = null;
      runOffPath.value = false;
      runCum.value = null;
      guard = null; lock = null; hide = null;
      lastLine = null;
      runStartPos.value = null;
      runOwner = r ? ownerOf() : null;
      if (r) {
        // Armed only at a fresh observed start (rule 1); the start shown
        // only when THIS run's record proves it (rule 7).
        const tol = tolerances.value, idle = idleRef;
        const edge = statusAdoptionOf(status.value), auto = d.task_mode === TASK_MODE_AUTO;
        const why = guardDecision({ idle, edge, taskModeAuto: auto, jointCount: tol ? tol.length : null });
        if (auto) emitTelemetry("run.start_guard", startGuardFields(why, idle, edge));
        if (why === "armed" && tol && idle?.pose) {
          guard = { pose: idle.pose, tol };
          lock = { stale: idle.motionLine };
          const rb = parseRunBasis(status.value?.run_basis);
          const proven = rb != null && rb.runId !== idle.runId && (rb.state === "sending" || rb.state === "sent") && rb.startLine != null;
          hide = { startLine: proven ? rb.startLine : null, guarded: true };
          runStartPos.value = startPos(hide);
          runLineState.value = SUPPRESS;
          if (!simMode.value) subExecState.value = null;
        }
      }
      if (!r) runLineState.value = null;
      if (!r && !simMode.value) subExecState.value = null;
    }
    if (!r || simMode.value) return;
    { const ml = lineNo(d.motion_line); if (ml != null) lastLine = ml; }
    const jp = d.joint_pos;
    // The last run's hint unlocks at a NEW positive line (rule 6).
    if (lock) {
      const ml = lineNo(d.motion_line);
      if (ml != null) {
        if (lock.first) {
          lock.first = false;
          if (ml !== lock.stale) (lock.also ??= new Set<number>()).add(ml);
        } else if (ml !== lock.stale && !lock.also?.has(ml)) lock = null;
      }
    }
    // While the machine stands at the idle pose, or the frame proves no
    // motion: no claim (rules 3, 5). The first move ends the guard for the
    // run — also without a live offset (the projection then waits for it).
    if (guard) {
      if (movedFrom(jp, guard.pose, guard.tol) === true) guard = null;
      else { noClaim(SUPPRESS); return; }
    }
    const t = track.value;
    if (!t) {
      if (holdsLine()) runLineState.value = SUPPRESS;   // rules 4, 8: never null then
      return;
    }
    // The LIVE tool offset (liveWcsOf): the joints are physical, never
    // inverted with the parse's tool basis. Unknown joints or an unknown
    // offset — alone or together: no claim this frame, the last position is
    // not left standing (Codex R723 MT-I182).
    const live = liveWcsOf(d);
    if (!Array.isArray(jp) || !live) {
      noClaim(holdsLine() ? SUPPRESS : null);   // rules 4, 8 (MT-I198)
      return;
    }
    const trusted = !viewerGcode.value?.lines_untrusted;
    // The lock applies BEFORE the span is formed (rule 6): neither the hint
    // nor the fallback kins mode and plane frame come from the stale line.
    const line = trusted && !lock ? (d.motion_line as number | null | undefined) : null;
    // Rule 8 (Codex R739 MT739-01/02): until the first own position after a
    // guarded start, ONLY the run's own line places it — its segments when it
    // is one valid span of the main program (`ownLineSegments`), else nothing
    // this frame. The same check governs the kins mode and plane frame taken
    // from the line below. undefined: not in that state (A).
    const first = hide?.guarded ? (line ? ownSegs(t, line) : null) : undefined;
    // No such span — a subroutine's or a remap's line (the M600 at a
    // program's start), a recurring or untrusted line, none at all: no claim
    // this frame, SUPPRESS like the standing guard. Off path would let
    // resolveCurrentLine light the main row of the sub's line number (round
    // gate rg-fixb3; the jump the operator saw).
    if (first === null) { noClaim(SUPPRESS); return; }
    const span = first !== undefined ? (first ? { start: first.from, end: first.to } : undefined)
                                     : (line ? lineRange(t.lineIndex, line) : undefined);
    // Forward kins for the live joints: the machine's ACTUAL switchkins pin
    // and plane frame when sampled — same authority as the joints being
    // inverted; the hint span's (or track-start) segment mode stands in.
    const ktLive = d.kins_type;
    const ktNow = ktLive != null ? ktLive : (t.mode?.[span?.end ?? 0] ?? null);
    const fN = t.frame?.[span?.end ?? 0];
    const frameNow = liveKinsFrameOf(d)
      ?? ((fN != null && fN !== EVENT_NONE && t.frames) ? t.frames[fN] ?? null : null);
    const m = machineFromJoints(jp, viewerInit.value?.axes ?? [], live, kinsSpec.value, ktNow, frameNow);
    const out = watcher.update({
      track: t, machine: m, wcs: live, epochTerms: epochTerms.value,
      hintSpan: span ?? null, nowMs: performance.now(),
      ...(first !== undefined ? { ownLine: first } : {}),
    });
    runOffPath.value = out.phase === "offPath";
    if (out.costMs > PLAYHEAD_SLOW_MS && performance.now() - lastSlowEmit > 10_000) {
      lastSlowEmit = performance.now();
      emitTelemetry("ui.playhead_slow", { cost_ms: Math.round(out.costMs), probed: out.probed,
                                          points: t.count, phase: out.phase });
    }
    // the run check's hint (plan „Prüfung im Lauf“ 3b): attached only
    runPlayhead.value = out.phase === "attached" && out.index != null ? { track: t, index: out.index } : null;
    // Rule 8 (Codex R741 Q741-1 (a), Fable F2): a MISS of the first own
    // projection claims nothing either — the number is the only evidence,
    // and a subroutine's motion the preview does not contain (the
    // toolsetter's real probe) can carry a main line's number. The rescue
    // applies only after the first own position.
    if (out.phase === "offPath" && hide?.guarded) { noClaim(SUPPRESS); return; }
    if (out.phase === "offPath") {
      // Frozen playhead — the machine is somewhere the program never goes
      // (toolchange park); pretending otherwise is the old bug. The
      // published state is SUPPRESS, never null: null would let App.vue fall
      // back to motion_line's colliding sub numbers. offPath (W5) lets
      // resolveCurrentLine apply the text-trusted motion_line rescue (the
      // approach executing a real main line).
      // Locked (rule 6): no `offPath` — no motion_line rescue of the stale line.
      runLineState.value = lock ? SUPPRESS : { line: 0, trusted: false, subName: null, offPath: true };
      subExecState.value = null;
      return;
    }
    if (out.cum == null) return;
    runCum.value = out.cum;
    // This run's first own position: nothing is hidden any more (rule 7).
    if (hide) { hide = null; runStartPos.value = null; }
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
  });
  // Another program (or the same one re-parsed, or none shown): the watcher
  // starts over — the old track's playhead goes with it (P2b-F1 scene). A
  // mid-run pinned re-parse lands here too: the next running status
  // re-derives the playhead on the NEW track (the watcher re-attaches), and
  // its reader (_startRunCheck) takes only a playhead of the shown track
  // (runDisplay.test.ts).
  watch(track, () => {
    watcher.reset();
    // The old track's own-line checks go with it (Codex R740 MT-I199): the
    // cache must not hold a whole track past its unload.
    ownCache.clear(); ownCacheTrack = null;
    noClaim(wasRunning && (guard || holdsLine()) ? SUPPRESS : null);   // rules 4, 8
    // The hidden start re-derived on the new track (rule 7) — a new object
    // also for the same number: the bar resets its position at a change.
    if (hide) runStartPos.value = startPos(hide);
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
