import { createOwnedCollisionWorker } from "./collisionWorkerOwner";
import { collisionModelKey } from "./collisionModelKey";
import { computed, onUnmounted, ref, shallowRef, toRaw, watch, nextTick } from "vue";
import { getCachedGeometry, getCollisionGeometry, machineReady } from "./machineAssetCache";
import { viewerInit, viewerGcode, status, emitTelemetry, noteWitnessDone, previewRefresh, previewBasisPending, runBasis, previewOrigin, previewDecoding, connected, driftDecision, startAdmitted, onStartAdmission, type ViewerInit } from "../lcncWs";
import { driftVerdict, type DriftWait } from "./driftWait";
import { simulationOn } from "../defaults";
import { useProgramMarks, useRunDisplay } from "./runDisplay";
import { INTERP_IDLE, TASK_MODE_AUTO } from "../lcnc";
import { runInProgress } from "../runBasis";
import { admitRunCheck, basisFromLive, basisFromRun, sameCheckInputs, uncheckedRun, type CheckBasis } from "./checkBasis";
import { jobKey } from "./colJobKey";
import { captureCheckContext, headerOf, nextHeaderCache, type CheckContext, type HeaderCache } from "./checkContext";
import { runPlayhead } from "./runPlayhead";
import { timeSpan } from "../viewerPerf";
import { type PartFrameMachine, type PartFrameWcs } from "./partFrame";
import { parseProbeBands, parseProbeStops } from "./probeStop";
import { epochTermsFor } from "./wcsEpochs";
import { specFromWire, semanticKinsMode } from "./kins";
import { buildEntryTrack, displayLineForPoint, lineSpanCum, sliceTrack } from "./scrubTrack";
import type { CollisionBody, CollisionResult, ModelUse } from "./collision";
import { partCollides, startDependentOf } from "./collision";
import type { CollisionLineQuery } from "./collisionMarks";
import type { ClkReply, CollisionComputeEnd, CollisionWitness, PauseWhy, ShardCost, ShardExpect, ShardWord } from "./collisionWorker";
import { CLK_EVERY_MS, CollisionProgressTelemetry } from "./collisionProgress";
import { copyTrackForWorker } from "./colTrackCopy";
import { type HoldEvent, type HoldStep } from "./bakeHold";
import { mergeBeginningOntoBase, mergeEntryResult } from "./sweepMerge";
import { runBeginOf, runBeginView, type RunBeginStart, type RunSide } from "./startDep";
import { planEntryCheck } from "./sweepEntry";
import { gcodeShownText, gcodeTextState, type ScrubTrack } from "../ws/bulkData";
import { ContactPublisher, contactOwners, type PublisherMessage } from "./contactPublisher";
import { ContactStore, EP_AT_START, EP_RAPID, IV_ENTER_DECIDED, IV_EXIT_DECIDED, IV_POSSIBLE, NONE, type StoreDelta } from "./contactStore";
import { findKey, heldBytes, indexAfter, displayLineAt, displayLineRuns, lineMark, retireView, runsOf, targetAt, targetKey, targetPos, targetWindow, tintAt, viewCounts, type LineAt, type LineRuns } from "./contactView";
import { buildShownSteps, specKey, type ShownContacts, type ShownSource, type ShownSpec } from "./shownContacts";
import { wordsOfCounts } from "./sweepWords";
import { simMode } from "../simMode";

interface CollisionSessionDeps {
  previewFailedHere: Readonly<{ value: boolean }>;
  emit(event: "collision-lines", query: CollisionLineQuery | null): void;
  vst: Readonly<{ value: NonNullable<typeof status.value>["data"] | null }>;
  _updateClashTint(line: number | null, cum: number | null): void;
  readonly _scrubLineNo: number | null;
  readonly _scrubCum: number | null;
  _pfMachine(init: ViewerInit): PartFrameMachine;
  readonly _unitScale: number;
  _pv: Parameters<typeof basisFromLive>[0];
  _unknownProgramTools(): number[];
  _toolVisual(diamRaw: number | null | undefined, lenRaw: number | null | undefined): { diam: number; len: number };
  _programToolDims(): Record<number, { diam: number; len: number }> | undefined;
  _holdApply(e: HoldEvent): HoldStep;
  refreshG30(): void;
  _debounceFired: { bake: number; check: number; settle: number };
}

// Requests, contact publication and their test seams have one owner per
// mounted viewer. Scene drawing, scrub pose and the shared bake hold stay
// with the viewer; their changing scalars are read through live getters.
export function createCollisionSession(deps: CollisionSessionDeps) {
  const { previewFailedHere, emit, vst, _updateClashTint, _pfMachine, _pv,
    _unknownProgramTools, _toolVisual, _programToolDims, _holdApply, refreshG30, _debounceFired } = deps;
  // ---- Collision sweep (offline dry run, stage 3) ----
  // Sweeps the machine model through the scrub track off-thread and reports
  // tool-side vs work-side body pairs inside the clearance margin. Owned here
  // (not ScrubBar) because this component holds the machine def, the cached
  // STL geometries, and the live tool dims. Results reflect the CHECK-TIME
  // WCS and tool — a new program invalidates them; re-check after touch-off.
  const COLLISION_MARGIN_MM = 2;
  let _colWorker: Worker | null = null;
  let _colReqId = 0;
  /** The page's collision model generation (P2b-1, the join): a new one for
   *  every model key a request names that the last did not — every
   *  model-building input, never the tool. */
  let _colModelGen = 0;
  let _colModelGenKey: string | null = null;
  function _colModelGenOf(key: string): number {
    if (key !== _colModelGenKey) { _colModelGenKey = key; _colModelGen++; }
    return _colModelGen;
  }
  /** The model generation each request in flight named (a result's join),
   *  and the longest base tool variant its instances reported. */
  const _colReqModelGen = new Map<number, number>();
  const _colReqVariantMs = new Map<number, number>();
  /** A worker instance's word for request `id` (plan v4, the join: page,
   *  instance, request, model generation) — `collision.model_built` where the
   *  request built the model, `collision.model_reused` where the instance held
   *  it; posted before the sweep, so a cancelled check counts its build too. */
  function _colNoteModel(id: number, u: ModelUse, shard: number | null) {
    // instance ↔ shard (plan checks v3 §3.4): a warm model's reuse binds too
    if (_colWitnessReqs.has(id)) _witPush(_colWitLog.models, { request: id, shard, instance: u.instance, built: u.built, recv: performance.now() });
    emitTelemetry(u.built ? "collision.model_built" : "collision.model_reused",
      { id, instance: u.instance, shard, model_gen: _colReqModelGen.get(id) ?? null, ...(u.built ? { ms: u.ms } : {}),
        tool_variant_ms: u.variantMs });
    _colReqVariantMs.set(id, Math.max(_colReqVariantMs.get(id) ?? 0, u.variantMs));
    if (_colReqVariantMs.size > 16) _colReqVariantMs.delete(_colReqVariantMs.keys().next().value as number);
  }
  // The contact tables of step 4 package 2: every request asks the sweep for
  // them; they land in two copies per request, the views are built from the
  // work copy in bounded steps and published with what the bar shows, the
  // other copy catches up and only then are the deltas acknowledged (plan 3.6,
  // viewer/contactPublisher.ts).
  /** What the bar shows of the check — published with the views it reads, never ahead of them (plan 3.6). */
  interface ColShown {
    busy: boolean; progress: number; result: CollisionResult | null; track: ScrubTrack | null;
    stopped: { covered: number; reason: "motion" } | null; resumable: boolean;
    partial: CollisionResult | null; partialTrack: ScrubTrack | null;
    entryResult: { track: ScrubTrack; result: CollisionResult; checking?: boolean } | null;
    previous: { collisions: number; text: string; complete: boolean; version: number | null } | null;
    context: CheckContext | null; contextStale: boolean; runCheck: typeof collisionRunCheckView.value;
  }
  const _contacts: ContactPublisher<ScrubTrack, ShownContacts, ColShown> = new ContactPublisher<ScrubTrack, ShownContacts, ColShown>({
    // every track _colViewSpec may show something on: the result's, the
    // partial's, the one a run check's beginning stands on, the entry track
    tracks: () => {
      const sf = collisionSideFirst.value;
      return [collisionTrack.value, collisionPartialTrack.value, _colRunSideBase()?.trk, collisionEntry.value?.track, sf && !sf.run ? sf.entry : null]
        .filter((t): t is ScrubTrack => !!t);
    },
    specOf: trk => {
      const spec = trk.count >= 1 ? _colViewSpec(trk) : null;
      if (!spec) return null;
      return { key: `${specKey(spec)}|${_colTimelineCols}`, ids: [spec.base?.id, spec.side?.id].filter((x): x is number => x != null), spec };
    },
    // the view and what the bar reads of it — the build the guards run (shownContacts.ts)
    *build(trk, spec, tables, held) {
      return yield* buildShownSteps(tables, spec as ShownSpec, held, _lineAtOf(trk), _colTimelineCols, _sliceEnd(trk));
    },
    effect: m => _colOnMessage(m as never),
    stage: () => _colStage(),
    publish: s => { colShown.value = s; contactsVersion.value++; },
    retire: sv => retireView(sv.view),
    viewBytes: sv => heldBytes(sv.view),
    ack: a => { _colWorker?.postMessage(a); _contactsLog.acks++; },
    owners: () => _colContactOwners(),
  });
  /** Whose contact tables stay (Codex R147 VP-I106): the request and side run
   *  in flight and every request behind what is shown. */
  function _colContactOwners(): Set<number> {
    return contactOwners({ main: _colReqId, side: _colSide?.id ?? null,
      result: collisionResult.value ? _colResultReq : null, entry: collisionEntry.value?.id ?? null,
      runSide: collisionRunSide.value?.id ?? null, sideFirst: collisionSideFirst.value?.id ?? null });
  }
  const _contactsLog = { messages: 0, acks: 0, maxDeltaRows: 0 };
  let _colStartedAt = 0;   // performance.now() of the running sweep's post (telemetry)
  // The AUTO sweep runs on load and on WCS/tool changes and must never own
  // the machine for long: a 1.18 M-point program ran ~2 h per sweep, restarted
  // on every touch-off, and starved the operator's GPU the whole time
  // (2026-09-10). The sweep PAUSES while the camera moves and its budget
  // counts active time only, so a pause never costs the sweep anything.
  // Sweeps are OPEN-ENDED (2026-09-13, operator decision): the 300 s budget of
  // the certificate-fix era and the ❚❚ / ▶ / ↻ button are gone — camera
  // interaction and a hidden tab PAUSE the worker, a rotary jog PARKS it (and
  // a settled pose resumes it), and the iterator's 4 M-sample backstop is the
  // only hard limit, reported as `truncated`. A program in permanent contact
  // sweeps for minutes; that is its cost, off the main thread.
  // The modelKey the worker holds a resident BVH model for (bodies are sent
  // only when it changes); null after a worker (re)creation or a failure.
  let _colModelSent: string | null = null;
  let _colNeedBodiesRetried = false;
  // Parked sweep (a rotary jog): the worker holds the suspended generator;
  // `collisionResult` carries the sweep-so-far (truncated) so its marks show.
  const collisionStopped = ref<{ covered: number; reason: "motion" } | null>(null);
  const collisionResumable = ref(false);
  let _colStopPending = false;   // a stop is on its way to the worker's next checkpoint
  // Live findings (2026-09-13): the worker's UNREFINED sweep-so-far, posted
  // with its progress at most every half second while the record count
  // changes — ticks, bands, the tint and the code-panel marks show clashes as
  // the sweep finds them; the refined result replaces it when the sweep ends
  // or parks. Keyed on the track it is being swept on.
  const collisionPartial = shallowRef<CollisionResult | null>(null);
  const collisionPartialTrack = shallowRef<ScrubTrack | null>(null);
  // Entry-segment OVERLAY (sim entry, 2026-09-12 second attempt): the SIDE
  // sweep's result for an entry track built on `base`, merged with the base
  // result at display time (collisionEntryResult). The base result keeps its
  // own identity, so a sim entry never cancels the program's sweep and a
  // re-entry never re-sweeps it (viewer/sweepEntry.ts pins the plan).
  const collisionEntry = shallowRef<{ id: number; track: ScrubTrack; base: ScrubTrack; result: CollisionResult; shift: number;
                                      /** the side run's track's end (its own axis) */ sliceEnd: number } | null>(null);
  /** A side sweep that has found a contact while it runs (Codex R136 VP-I93):
   *  the entry move and the start-dependent beginning — the whole program on a
   *  dependent one — are side sweeps; their contact shows before their result,
   *  from their tables — set by the side run's first touch interval (C2: the
   *  delta that brings it), never at its start. Ends with the side sweep
   *  (every path that ends or replaces `_colSide`). */
  const collisionSideFirst = shallowRef<{ id: number; entry: ScrubTrack; base: ScrubTrack; shift: number; sliceEnd: number;
                                          run?: { gen: number } } | null>(null);
  let _colSide: { id: number; entry: ScrubTrack; base: ScrubTrack; slice: ScrubTrack; shift: number; retried: boolean; startedAt: number;
                  /** a run check's bound beginning (parity-ef plan E5/E7): its run generation and basis */
                  run?: { gen: number; basis: CheckBasis } } | null = null;
  // The run check's beginning bound to the run's start joints, swept beside it
  // (parity-ef plan E5/E7): merged onto the base track's axis while the run
  // check that asked for it is on.
  const collisionRunSide = shallowRef<{ id: number; gen: number; base: ScrubTrack; bound: ScrubTrack; result: CollisionResult; shift: number; sliceEnd: number } | null>(null);
  // ...and where that side sweep stands until its result is merged: posted
  // and running, or ended without a result — "being checked" only while it
  // runs (Codex R134 VP-I90: a failed one read "start still checking" for good).
  const collisionRunSideState = shallowRef<{ gen: number; side: RunSide } | null>(null);
  /** The run check `gen`'s side sweep ended with no result: its beginning is
   *  not checked, said with why. */
  function _colRunSideFailed(gen: number, why: string) {
    if (collisionRun.value?.gen === gen) collisionRunSideState.value = { gen, side: { state: "failed", why } };
  }
  let _colSideSeq = 0;   // side ids are NEGATIVE — their own space beside _colReqId
  // Rotary pose at the start of the current leg / as last seen: a rotary jog
  // parks the sweep (its track is about to be re-parsed); a settled pose with
  // an unchanged preview resumes it. Linear jogs never touch it — the program's
  // track does not depend on where X/Y/Z sit.
  const ROTARY_STOP_DEG = 0.05;
  const ROTARY_SETTLE_MS = 4_500;   // > the gateway's 2 s debounce × 2 settled checks
  let _colRotaryAtStart: number[] | null = null;
  let _colRotaryLast: number[] | null = null;
  let _colSettleTimer: ReturnType<typeof setTimeout> | undefined;
  let _colFullTimer: ReturnType<typeof setTimeout> | undefined;   // a run's full check after its provisional one
  const collisionBusy = ref(false);
  const collisionProgress = ref(0);
  const collisionResult = ref<CollisionResult | null>(null);
  /** The request `collisionResult` is the result of — its contact tables stay
   *  while it is shown (a cancel moves `_colReqId` on, a provisional result
   *  stays while its full check runs; Codex R147 VP-I106). */
  let _colResultReq: number | null = null;
  /** The request the live partial is of (round B3). */
  let _colPartialReq: number | null = null;
  /** The running side run's progress (a fraction of its own track). */
  let _colSideProgress = 0;
  /** The check during a run as the bar and the Sim tab name it (plan 3c/3d). */
  const collisionRunCheckView = computed(() => {
    const r = collisionRun.value;
    if (!r) return null;
    const t = viewerGcode.value?.scrubTrack;
    return { phase: r.phase, fromLine: r.fromLine, path: r.path,
             fromCum: r.fromIndex != null && t ? t.cum[r.fromIndex] ?? null : null,
             provisionalShown: r.phase === "full" && collisionBusy.value && !!collisionResult.value?.range,
             ...runBeginNow(r) };
  });
  /** A run check's beginning as the bar shows it: bound, it is checked once
   *  its own side result is merged and being checked only while its side
   *  sweep runs (Codex R134 VP-I90). */
  function runBeginNow(r: { gen: number; begin: RunBeginStart; beginWhy: string | null }) {
    const st = collisionRunSideState.value?.gen === r.gen ? collisionRunSideState.value.side : null;
    const side: RunSide | null = collisionRunSide.value?.gen === r.gen ? { state: "merged" } : st;
    const begin = runBeginView(r.begin, side);
    return { begin, beginWhy: r.begin === "bound" ? (side?.state === "failed" ? side.why : null) : r.beginWhy };
  }
  // The verdict of the preview shown before the one displayed now, kept NAMED
  // while a run goes on (plan „Prüfung im Lauf“ 1c): no marks, counts or jumps
  // of the current preview — only the line that says what it was.
  const collisionPrevious = shallowRef<{ collisions: number; text: string; complete: boolean; version: number | null } | null>(null);
  // What the check on screen was computed with (step 4 plan 1c, the card
  // "Check basis"): taken when its request was built, never re-read. The
  // request in flight has its own; it becomes the shown one with the result it
  // shows — while a provisional run result stays on screen (`keepShown`), the
  // card keeps describing that result, not the full check behind it.
  const collisionContext = shallowRef<CheckContext | null>(null);
  let _colPendingCtx: CheckContext | null = null;
  /** Bumped whenever _pv takes a new check input (_colOnInputChange). */
  const _colInputsRev = ref(0);
  /** The check's basis is no longer the machine's state. The card says it for
   *  an idle check only (checkContext.checkCard): a run's basis is the run's
   *  start — the program's own G92 / M6 move the live state on purpose. */
  const collisionContextStale = computed(() => {
    // _pv takes the status in the render loop, after a status frame's own
    // reactive pass — the revision is bumped where _pv takes a check input.
    void _colInputsRev.value;
    const c = collisionContext.value;
    return !!c && (previewFailedHere.value || !sameCheckInputs(c.basis, _liveCheckBasis()));
  });
  // The exact track the current result was swept on — hit cums are only
  // meaningful against it (shallowRef: tracks hold Maps + typed arrays).
  const collisionTrack = shallowRef<ScrubTrack | null>(null);
  let _colPendingTrack: ScrubTrack | null = null;
  // The check during a run (plan „Prüfung im Lauf“ 3a/3b): bound to the payload
  // version on screen, the run and a generation. A new publication, another
  // basis revision, a reload, an abort, the run's end or a lost connection
  // discards it; idle starts the full check as before.
  let _colRunGen = 0;
  const collisionRun = shallowRef<{ version: number; runId: number; gen: number; phase: "provisional" | "full";
                                    fromIndex: number | null; fromLine: number | null; basis: CheckBasis;
                                    // the program's start-dependent beginning (Codex R133 VP-I86)
                                    begin: RunBeginStart; beginWhy: string | null;
                                    // the admission (start message): a pinned parse for this run (path
                                    // 1) or the start proof for the shown publication (path 2)
                                    path: "pinned" | "verified_start";
                                    // a finished idle main result taken over, not swept again (R504)
                                    reused?: boolean } | null>(null);
  // A run the collision check does not cover (P6-d0, Codex R464): a run in
  // progress whose start line is not a proven 0 (checkBasis.uncheckedRun, on
  // the run basis and the same status frame). A STATE of the run's identity —
  // never an event of `_startRunCheck` or of a track: the key ("run id:line")
  // changes only with the run, so a status frame re-evaluates it and a watcher
  // sees the run's entry once. While it stands no check begins (every start
  // path reads it), no earlier check's result, partial, side result or
  // contact view is shown (contactViewFor) and the bar and the Sim tab name it
  // "not checked" (collisionRunNotChecked). The program's text, the running
  // line, the tool-change and limit marks are not the check's and stay.
  const _runNotCheckedKey = computed(() => {
    const u = uncheckedRun(runBasis.value, _runInProgress(status.value?.data));
    return u ? `${u.runId}:${u.startLine ?? "?"}${u.started ? ":started" : ""}` : "";
  });
  /** What the bar and the Sim tab name: the run's start line (null = not
   *  proven) and whether it started before its check (start message). */
  const collisionRunNotChecked = computed(() => (_runNotCheckedKey.value
    ? { startLine: runBasis.value?.startLine ?? null, started: _runNotCheckedKey.value.endsWith(":started") } : null));
  /** A run the check does not cover is in progress NOW (P6-d0): the start
   *  paths' gate. */
  function _colNotChecked(): boolean {
    return _runNotCheckedKey.value !== "";
  }
  // The run check the main request in flight belongs to (its generation), and
  // whether the result on screen stays while it runs (the full after the
  // provisional — its partial findings are not shown).
  let _colReqRunGen: number | null = null;
  /** The witness requests by id (plan checks v3 §3.4): the run checks — their
   *  run generation and range start — and, under the seam
   *  (`setCollisionWitness`), the idle checks; for the witness telemetry, which
   *  may come after a newer request took the slot (the run check a publication
   *  discards is the one that ran during the next parse, Codex R185). The last
   *  few only. */
  const _colWitnessReqs = new Map<number, { kind: "idle" | "run"; gen: number | null; range: number | null }>();
  /** Every main check carries the witness (the seam; run checks always do). */
  let _colWitnessAll = false;
  /** What the phase evaluator binds (`__viewerDiag.getWitnessLog`), page clock,
   *  bounded: the issued ticks, the words and compute ends with their receipt,
   *  the model words, the results' receipt. */
  const WIT_LOG_MAX = 4000;
  const _colWitLog = {
    ticks: [] as Array<{ tick: number; at: number }>,
    words: [] as Array<{ request: number; shard: number | null; gen: number | null; instance: string; tick: number; recv: number; progress?: number }>,
    ends: [] as Array<{ request: number; shard: number | null; gen: number | null; instance: string; tick: number; recv: number }>,
    models: [] as Array<{ request: number; shard: number | null; instance: string; built: boolean; recv: number }>,
    results: [] as Array<{ request: number; recv: number }>,
  };
  function _witPush<T>(a: T[], v: T) { a.push(v); if (a.length > WIT_LOG_MAX) a.shift(); }
  /** The witness words' numbers on this page (Codex R186's causal link). */
  let _colWitnessN = 0;
  function _colNoteWitness(id: number, w: CollisionWitness) {
    const r = _colWitnessReqs.get(id);
    if (!r) return;
    // a witness check's real slice began after tick `w.tick` and has ended: say
    // it, then hand it to the WebSocket worker — every heartbeat it sends after
    // carries it (viewerPerf hb_pairs dt / dn)
    const n = ++_colWitnessN, recv = performance.now();
    _witPush(_colWitLog.words, { request: id, shard: w.shard, gen: w.gen, instance: w.instance ?? "?", tick: w.tick, recv,
                                 ...(w.progress != null ? { progress: w.progress } : {}) });
    // (`req_kind`: a field named `kind` would replace the event's own name)
    emitTelemetry("collision.sweep_witness", { id, req_kind: r.kind, run_gen: r.gen, range_from: r.range, shard: w.shard, gen: w.gen,
                                               instance: w.instance ?? null, progress: w.progress ?? null,
                                               tick: w.tick, n, rx_ms: Math.round(recv * 10) / 10 });
    noteWitnessDone(w.tick, n);
  }
  /** A shard's regular compute end (plan checks v3 §3.1). */
  function _colNoteComputeEnd(id: number, e: CollisionComputeEnd) {
    const r = _colWitnessReqs.get(id);
    if (!r) return;
    const recv = performance.now();
    _witPush(_colWitLog.ends, { request: id, shard: e.shard, gen: e.gen, instance: e.instance, tick: e.tick, recv });
    emitTelemetry("collision.sweep_compute_end", { id, req_kind: r.kind, run_gen: r.gen, shard: e.shard, gen: e.gen,
                                                   instance: e.instance, tick: e.tick, rx_ms: Math.round(recv * 10) / 10 });
  }
  /** A witness tick — viewerPerf issues one after each heartbeat answer it
   *  handled, the driver's seam on the same counter — goes to the worker while
   *  a witness check computes. */
  function _colTick(tick: number, at: number) {
    _witPush(_colWitLog.ticks, { tick, at });
    if (_colWorker && collisionBusy.value && _colWitnessReqs.has(_colReqId)) _colWorker.postMessage({ tick });
  }
  let _colKeepShown = false;
  // The main request in flight, whole: re-sent unchanged when the worker asks
  // for the bodies (needBodies) — the basis it was built from too.
  let _colPendingRun: RunSweep | undefined;
  // What the checks during runs did, in order (__viewerDiag.getRunCheckLog):
  // "start provisional <from>" / "start full", "full", "done", "stopped",
  // "discard <why>".
  const _colRunLog: string[] = [];
  // The last main request's load settings (__viewerDiag.getCollisionRequestMeta).
  // `copies` (the track columns copied for it), `transferred` (the buffers in
  // its transfer list) and `detached` (those the send took — a buffer only
  // cloned stays attached): VP188-02 N1, nothing cloned twice.
  let _colReqMeta: { maxShards: number | null; sliceMs: number | null; range: number | null;
                     copies?: number; transferred?: number; detached?: number } | null = null;
  /** The entry track's result: the overlay merged onto the base result (cums
   *  shifted by the entry length, two baselines reported). Null until both
   *  exist — a base sweep still running shows as running, not as "no result". */
  /** `r` (swept on `trk`) as it is shown: a run check's bound beginning merged
   *  onto the base's axis (plan E5/E7) once it has its result. While its side
   *  sweep runs, the base stays as it is — its beginning still dependent (one
   *  contact answers no coverage, Codex R137 VP-I93 B); what the side sweep
   *  found so far is its tables' (_colRunSideSpec). */
  function _colWithRunSide(r: CollisionResult | null, trk: ScrubTrack | null): CollisionResult | null {
    if (!r || !trk) return r;
    const rs = collisionRunSide.value;
    if (rs && rs.base === trk && collisionRun.value?.gen === rs.gen) {
      return mergeBeginningOntoBase(rs.result, r, rs.shift, trk.cum[trk.count - 1]!);
    }
    return r;
  }
  /** No base result or partial yet while the main request runs on the track a
   *  run check's beginning is bound to: the main request as it stands —
   *  nothing found so far, swept to its progress, its start-dependent
   *  beginning named — so the beginning's contact, early or final, shows
   *  before the main request's first partial (Codex R138 VP-I93: a main sweep
   *  finding nothing posts no partial until it ends). Never another track,
   *  never a coverage the main request has not reported. */
  function _colRunSideBase(): { r: CollisionResult; trk: ScrubTrack } | null {
    if (collisionResult.value || collisionPartial.value || !collisionBusy.value) return null;
    const gen = collisionRun.value?.gen;
    const rs = collisionRunSide.value, sf = collisionSideFirst.value;
    const trk = rs && rs.gen === gen ? rs.base : sf?.run && sf.run.gen === gen ? sf.base : null;
    if (!trk || _colPendingTrack !== trk) return null;
    const sd = startDependentOf(trk);
    // the pairs: the side sweep's (the same model), else at least the pair
    // in contact — never 0, which the bar reads as "nothing to check"
    const pairCount = rs && rs.gen === gen ? rs.result.pairCount : 1;
    return { trk, r: { staticContacts: [], samples: 0, coarsened: false, uncertified: null, pairCount,
                       pairsPrescreened: 0, bvhMs: 0, sweepMs: 0, truncated: { covered: collisionProgress.value, reason: "running" },
                       ...(sd ? { startDependent: sd } : {}) } };
  }
  /** The base result on display: the refined one, else the live partial. */
  function _colBaseFor(trk: ScrubTrack): CollisionResult | null {
    if (collisionResult.value && collisionTrack.value === trk) return _colWithRunSide(collisionResult.value, trk);
    if (collisionPartial.value && collisionPartialTrack.value === trk) return _colWithRunSide(collisionPartial.value, trk);
    const s = _colRunSideBase();
    return s && s.trk === trk ? _colWithRunSide(s.r, trk) : null;
  }
  /** What the bar and the code panel show (Codex R137 VP-I93 A): the result
   *  and the partial with a run check's beginning in them — the bar took the
   *  bare ones, and the beginning's findings, early or final, never reached
   *  the list, the marks or the verdict. Before the main request's first
   *  partial, the beginning on the main request as it stands (R138). */
  const collisionResultShown = computed(() => _colWithRunSide(collisionResult.value, collisionTrack.value));
  const collisionPartialShown = computed(() => {
    if (collisionPartial.value) return _colWithRunSide(collisionPartial.value, collisionPartialTrack.value);
    const s = _colRunSideBase();
    return s ? _colWithRunSide(s.r, s.trk) : null;
  });
  const collisionPartialTrackShown = computed(() => collisionPartial.value ? collisionPartialTrack.value : _colRunSideBase()?.trk ?? null);

  // ─── The contact view (step 4 package 2, round B3) ──────────────────────
  // Every view of the check — the Sim tab's list and words, the timeline's
  // marks and bands, the tint, the code panel's marks — reads ONE contact view
  // built from the tables of exactly the requests behind what is shown
  // (viewer/shownContacts.ts): the result on screen, else the live partial's
  // request; a run check's bound beginning beside it on the base axis; on the
  // simulation's entry track the base shifted by the entry move and the entry
  // side run's own. The tables change per slice; the view is rebuilt at the
  // partial cadence, at once for a request's first touch and for a result.
  const CONTACTS_VIEW_MS = 500;
  const contactsVersion = ref(0);
  /** What the bar shows, published with the views (plan 3.6); null before the first. */
  const colShown = shallowRef<ColShown | null>(null);
  // The program header of the shown check's OWN publication (P6-e, Codex R461
  // MT461-01): its proven text may arrive after the check took its context —
  // the arrival adds the header to that context's card, never a sweep; a text
  // of another publication adds nothing. Kept for the shown and asked-for
  // contexts only (checkContext.nextHeaderCache); registered below colShown
  // (a watch reads its sources at once).
  const _headerCache = shallowRef<HeaderCache>(new Map());
  watch([collisionContext, colShown, gcodeShownText], () => {
    _headerCache.value = nextHeaderCache(_headerCache.value,
      [collisionContext.value, _colPendingCtx, colShown.value?.context], gcodeShownText.value);
  }, { immediate: true });
  const collisionHeader = computed(() => headerOf(_headerCache.value, colShown.value?.context ?? null));
  /** The bar's timeline columns (its marks and bands are built at them). */
  let _colTimelineCols = 1024;
  let _contactsTimer: ReturnType<typeof setTimeout> | undefined;
  /** A pass now (its first slice in this task: a small table publishes at
   *  once) or, for progress and plain deltas, at the cadence the last pass
   *  allows — a table the size of a real program's publishes at once, only a
   *  budget-size one waits. */
  function _colKick(urgent: boolean) {
    const hold = Math.min(CONTACTS_VIEW_MS, 10 * _contacts.lastPassMs);
    if (urgent || hold < 1) { clearTimeout(_contactsTimer); _contactsTimer = undefined; _contacts.kick(true); return; }
    if (_contactsTimer === undefined) _contactsTimer = setTimeout(() => { _contactsTimer = undefined; _contacts.kick(true); }, hold);
  }
  /** What the bar shows now, as the next publication will carry it. */
  function _colStage(): ColShown {
    return { busy: collisionBusy.value, progress: collisionProgress.value, result: collisionResultShown.value, track: collisionTrack.value,
             stopped: collisionStopped.value, resumable: collisionResumable.value, partial: collisionPartialShown.value,
             partialTrack: collisionPartialTrackShown.value, entryResult: collisionEntryResult.value, previous: collisionPrevious.value,
             context: collisionContext.value, contextStale: collisionContextStale.value, runCheck: collisionRunCheckView.value };
  }
  // Something the bar shows changed outside a pass (a new request, a cancel, a
  // program change): the next pass publishes it. While a pass takes and builds,
  // its publication stages the state then (and begins its build anew when what
  // is shown changed under it) — a pass's own effects never mark it again.
  function _colOnStageChange(now: ColShown) {
    if (_contacts.running && _contacts.phase <= 2) return;
    const was = _contacts.shown;
    if (was && (Object.keys(now) as Array<keyof ColShown>).every(k => now[k] === was[k])) return;
    _contacts.markDirty();
    _colKick(true);
  }
  // (watched below collisionEntryResult — a watch reads its source at once, and
  // a computed declared after it is in its temporal dead zone: the first run
  // threw, tracked only the inputs read before, and logged a ReferenceError at
  // every load since Form 1)
  /** The bar's timeline width in columns: its marks and bands are built at it. */
  function onTimelineColumns(n: number) {
    if (n === _colTimelineCols) return;
    _colTimelineCols = n;
    _contacts.markDirty();
    _colKick(false);
  }
  /** A request moved on or a side run was replaced (Codex R148 VP-I106): what
   *  no one owns goes now — its tables, its queued messages, its tickets. */
  function _colReleaseContacts() {
    _contacts.release();
    _colKick(true);
  }
  function _intervalRows(id: number): number {
    return _contacts.tablesOf(id)?.work?.stores.reduce((n, st) => n + st.intervals.rows, 0) ?? 0;
  }
  function _sliceEnd(t: ScrubTrack): number { return t.count ? t.cum[t.count - 1]! : 0; }
  // The DISPLAY lines of a track (plan 1.3/4.2, C3): a call line for a called
  // file's moves, none for an untrusted point without one — never the raw line.
  // The trust is the payload's (a track's own per-point trust wins).
  const _lineAtCache = new WeakMap<ScrubTrack, { trusted: boolean; f: LineAt }>();
  const _lineRunsCache = new WeakMap<ScrubTrack, { trusted: boolean; r: LineRuns }>();
  const _linesTrusted = () => !viewerGcode.value?.lines_untrusted;
  function _lineAtOf(t: ScrubTrack): LineAt {
    const trusted = _linesTrusted();
    let c = _lineAtCache.get(t);
    if (!c || c.trusted !== trusted) _lineAtCache.set(t, c = { trusted, f: displayLineAt(t, trusted) });
    return c.f;
  }
  function _lineRunsOf(t: ScrubTrack): LineRuns {
    const trusted = _linesTrusted();
    let c = _lineRunsCache.get(t);
    if (!c || c.trusted !== trusted) _lineRunsCache.set(t, c = { trusted, r: displayLineRuns(t, trusted) });
    return c.r;
  }
  /** The base request shown on `trk`: the result on screen, else the live
   *  partial's, else the request in flight a run check's beginning stands on. */
  function _colBaseSpec(trk: ScrubTrack): ShownSource | null {
    const end = _sliceEnd(trk);
    if (collisionResult.value && collisionTrack.value === trk) {
      const r = collisionResult.value;
      return _colResultReq === null ? null : { id: _colResultReq, map: null, coverage: end * (r.truncated ? r.truncated.covered : 1), ownEnd: end };
    }
    if (collisionPartial.value && collisionPartialTrack.value === trk) {
      return _colPartialReq === null ? null : { id: _colPartialReq, map: null, coverage: end * collisionProgress.value, ownEnd: end, running: true };
    }
    const s = _colRunSideBase();
    return s && s.trk === trk ? { id: _colReqId, map: null, coverage: end * collisionProgress.value, ownEnd: end, running: true } : null;
  }
  /** How far a side result swept its own track: all of it, else what its
   *  `truncated` names (a stop, its budget) — an answer is not a whole check
   *  (Codex R149 VP-I109). */
  function _sideCovered(r: CollisionResult): number { return r.truncated ? r.truncated.covered : 1; }
  /** A run check's bound beginning on the base `trk` (plan 3.3): its result,
   *  or while it runs the side run whose first contact is shown. The map folds
   *  the beginning onto the base's 0, so its OWN coverage goes in beside the
   *  shown one (Codex R149 VP-I108: a shown 0 read as the whole beginning). */
  function _colRunSideSpec(trk: ScrubTrack): ShownSource | null {
    const gen = collisionRun.value?.gen;
    const rs = collisionRunSide.value;
    if (rs && rs.base === trk && gen === rs.gen) {
      const own = _sideCovered(rs.result) * rs.sliceEnd;
      return { id: rs.id, map: { kind: "minus", shift: rs.shift }, coverage: Math.max(0, own - rs.shift), ownCoverage: own, ownEnd: rs.sliceEnd,
               entry: true, entryEnd: rs.bound.cum[1], sweptToEnd: !rs.result.truncated, track: rs.bound, linesTrusted: _linesTrusted() };
    }
    const sf = collisionSideFirst.value;
    if (sf?.run && sf.base === trk && gen === sf.run.gen) {
      const own = _colSideProgress * sf.sliceEnd;
      return { id: sf.id, map: { kind: "minus", shift: sf.shift }, coverage: Math.max(0, own - sf.shift), ownCoverage: own, ownEnd: sf.sliceEnd,
               entry: true, entryEnd: sf.entry.cum[1], sweptToEnd: false, running: true, track: sf.entry, linesTrusted: _linesTrusted() };
    }
    return null;
  }
  /** What `trk` shows: the base request (with a run check's beginning), else
   *  the simulation's entry track — the base shifted by the entry move, the
   *  entry side run's own tables beside it. Null: nothing shown on it. */
  function _colViewSpec(trk: ScrubTrack): ShownSpec | null {
    const base = _colBaseSpec(trk);
    if (base) return { base, side: _colRunSideSpec(trk), axisEnd: _sliceEnd(trk) };
    const e = collisionEntry.value, sf = collisionSideFirst.value;
    const ent = e ? { id: e.id, track: e.track, base: e.base, shift: e.shift, sliceEnd: e.sliceEnd, covered: _sideCovered(e.result), whole: !e.result.truncated }
      : sf && !sf.run ? { id: sf.id, track: sf.entry, base: sf.base, shift: sf.shift, sliceEnd: sf.sliceEnd, covered: _colSideProgress, whole: false } : null;
    if (!ent || ent.track !== trk) return null;
    const b = _colBaseSpec(ent.base);
    if (!b) return null;   // no entry overlay without its base (collisionEntryResult)
    return { base: { ...b, map: { kind: "plus", shift: ent.shift }, coverage: b.coverage + ent.shift },
             side: { id: ent.id, map: null, coverage: ent.covered * ent.sliceEnd, ownEnd: ent.sliceEnd, entry: true,
                     entryEnd: ent.track.cum[1], sweptToEnd: ent.whole, ...(e ? {} : { running: true }) },
             axisEnd: _sliceEnd(trk) };
  }
  /** The published contact view of `trk` (null: nothing), and the track's line
   *  at a position — what the last publication showed on it; a track shown
   *  anew is built by the pass its change starts. Reactive inside a computed
   *  through the publication's version. */
  function contactViewFor(trk: ScrubTrack | null): ShownContacts | null {
    // a run the check does not cover shows no check's contacts — no list, mark,
    // band, tint or code mark (P6-d0, Codex R464)
    if (!trk || trk.count < 1 || _colNotChecked()) return null;
    void contactsVersion.value;
    return _contacts.viewOf(trk);
  }
  // a publication: the code panel's marks and the tint follow — the one place
  // they change with a message (a worker message's effects are published with
  // its tables, plan 3.6)
  watch(contactsVersion, () => { _colEmitMarks(); _colRetint(); });
  // What is shown changed: the tables no one reads any more go at once — not
  // with the next message, which may never come (a replaced entry result after
  // the main request ended; Codex R147 VP-I106).
  watch([collisionResult, collisionEntry, collisionRunSide, collisionSideFirst], () => _colReleaseContacts());
  /** The code panel's marks of what is shown: a query per visible line (plan
   *  4.2), a new function per change. */
  function _colEmitMarks() {
    const sh = colShown.value;
    const trk = sh?.result ? sh.track : sh?.partialTrack ?? null;
    const sv = contactViewFor(trk);
    if (!sv || !trk) { emit("collision-lines", null); return; }
    const runs = _lineRunsOf(trk);
    // the code panel may draw between a publication and its new function: a
    // view that ended marks nothing — the new function follows in that flush
    emit("collision-lines", (line: number) => (sv.view.retired ? null : lineMark(sv.view, line, runsOf(runs, line), sv.lineAt)));
  }
  /** A side sweep's result while it runs: nothing known of it but its tables
   *  (C2) — the entry overlay is said still checking. */
  const SIDE_RUNNING: CollisionResult = { staticContacts: [], samples: 0, coarsened: false, uncertified: null, pairCount: 1,
                                          pairsPrescreened: 0, bvhMs: 0, sweepMs: 0, truncated: null };
  const collisionEntryResult = computed<{ track: ScrubTrack; result: CollisionResult; checking?: boolean } | null>(() => {
    // the entry move's result, or — while its side sweep runs, once it found a
    // contact (Codex R136 VP-I93) — its tables, said still checking
    const sf = collisionSideFirst.value;
    const e = collisionEntry.value
      ?? (sf && !sf.run ? { track: sf.entry, base: sf.base, shift: sf.shift, result: SIDE_RUNNING } : null);
    const b = e ? _colBaseFor(e.base) : null;
    if (!e || !b) return null;
    return { track: e.track, result: mergeEntryResult(e.result, b, e.shift, e.base.cum[e.base.count - 1]!),
             ...(e !== collisionEntry.value ? { checking: true } : {}) };
  });
  // what the bar shows, watched once every input of it is declared (_colStage)
  watch(() => _colStage(), _colOnStageChange);

  /** The verdict of a preview no longer shown, kept named (plan „Prüfung im
   *  Lauf“ 1c): its marks' number and their kinds in words (step 4 plan 1a),
   *  counted from its published view's index (plan 4.4). Without its view
   *  (its tables gone) there is nothing to name — said, never guessed. */
  function _colPreviousOf(prev: CollisionResult, version: number | null) {
    const sv = contactViewFor(collisionTrack.value);
    if (sv) return { collisions: sv.view.n, text: wordsOfCounts(sv.derived?.counts ?? viewCounts(sv.view)).text, complete: !prev.truncated, version };
    console.warn("[contacts] the earlier preview's verdict is not named — its contact view is gone");
    return null;
  }

  // The check's per-shard words and the clock exchange per worker instance
  // (plan guided v3 §3, v4 §2 — viewer/collisionProgress.ts): passive, always
  // on while a collision worker exists; never created for a measurement.
  const _colProgress = new CollisionProgressTelemetry({
    now: () => performance.timeOrigin + performance.now(),
    emit: (kind, fields) => emitTelemetry(kind, fields),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
  });
  let _colClkTimer: ReturnType<typeof setInterval> | undefined;
  function _colClkExchange(w: Worker) {
    if (_colWorker !== w) return;
    try { w.postMessage({ clk: _colProgress.beginExchange() }); } catch { /* a worker mid-teardown: no exchange */ }
  }
  /** The worker is gone (or replaced): its relations and words go with it. */
  function _colProgressEnd() {
    clearInterval(_colClkTimer);
    _colClkTimer = undefined;
    _colProgress.reset();
  }

  function _colGetWorker(): Worker {
    if (!_colWorker) {
      const w = createOwnedCollisionWorker();
      _colWorker = w;
      _colModelSent = null;   // a fresh worker holds no model
      _colProgressEnd();      // a new worker: its instances start afresh
      _colClkExchange(w);
      _colClkTimer = setInterval(() => _colClkExchange(w), CLK_EVERY_MS);
      _colWorker.onmessage = (ev: MessageEvent) => {
        // a terminated worker's late word (the simulation switched off) is no one's
        if (_colWorker !== w) return;
        const m = ev.data as ColMessage;
        // the instances' own words, the expected set and the clock answers
        // (plan guided v3 §3, v4 §2): telemetry only, before anything else
        if (m.word) { _colProgress.noteWord(m.id, m.word); return; }
        if (m.expect) { _colProgress.noteExpect(m.id, m.expect); return; }
        if (m.clkReply) { _colProgress.noteClkReply(m.clkReply); return; }
        // a witness check's slices, whatever became of its request (Codex R185)
        if (m.witness) { _colNoteWitness(m.id, m.witness); return; }
        // its shards' regular compute ends (plan checks v3 §3.1)
        if (m.computeEnd) { _colNoteComputeEnd(m.id, m.computeEnd); return; }
        // a worker instance's word for the join (P2b-1), named by its shard
        if (m.model) { _colNoteModel(m.id, m.model, m.shard ?? null); return; }
        if (m.result && !m.stopped && _colWitnessReqs.has(m.id)) _witPush(_colWitLog.results, { request: m.id, recv: performance.now() });
        const mine = m.id === _colReqId || (!!_colSide && m.id === _colSide.id);
        // a superseded request's (its cancel went out), the bodies again, our
        // own cancel: at once — everything else of a request's path goes
        // through the publisher, its effects taken in order with its tables
        // (plan 3.6: what the bar shows never runs ahead of them)
        if (!mine || m.needBodies || m.cancelled) { _colOnMessage(m); return; }
        let first = false;
        if (m.contacts) {
          // a request's first touch shows at once (plan 1b, 4.5): the delta
          // that brings its first interval — a side run's sets its contact
          // shown (collisionSideFirst) when the pass takes it
          first = _intervalRows(m.id) === 0 && m.contacts.some(d => d.intervals.count > 0);
          if (first) m.firstTouch = true;
          _contactsLog.messages++;
          _contactsLog.maxDeltaRows = Math.max(_contactsLog.maxDeltaRows,
            m.contacts.reduce((n, d) => n + d.episodes.count + d.intervals.count + d.gaps.count, 0));
        }
        _contacts.receive(m as PublisherMessage);
        _colKick(!!(m.result || m.stopped || m.error || m.heldCoverage) || first);
      };
      // A worker-level failure (module load, OOM, uncaught throw) never
      // replies — without this the busy flag stayed set and the Check chip
      // read 0% until a program change (the part-frame worker already had it).
      _colWorker.onerror = (ev: ErrorEvent) => {
        if (_colWorker !== w) return;
        _colWorker = null;
        _colModelSent = null;
        w.terminate(); // includes every page-owned shard; the next check gets a fresh owner
        _colProgressEnd();
        console.error("[collision] worker error:", ev.message);
        emitTelemetry("collision.sweep_failed", { msg: `worker error: ${ev.message}` });
        // its request ends with it: words of it taken before the failure and
        // still queued (a picture, a park reply) would show a check no worker
        // holds and offer to continue it (Codex R905 MT-I430)
        _colReqId++;
        _colFail();
        _colReleaseContacts();
      };
    }
    return _colWorker;
  }
  /** A message of the collision worker — `firstTouch` set here: it brings
   *  the request's first touch interval. */
  type ColMessage = { id: number; witness?: CollisionWitness; computeEnd?: CollisionComputeEnd; model?: ModelUse; shard?: number | null;
                      word?: ShardWord; expect?: ShardExpect; clkReply?: ClkReply;
                      costs?: ShardCost[]; progress?: number; partial?: CollisionResult; firstTouch?: boolean; error?: string; result?: CollisionResult;
                      needBodies?: boolean; cancelled?: boolean; stopped?: boolean; contacts?: StoreDelta[]; contactPairs?: Array<[string, string]>;
                      heldCoverage?: { generation: number; covered: number[] } };

  /** A worker message's effects on the live state — for a request's path when
   *  a pass takes it (its deltas are in the tables then), at once otherwise. */
  function _colOnMessage(m: ColMessage) {
        if (m.heldCoverage && m.progress == null && !m.result) return;   // tables only
        const deltaAlone = !!m.contacts && m.progress == null && !m.result && !m.stopped && !m.error;
        if (deltaAlone && !m.firstTouch) return;   // a delta alone
        if (_colSide && m.id === _colSide.id) { _colOnSideMessage(m); return; }
        if (deltaAlone) return;   // the main request's first touch: its tables show it (the pass that took it)
        if (m.id !== _colReqId) return;  // superseded
        if (m.cancelled) return;         // our own cancel, acknowledged
        if (m.needBodies) {
          // The worker holds no model for the key we assumed it had: re-send
          // the bodies once. A second ask in a row is a bug, not a retry.
          if (_colNeedBodiesRetried) {
            console.error("[collision] worker asked for bodies twice — sweep not run");
            emitTelemetry("collision.sweep_failed", { msg: "worker asked for bodies twice" });
            _colFail();
            return;
          }
          _colNeedBodiesRetried = true;
          _colModelSent = null;
          collisionBusy.value = false;   // runCollisionCheck early-returns on busy
          // the same request again — its basis, its range, its run and whether
          // the result on screen stays (Codex R116 VP-I70: it went out as a
          // whole-track check of no run, and the run check stuck "provisional")
          // — a repair of the job this page OWNS: it passes a closed start
          // admission (plan checks v3 §2.3), bound to the logical job, its
          // track and its basis
          runCollisionCheck(_colPendingTrack ?? undefined, _colPendingRun,
                            { repairOf: _colJobOfReq.get(m.id) ?? 0, track: _colPendingTrack, basis: _colPendingRun?.basis ?? null });
          return;
        }
        if (m.progress != null && !m.result) {
          collisionProgress.value = m.progress;
          // the running sweep's metadata (C2): its view's spec from now on —
          // never over a provisional result kept on screen (`_colKeepShown`)
          if (m.partial && !_colKeepShown) {
            _colPartialReq = m.id;
            collisionPartial.value = m.partial;
            collisionPartialTrack.value = _colPendingTrack;
          }
          return;
        }
        if (m.stopped) {
          if (collisionRun.value) _colRunLog.push("stopped");
          // Parked (a rotary jog): the sweep-so-far is the result on display,
          // and the worker still holds the generator.
          collisionBusy.value = false;
          _colStopPending = false;
          _colResultReq = m.id;
          collisionResult.value = m.result!;
          collisionContext.value = _colPendingCtx;
          collisionTrack.value = _colPendingTrack;
          collisionPartial.value = null;
          collisionResumable.value = true;
          collisionStopped.value = { covered: m.result!.truncated?.covered ?? 0, reason: "motion" };
          emitTelemetry("collision.sweep_stopped", {
            id: m.id, run_gen: _colReqRunGen,
            reason: "motion", covered: m.result!.truncated?.covered ?? 0, intervals: _intervalRows(m.id),
            ms: Math.round(performance.now() - _colStartedAt),
          });
          return;
        }
        collisionBusy.value = false;
        _colStopPending = false;
        collisionPartial.value = null;
        if (m.error) {
          console.error("[collision] sweep failed:", m.error);
          emitTelemetry("collision.sweep_failed", { id: m.id, run_gen: _colReqRunGen, msg: m.error });
          collisionResult.value = null;
          collisionTrack.value = null;
          return;
        }
        const result = m.result!;
        const run0 = collisionRun.value;
        _colResultReq = m.id;
        collisionResult.value = result;
        collisionContext.value = _colPendingCtx;
        collisionTrack.value = _colPendingTrack;
        collisionResumable.value = false;
        collisionStopped.value = null;
        _colNeedBodiesRetried = false;
        // Off-thread but not free: a sweep is a busy worker for its whole
        // duration — the viewer perf probe's `sweep_busy` context field says
        // whether one overlapped a slow window; this row says how long it ran.
        emitTelemetry("collision.sweep_done", {
          // the request and the run check (its generation, null outside a run)
          // it computed for: the browser-PC report binds a run check's ACTIVE
          // interval, start to end, to a parse by them (Codex R183 VP183-01)
          id: m.id, run_gen: _colReqRunGen,
          ms: Math.round(performance.now() - _colStartedAt),
          bvh_ms: Math.round(result.bvhMs), sweep_ms: Math.round(result.sweepMs),
          // P2b-1: the models built so far by the worker instance(s) of this sweep
          model_builds: result.modelBuilds ?? null,
          model_gen: _colReqModelGen.get(m.id) ?? null, shards: result.shards ?? 1,
          tool_variant_ms: _colReqVariantMs.get(m.id) ?? null,
          // each shard's costs on its OWN clock (plan checks v3 §3.3): compute,
          // inter-slice gaps, compute end → final post — never subtracted from
          // a page time
          shard_costs: (m.costs ?? []).map(c => ({ shard: c.shard, instance: c.instance, gen: c.gen,
            sweep_ms: c.sweepMs, gap_ms: c.gapMs, final_ms: c.finalMs })),
          samples: result.samples, coarsened: result.coarsened,
          uncertified: result.uncertified != null,
          truncated: result.truncated?.reason ?? null,
          covered: result.truncated?.covered ?? 1,
          intervals: _intervalRows(m.id), pairs: result.pairCount, pairs_prescreened: result.pairsPrescreened,
          points: _colPendingTrack?.count ?? null,
        });
        _colKeepShown = false;
        if (run0 && _colReqRunGen === run0.gen && run0.phase === "full") _colRunLog.push("done");
        // The provisional check is on screen; the full one follows on the same
        // basis and replaces it when it is done (plan 3b: no seam).
        const run = collisionRun.value;
        if (run && _colReqRunGen === run.gen && run.phase === "provisional") {
          _colRunLog.push("full");
          collisionRun.value = { ...run, phase: "full" };
          const t = collisionTrack.value, job = _colJob;
          _colFullTimer = setTimeout(() => {
            if (collisionRun.value?.gen !== run.gen || !t) return;
            // the full phase of the SAME admitted run check (plan 3b: one job,
            // its basis fixed at the run's start) — continued through a closed
            // start admission like a repair (a deviation named in the decision
            // record: plan checks v3 §2.3 names only the needBodies repairs)
            runCollisionCheck(t, { basis: run.basis, gen: run.gen, keepShown: true }, { repairOf: job, track: t, basis: run.basis });
          }, 0);
        }
  }

  // Reset every sweep state the busy flag guards — the one place a failed
  // sweep unwinds to, so no failure path can leave `collisionBusy` pinned
  // (runCollisionCheck early-returns on it, and every auto-run goes through
  // runCollisionCheck).
  function _colFail() {
    _colJob = 0;
    collisionBusy.value = false;
    _colStopPending = false;
    collisionProgress.value = 0;
    collisionResult.value = null;
    collisionTrack.value = null;
    collisionPartial.value = null;
    collisionResumable.value = false;
    collisionStopped.value = null;
    _colDropEntry();
    emit("collision-lines", null);
  }

  function cancelCollisionCheck() {
    // The sweep is synchronous inside the worker — a cancel message would sit
    // unread until it finished. Terminate + lazy recreate is the honest cancel.
    if (collisionBusy.value) {
      emitTelemetry("collision.sweep_cancelled", {
        id: _colReqId, run_gen: _colReqRunGen,
        ran_ms: Math.round(performance.now() - _colStartedAt), progress: collisionProgress.value,
      });
    }
    // The worker drives the sweep in slices (sweepPump) and reads a cancel
    // between them: no terminate, so the resident BVH model survives for the
    // next sweep (it used to be terminated + recreated + rebuilt per cancel).
    if (_colWorker && (collisionBusy.value || collisionResumable.value)) _colWorker.postMessage({ cancel: _colReqId });
    _colReqId++;
    _colJob = 0;   // the job is no one's: a late needBodies repairs nothing
    _colReleaseContacts();
    collisionBusy.value = false;
    _colStopPending = false;
    collisionProgress.value = 0;
    collisionPartial.value = null;
    collisionResumable.value = false;
    collisionStopped.value = null;
    clearTimeout(_colSettleTimer);
  }

  /** Park the running sweep at its next checkpoint (a rotary jog — its track
   *  is about to be re-parsed); the worker keeps it resident. The iterator
   *  yields on time (8 ms) and the refinement is memoized, so the park reply
   *  is bounded (2026-09-12: it used to be seconds away). */
  function stopCollisionCheck() {
    if (!_colWorker || !collisionBusy.value || _colStopPending) return;
    _colStopPending = true;
    _colWorker.postMessage({ stop: _colReqId });
  }

  /** Resume the parked sweep where it stopped. */
  function continueCollisionCheck() {
    if (!simulationOn.value || _colNotChecked() || !_colWorker || collisionBusy.value || !collisionResumable.value) return;
    // a parked check continues only on a fresh status (plan checks v3 §2.2):
    // hidden, it stays parked — part of the park
    if (!_colStartAdmitted("continue")) return;
    collisionBusy.value = true;
    collisionResumable.value = false;
    collisionStopped.value = null;
    _colStartedAt = performance.now();
    _colRotaryAtStart = _rotaryNow();
    _colWorker.postMessage({ continue: _colReqId });
    _colApplyDiagHold();
  }

  function _rotaryNow(): number[] | null {
    const a = vst.value?.rotary_abc;
    return Array.isArray(a) ? a.slice() : null;
  }

  /** Sim entry (2026-09-12). The entry-extended track differs from the base
   *  by ONE segment (live position → first point). With a complete base
   *  result on hand, only that segment is swept and merged; with the machine
   *  already at the first point (identical track) nothing runs at all. A base
   *  sweep still running or parked falls back to the full entry-track sweep
   *  (the worker holds one sweep). */
  function runEntryCheck(entry: ScrubTrack, base: ScrubTrack | null) {
    if (!simulationOn.value) return;
    if (!_colStartAdmitted("entry")) { _colEntryOwed = { entry, base }; return; }
    _colEntryOwed = null;
    if (_colNotChecked()) return;
    // The program's own sweep is never cancelled for a sim entry; the entry
    // segment runs BESIDE it as a side sweep (viewer/sweepEntry.ts).
    const plan = planEntryCheck({
      entry, base,
      mainTrack: collisionTrack.value, hasMainResult: !!collisionResult.value,
      mainBusy: collisionBusy.value, mainResumable: collisionResumable.value,
      pendingTrack: _colPendingTrack,
      overlayTrack: collisionEntry.value?.track ?? null, sideTrack: _colSide?.entry ?? null,
    });
    if (!base) return;
    if (plan.runBase) { cancelCollisionCheck(); runCollisionCheck(base); }
    // The side sweep covers the entry move AND the program's start-dependent
    // beginning bound to this start (parity-ef plan E7): the base draws and
    // checks nothing before its point K, so the overlay shifts the base result
    // by the time to K.
    const K = base?.depEnd ?? 0;
    const end = Math.min(K + 1, entry.count - 1);
    if (plan.runSide && entry.count >= 2) _colPostSide(sliceTrack(entry, 0, end + 1), entry, base, entry.cum[end]!);
  }

  /** Drop the entry overlay (and a side sweep in flight): a touch-off, a new
   *  program or a failure makes it stale; ScrubBar re-asks on the next entry. */
  function _colDropEntry() {
    _colCancelSide("it was cancelled");
    collisionEntry.value = null;
  }
  /** Cancel the side sweep in flight: its cancel reply no longer reaches it
   *  (the router knows only the current side), so a run check's beginning is
   *  said not checked here (Codex R134 VP-I90). */
  function _colCancelSide(why: string) {
    if (!_colSide) return;
    if (_colWorker) _colWorker.postMessage({ cancel: _colSide.id });
    if (_colSide.run) _colRunSideFailed(_colSide.run.gen, why);
    _colSide = null; collisionSideFirst.value = null;
    _colReleaseContacts();
  }

  /** ScrubBar's own input edge while simulating (WCS rows it re-adds): nothing
   *  is current — the base result, the overlay, the marks. */
  function _colInvalidate() {
    cancelCollisionCheck();
    collisionResult.value = null;
    collisionTrack.value = null;
    _colDropEntry();
    emit("collision-lines", null);
    _updateClashTint(null, null);
  }

  function _colOnSideMessage(m: { id: number; progress?: number; firstTouch?: boolean; error?: string; result?: CollisionResult; needBodies?: boolean; cancelled?: boolean }) {
    const side = _colSide!;
    if (m.progress != null) _colSideProgress = m.progress;
    // its first touch interval, before its result (Codex R136 VP-I93): its
    // tables are shown from now on
    if (m.firstTouch && collisionSideFirst.value?.id !== side.id) {
      collisionSideFirst.value = { id: side.id, entry: side.entry, base: side.base, shift: side.shift, sliceEnd: _sliceEnd(side.slice),
                                   ...(side.run ? { run: { gen: side.run.gen } } : {}) };
    }
    if (m.firstTouch && m.progress == null && !m.result) return;
    if (m.progress != null && !m.result) return;
    if (m.cancelled) {
      _colSide = null; collisionSideFirst.value = null;
      if (side.run) _colRunSideFailed(side.run.gen, "it was cancelled");
      return;
    }
    if (m.needBodies) {
      if (side.retried) {
        console.error("[collision] worker asked for bodies twice — entry sweep not run");
        emitTelemetry("collision.entry_failed", { msg: "worker asked for bodies twice" });
        _colSide = null; collisionSideFirst.value = null;
        if (side.run) _colRunSideFailed(side.run.gen, "the machine model did not reach the check");
        return;
      }
      _colModelSent = null;
      // a repair of the side job this page owns (plan checks v3 §2.3)
      _colPostSide(side.slice, side.entry, side.base, side.shift, true, side.run, { repairOf: side.id });
      return;
    }
    _colSide = null; collisionSideFirst.value = null;
    if (m.error) {
      console.error("[collision] entry sweep failed:", m.error);
      emitTelemetry("collision.entry_failed", { msg: m.error });
      if (side.run) _colRunSideFailed(side.run.gen, "the check failed");
      return;
    }
    const result = m.result!;
    if (side.run) {
      // a run check's bound beginning: kept only for the run check that asked
      if (collisionRun.value?.gen === side.run.gen) {
        collisionRunSide.value = { id: side.id, gen: side.run.gen, base: side.base, bound: side.entry, result, shift: side.shift, sliceEnd: _sliceEnd(side.slice) };
        collisionRunSideState.value = null;
        _colRunLog.push("beginning");
      }
      return;
    }
    collisionEntry.value = { id: side.id, track: side.entry, base: side.base, result, shift: side.shift, sliceEnd: _sliceEnd(side.slice) };
    emitTelemetry("collision.entry_done", {
      id: side.id, model_gen: _colReqModelGen.get(side.id) ?? null,
      ms: Math.round(performance.now() - side.startedAt), intervals: _intervalRows(side.id),
      static: result.staticContacts.length, samples: result.samples,
    });

  }

  /** Re-apply the clash tint at the current scrub position after a result
   *  lands (the pose watcher only runs on scrub moves). */
  function _colRetint() {
    _updateClashTint(deps._scrubLineNo, deps._scrubCum);
  }

  // A rotary jog parks the running sweep (its track is about to be re-parsed);
  // once the pose has held still and no re-parse is in flight, it resumes.
  // A re-parse that does land drops the parked sweep and starts a fresh one
  // (the viewerGcode watcher). Keyed on VALUES: full status frames re-send an
  // unchanged pose as a new array.
  watch(() => vst.value?.rotary_abc as number[] | null | undefined, (abc) => {
    if (!Array.isArray(abc)) return;
    const changed = !_colRotaryLast || abc.some((v, i) => Math.abs(v - (_colRotaryLast![i] ?? v)) > ROTARY_STOP_DEG);
    _colRotaryLast = abc.slice();
    if (!changed) return;
    // (a run turns its rotaries itself: its check is not parked — plan 4)
    if (collisionBusy.value && _colRotaryAtStart && !_runInProgress(status.value?.data)
        && abc.some((v, i) => Math.abs(v - (_colRotaryAtStart![i] ?? v)) > ROTARY_STOP_DEG)) {
      stopCollisionCheck();
    }
    clearTimeout(_colSettleTimer);
    _colSettleTimer = setTimeout(_colOnRotarySettled, ROTARY_SETTLE_MS);
  });
  function _colOnRotarySettled() {
    _debounceFired.settle++;
    if (collisionStopped.value?.reason !== "motion" || !collisionResumable.value || collisionBusy.value) return;
    if (previewRefresh.value) return;   // its payload drops this sweep and starts a fresh one
    continueCollisionCheck();
  }

  // The check runs THROUGH (operator 2026-11-26, plan checks v1–v3, Codex
  // R514–R516): no camera, hidden-tab, decode or re-parse pause — a check once
  // admitted computes while the view turns, a dialog is open, a payload decodes,
  // the gateway re-parses or the tab is hidden. Only the rotary park stops it (a
  // pose change, not a compute pause). The ONE hold left is the test seam's
  // (`__viewerDiag.setSweepHold`, why "diag"): set only there, re-applied at a
  // post and a continue (the specs set it before the check starts).
  let _diagHold = false;
  // Every hold the viewer asked for, in order (__viewerDiag.getCollisionHoldLog):
  // only the seam's "diag on" / "diag off" can appear.
  const _colHoldLog: string[] = [];
  // Main checks started (__viewerDiag.getCollisionActivity — the E1 guards).
  let _colStarts = 0;
  function _colSetPaused(on: boolean) {
    const why: PauseWhy = "diag";
    _colHoldLog.push(`${why} ${on ? "on" : "off"}`);
    if (_colHoldLog.length > 50) _colHoldLog.shift();
    // a parked check holds too: a continue under the hold computes nothing (R197)
    if (!_colWorker || (!collisionBusy.value && !collisionResumable.value)) return;
    _colWorker.postMessage(on ? { pause: _colReqId, why } : { resume: _colReqId, why });
  }
  function _colApplyDiagHold() {
    if (_diagHold) _colSetPaused(true);
  }

  // Identity of the collision model the worker keeps resident: the loaded
  // parts (id, file, group, placement, stock flag), the unit scale and the
  // tool body dims. Bodies are re-sent only when it changes.
  /** The collision model's key — every model-building input, never the live
   *  tool's dims (P2b-1, viewer/collisionModelKey.ts). */
  function _colModelKey(init: ViewerInit, _basis: CheckBasis): string {
    const parts = (init.parts ?? [])
      .filter(p => partCollides(p) && !!getCachedGeometry(p.id))
      .map(p => ({ id: p.id, file: p.file, collision: p.collision ?? null, group: p.group ?? "root", translate: p.translate ?? null,
                   rotate: (p as any).rotate ?? null, stock: !!p.stock, mesh: getCachedGeometry(p.id)?.uuid ?? null,
                   proxy: p.collision ? (getCollisionGeometry(p.id)?.uuid ?? null) : null }));
    return collisionModelKey(_pfMachine(init), parts, deps._unitScale);
  }

  // ---- The check basis (plan „Prüfung im Lauf“ 1c, Codex R112–R115) ----
  // Every sweep is built from ONE snapshot of what it reads besides the
  // payload — fixture terms, fixture table, the tool before the program's
  // first tool event — never from `_pv` at the time a field is read. Idle:
  // the live state when the check begins; in a run: the run's start as the
  // gateway took it before the start was written (run_basis.start).
  /** The live check inputs — what an idle check reads. */
  function _liveCheckBasis(): CheckBasis {
    return basisFromLive(_pv, viewerGcode.value?.toolBasis ?? null);
  }
  /** A run in progress as the status frame `st` shows it (plan 2). */
  function _runInProgress(st: any): boolean {
    return runInProgress(runBasis.value, st?.task_mode, st?.interp_state, TASK_MODE_AUTO, INTERP_IDLE);
  }
  /** The basis a check begun NOW is built from. */
  function _checkBasisNow(): CheckBasis {
    if (_runInProgress(status.value?.data)) {
      const b = basisFromRun(runBasis.value, viewerGcode.value?.toolBasis ?? null);
      if (b) return b;
    }
    return _liveCheckBasis();
  }
  /** The basis of the main sweep posted last — its result's. */
  let _colBasis: CheckBasis | null = null;
  /** The card's context for a check built from `basis` on `track` (step 4
   *  plan 1c): the kinematics the track is posed in; the rotary axes and the
   *  fixture idle from the status when the check begins, in a run from the
   *  run's start. */
  function _colContextFor(basis: CheckBasis, track: ScrubTrack, run?: RunSweep, reused = false): CheckContext {
    const init = viewerInit.value, d = vst.value, g = viewerGcode.value;
    const inRun = basis.kind === "run";
    // the sweep poses each segment by its label; a track without labels in
    // the machine frame (collision.ts) — the card says what the check used
    const m = track.mode;
    return captureCheckContext({
      basis, axes: init?.axes ?? [],
      kins: m?.length ? semanticKinsMode(m[0]!, init?.kins) : 0,
      kinsSwitches: !!m && m.some(t => t !== m[0]),
      rotaryAbc: d?.rotary_abc ?? null,
      fixture: inRun ? runBasis.value?.start?.g5xIndex ?? null : d?.g5x_index ?? null,
      tloEvents: g?.tloEvents, parseTlos: g?.parse_tlos, toollenTable: g?.toollen_table,
      unknownTools: _unknownProgramTools(),
      fromLine: run?.range ? collisionRun.value?.fromLine ?? null : null,
      // the publication the track and the table values are (P6-e): its program
      // header joins the card only from a text proven for exactly it
      program: { id: g?.programId, version: g?.publishedVersion, source: g?.publishedSource },
      unit: (g?.stats?.unit as string | undefined) ?? null,
      reused,
    });
  }
  function _colWcs(basis: CheckBasis): PartFrameWcs {
    return { g5x: basis.g5x, g92: basis.g92, rotationDeg: basis.rotationXy, tool: basis.toolOffset };
  }

  /** The worker request for one sweep of `track`. Bodies (copies of every
   *  machine STL) go over only when the worker does not already hold this
   *  model — a touch-off used to re-post + rebuild the BVHs every time. Null
   *  when nothing can be posted (no viewer init). */
  /** At most this many workers per sweep (the parallel sweep) — a test seam
   *  (`__viewerDiag.setCollisionShards`): undefined = as many as the worker
   *  chooses. */
  let _colMaxShards: number | undefined;
  /** The sweep's runaway backstop lifted for a MEASUREMENT (checks-through, the
   *  VM measurement's check past 5 min — the coordinator's way (a), 2026-11-29;
   *  docs/decisions.md deviation 15): set ONLY by `__viewerDiag.setCollisionMaxSamples`
   *  — never the UI, a setting or a product path, and off by default (no
   *  initializer; sweepHoldSeam.test.ts holds both). While it is set, every MAIN
   *  request carries it as its `maxSamples` (a side run never) and names it
   *  (`collision.sweep_start` `max_samples`). Undefined = the sweep's own limit
   *  (4 M samples, the hard stop at 4 x that). */
  let _colMaxSamplesDiag: number | undefined;   // memory only: a reload starts without it (S9)
  function _colBuildRequest(track: ScrubTrack, id: number, side: boolean, basis: CheckBasis, range?: { from: number },
                            witness = false) {
    const init = viewerInit.value;
    if (!init) return null;
    const modelKey = _colModelKey(init, basis);
    const sendBodies = !_colWorker || _colModelSent !== modelKey;
    const bodies: CollisionBody[] = [];
    let skipped = 0;
    if (sendBodies) for (const p of (init.parts ?? [])) {
      if (!partCollides(p)) continue;   // decorative by declaration (machine.json collide: false)
      // Collision PROXY (machine.json `collision`): the coarser superset mesh
      // the sweep checks instead of the display mesh. A declared proxy that
      // did not load is reported — never silently swapped — and the display
      // mesh stands in: sound, just slow.
      const proxy = p.collision ? getCollisionGeometry(p.id) : undefined;
      if (p.collision && !proxy) {
        console.error(`[collision] proxy mesh for ${p.id} not loaded — checking its display mesh instead`);
        emitTelemetry("collision.proxy_missing", { part: p.id });
      }
      const attr = (proxy ?? getCachedGeometry(p.id))?.getAttribute("position");
      if (!attr) { skipped++; continue; }  // unloaded geometry
      bodies.push({
        id: p.id,
        // Ungrouped parts are static frame bodies (column, base, spindle
        // housing) — root-attached, and very much collidable-with.
        group: p.group ?? "root",
        positions: new Float32Array(attr.array as Float32Array),  // copy → transferable
        translate: p.translate ? [...p.translate] : undefined,
        rotate: (p as any).rotate ? [...(p as any).rotate] : undefined,
        // stock: true = cuttable (feed contact is machining, rapid-onset is a
        // gouge). Absent on machine parts — any tool contact there is a crash.
        stock: p.stock || undefined,
      });
    }
    if (skipped) console.warn(`[collision] ${skipped} machine part(s) not loaded — checked without them`);
    // Track arrays are copied — transferring the originals would detach the
    // buffers viewerGcode (and the scrub bar) still read — and every copy is
    // transferred, none cloned twice (VP188-02 N1)
    const { trackCopy, transfer: trackTransfer, copies } = copyTrackForWorker(track);
    // ArrayBuffer[] (not Transferable[]): every entry is a buffer, and the
    // TS-only Transferable name trips eslint's no-undef in SFC scripts.
    const transfer: ArrayBuffer[] = [...bodies.map(b => b.positions.buffer as ArrayBuffer), ...trackTransfer];
    const msg = {
      id,
      // a check during a run stamps its slices for the browser-PC report (Codex R185)
      ...(witness ? { witness: true } : {}),
      ..._colMsgContent(track, basis, side, range, init, modelKey),
      bodies: sendBodies ? bodies : undefined,
      track: trackCopy,
      // The general shard rule in a run too (operator 2026-11-26: the check
      // runs through — the run's 2-shard cap is gone; K = cores − 2, at least
      // one, at most eight, within the copy budget). Only the seam sets it.
      maxShards: _colMaxShards,
      // A check during a run takes shorter slices between its message checks
      // (20 instead of 40 ms): a latency choice — a cancel, stop or witness
      // tick lands sooner — not a pause (plan checks v2, Codex R514 Q-C2).
      sliceMs: _runInProgress(status.value?.data) ? 20 : undefined,
    };
    // the job's key — taken BEFORE the transfer, from the message itself
    // (start message, Codex R504 points 3–4): a finished main result is
    // reused for a run only under the same key (viewer/colJobKey.ts)
    _colReqJob.set(id, { key: jobKey(msg, track), range: range?.from ?? null, side });
    if (_colReqJob.size > 16) _colReqJob.delete(_colReqJob.keys().next().value as number);
    const modelGen = _colModelGenOf(modelKey);
    _colReqModelGen.set(id, modelGen);
    if (_colReqModelGen.size > 16) _colReqModelGen.delete(_colReqModelGen.keys().next().value as number);
    return { msg, transfer, modelKey, modelGen, bodies: bodies.length, copies };
  }

  /** The main sweep's JOB keys by request id (start message, R504): the key,
   *  its range and whether a side job — bounded like _colReqModelGen. */
  const _colReqJob = new Map<number, { key: string; range: number | null; side: boolean }>();

  /** The key a sweep of `track` on `basis` WOULD have (no range, main) —
   *  the same content the request carries, built without copies or bookings
   *  (R504 point 4: the pure descriptor feeds both). */
  function _colKeyFor(track: ScrubTrack, basis: CheckBasis): string | null {
    const init = viewerInit.value;
    if (!init) return null;
    return jobKey(_colMsgContent(track, basis, false, undefined, init, _colModelKey(init, basis)), track);
  }

  /** The JOB part of a sweep's worker message — everything but its id, its
   *  transferred copies (bodies, track) and its budget. Pure: reads state,
   *  copies nothing, books nothing. */
  function _colMsgContent(track: ScrubTrack, basis: CheckBasis, side: boolean, range: { from: number } | undefined,
                          init: ViewerInit, modelKey: string) {
    return {
      machine: _pfMachine(init),           // same shape as CollisionMachine
      modelKey,
      // The DISPLAYED marker dims — same visual-length formula as the marker
      // build (min length + shank sink into the holder). Using the raw tool
      // length made the collision body SHORTER than the tool on screen: the
      // model visibly touched while the sweep saw clearance.
      tool: _toolVisual(basis.toolDiam, basis.toolLen),
      wcs: _colWcs(basis),
      side: side || undefined,   // beside the main sweep (entry segment)
      // the contact tables — what the sweep finds (step 4 package 2; a side
      // run's share is the worker's T/8)
      contacts: { generation: 0 },
      options: {
        margin: COLLISION_MARGIN_MM * deps._unitScale,
        // Per-epoch re-add terms (review P2) — the sweep converts each
        // segment's program coords through ITS epoch's basis. Built here
        // (live status is main-thread state); plain JSON, clones fine.
        epochTerms: track.wcsEvents?.length
          ? epochTermsFor(track.wcsEvents, _colWcs(basis), basis.wcsTable ?? undefined)
          : undefined,
        tloEvents: track.tloEvents,
        // Per-program-tool bodies (schema 8): the sweep swaps the tool
        // cylinder to each segment's tool; the live tool is the pre-first-M6
        // fallback.
        toolDims: _programToolDims(),
        liveTool: basis.toolNum,
        // An offset set from the unknown position after a tool change: the
        // note names its line (Codex R95 VP-I53). Plain arrays, clone fine.
        staleOffsetLines: viewerGcode.value?.stale_offset_lines?.slice(),
        staleOffsetUntracked: viewerGcode.value?.stale_offset_untracked,
        startUntracked: viewerGcode.value?.start_dep_unavailable,
        startWritesUntracked: viewerGcode.value?.start_writes_untracked,
        // M600 (docs/reviews/m600-preview.plan.md): the measurement the
        // preview cannot predict, and the program tools whose body is unknown.
        probeStops: parseProbeStops(viewerGcode.value?.probe_unpredicted).map(p => ({ tool: p.tool, reason: p.reason })),
        // the predicted measurements' call lines, for the notes (parity-ef plan F2/F3)
        probeBands: parseProbeBands(viewerGcode.value?.probe_bands).map(b => ({ tool: b.tool, line: b.line })),
        externalOffsetZ: { enabled: basis.eoffsetEnabled, z: basis.eoffsetZ },
        unknownTools: _unknownProgramTools(),
        // the provisional check during a run (plan 3b): from the run's point on
        ...(range ? { range } : {}),
        // the runaway backstop lifted for a MEASUREMENT — main requests only,
        // only while the diag seam holds it (deviation 15, at the declaration)
        ...(!side && _colMaxSamplesDiag !== undefined ? { maxSamples: _colMaxSamplesDiag } : {}),
      },
    };
  }

  /** A check DURING a run (plan „Prüfung im Lauf“ 3a/3b): the provisional
   *  range from the run's point, then the full check — both on the run's basis.
   *  `keepShown`: the provisional result stays on screen while the full one
   *  runs (its findings land only when it is done). */
  interface RunSweep { basis: CheckBasis; gen: number | null; range?: { from: number }; keepShown?: boolean }
  /** A repair or continuation of the job this page OWNS (plan checks v3 §2.3):
   *  its logical job, track and basis — passed only by the needBodies repost
   *  and the run check's full phase. */
  interface OwnedJob { repairOf: number; track: ScrubTrack | null; basis: CheckBasis | null }
  function runCollisionCheck(trackOverride?: ScrubTrack, run?: RunSweep, own?: OwnedJob) {
    // The MAIN sweep always runs the program's own (base) track; the sim
    // entry segment is a side sweep (runEntryCheck).
    // toRaw: structured clone refuses Vue Proxies. The gcode payload is
    // markRaw'd on arrival, but a track that ever passed through a deep ref
    // arrives with its nested arrays proxied — unwrap at the boundary so the
    // post below cannot throw on a caller's reactivity choice.
    const track = toRaw(trackOverride ?? viewerGcode.value?.scrubTrack ?? null) as ScrubTrack | null;
    // the job this page owns, on its own track and basis — never a passed
    // `run` alone (Codex R515: no proof of ownership)
    const owned = !!own && own.repairOf !== 0 && own.repairOf === _colJob && !!track && toRaw(own.track) === track
      && !!run && own.basis === run.basis;
    if (!simulationOn.value || (!owned && !_colStartAdmitted("check")) || _colNotChecked() || !track || collisionBusy.value) return;
    if (!owned) _colJob = ++_colJobSeq;   // a new logical job (a superseding start)
    const id = ++_colReqId;
    // the job this request belongs to: a reply's repair names it (never the job now)
    _colJobOfReq.set(id, _colJob);
    if (_colJobOfReq.size > 16) _colJobOfReq.delete(_colJobOfReq.keys().next().value as number);
    _colReleaseContacts();
    const basis = run?.basis ?? _checkBasisNow();
    // the witness: a run check always (Codex R185), an idle one under the seam
    const witness = run?.gen != null || _colWitnessAll;
    const req = timeSpan("col_copy", () => _colBuildRequest(track, id, false, basis, run?.range, witness));
    if (!req) return;
    _colBasis = basis;
    _colPendingCtx = _colContextFor(basis, track, run);
    if (!run?.keepShown) collisionContext.value = _colPendingCtx;
    _colReqMeta = { maxShards: req.msg.maxShards ?? null, sliceMs: req.msg.sliceMs ?? null, range: run?.range?.from ?? null };
    _colReqRunGen = run?.gen ?? null;
    if (witness) {
      _colWitnessReqs.set(id, { kind: run?.gen != null ? "run" : "idle", gen: run?.gen ?? null, range: run?.range?.from ?? null });
      if (_colWitnessReqs.size > 8) _colWitnessReqs.delete(_colWitnessReqs.keys().next().value as number);
    }
    _colKeepShown = !!run?.keepShown;
    _colPendingRun = run ? { ...run, basis } : { basis, gen: null };
    collisionPrevious.value = null;   // a check of the displayed preview begins
    _colPendingTrack = track;
    collisionBusy.value = true;
    _colStarts++;
    _colStopPending = false;
    collisionProgress.value = 0;
    if (!_colKeepShown) collisionResult.value = null;
    collisionPartial.value = null;
    collisionResumable.value = false;
    collisionStopped.value = null;
    _colRotaryAtStart = _rotaryNow();
    _colStartedAt = performance.now();
    emitTelemetry("collision.sweep_start", { id, run_gen: run?.gen ?? null, range_from: run?.range?.from ?? null,
                                            points: track.count, bodies: req.bodies,
                                            // P2b-1, the join: the model generation and the shards allowed
                                            model_gen: req.modelGen, max_shards: req.msg.maxShards ?? null,
                                            // the measurement's lifted backstop, when the diag seam set it (deviation 15)
                                            max_samples: req.msg.options.maxSamples ?? null });
    try {
      timeSpan("col_post", () => _colGetWorker().postMessage(req.msg, req.transfer));
      // the request's kind is noted AFTER the post: a worker created by this
      // post resets the telemetry (its instances start afresh), which would
      // drop a note made before it; no word can arrive before this task ends
      _colProgress.noteRequest(id, run?.gen != null ? "run" : "idle", run?.gen ?? null);
      _colReqMeta = { ..._colReqMeta!, copies: req.copies, transferred: req.transfer.length,
                      detached: req.transfer.filter(b => b.byteLength === 0).length };
      _colModelSent = req.modelKey;   // the worker now holds (or is building) this model
      _colApplyDiagHold();
    } catch (err) {
      // postMessage throws SYNCHRONOUSLY on an uncloneable payload
      // (DataCloneError — a Vue Proxy in the track was the live case). The
      // busy flag was already set above; a throw here used to pin the Check
      // chip at 0% and short-circuit every later sweep. Unwind and say so.
      console.error("[collision] postMessage failed — sweep not run:", err);
      emitTelemetry("collision.post_failed", { msg: String(err) });
      _colFail();
    }
  }

  /** Side sweep of the ENTRY SEGMENT (sim entry): runs beside the main sweep
   *  in the worker — milliseconds for a two-point slice — and its result
   *  becomes the overlay merged at display time. Never touches the busy flag
   *  or the main run's state. */
  function _colPostSide(slice: ScrubTrack, entry: ScrubTrack, base: ScrubTrack, shift: number, retried = false,
                        run?: { gen: number; basis: CheckBasis }, own?: { repairOf: number }) {
    // the retry of the side job this page owns: the same slice, entry, base
    // and run (plan checks v3 §2.3)
    const owned = !!own && !!_colSide && _colSide.id === own.repairOf && _colSide.slice === slice
      && _colSide.entry === entry && _colSide.base === base && _colSide.run === run;
    if (!simulationOn.value || (!owned && !_colStartAdmitted("side")) || _colNotChecked()) return;
    const id = -(++_colSideSeq);
    // sim entry: the machine is off and idle — the live state, which is the
    // base result's basis (a change since cleared it, _colOnInputChange); a
    // run check's bound beginning: the run's basis
    const req = timeSpan("col_copy", () => _colBuildRequest(toRaw(slice) as ScrubTrack, id, true, run?.basis ?? _liveCheckBasis()));
    if (!req) {
      if (run) _colRunSideFailed(run.gen, "the check could not be built");
      return;
    }
    _colCancelSide("another check replaced it");
    collisionSideFirst.value = null;   // a side sweep replaced ends its first contact too
    _colSide = { id, entry, base, slice, shift, retried, startedAt: performance.now(), ...(run ? { run } : {}) };
    _colReleaseContacts();
    _colSideProgress = 0;
    emitTelemetry("collision.entry_start", { id, bodies: req.bodies, shift, model_gen: req.modelGen });
    try {
      timeSpan("col_post", () => _colGetWorker().postMessage(req.msg, req.transfer));
      _colModelSent = req.modelKey;
      if (run) collisionRunSideState.value = { gen: run.gen, side: { state: "running" } };
    } catch (err) {
      console.error("[collision] entry sweep post failed:", err);
      emitTelemetry("collision.entry_failed", { msg: String(err) });
      _colSide = null; collisionSideFirst.value = null;
      if (run) _colRunSideFailed(run.gen, "the check could not be sent");
    }
  }

  // ---- The start admission (plan checks v3 §2, Codex R515/R516 rest B) ----
  // A hidden tab gets no status, so after a show its view of the machine is
  // old until a status RECORDED for this connection and this visibility epoch
  // is adopted (ws/statusStore.ts startAdmitted). Every path that starts a NEW
  // check — the re-check timer, a run check and its reuse, the run's entry, a
  // simulation entry, a parked check's continue, a main or side post — asks
  // this ONE admission before it changes anything; a check already admitted
  // computes on, and the repairs of an owned job (`_colJob`) pass. A refusal
  // is owed: the flush that opens the admission catches up ONCE (after the
  // watchers that fresh status set off) — a re-check, a settle wait for a
  // parked check. Nothing running is cancelled by a show.
  /** The logical job this page owns (a gated start's), 0 = none, and each
   *  request's job (a reply's repair names the job its request was posted for). */
  let _colJob = 0;
  let _colJobSeq = 0;
  const _colJobOfReq = new Map<number, number>();
  /** A simulation entry refused while the admission was closed: replayed at
   *  the opening if the simulation is still entered (the re-check timer does
   *  nothing in the simulation mode — ScrubBar's entry asks for it). */
  let _colEntryOwed: { entry: ScrubTrack; base: ScrubTrack | null } | null = null;
  let _colStartOwed = false;
  let _colContinueOwed = false;
  /** Refusals by path while the admission was closed (__viewerDiag.getStartGate). */
  const _colGateRefused: Record<string, number> = {};
  function _colStartAdmitted(path: string): boolean {
    if (!simulationOn.value) return false;
    if (startAdmitted()) return true;
    // a parked check's continue is owed as a settle wait, every other start as
    // the refused re-check replayed (never a restart of a parked check)
    if (path === "continue") _colContinueOwed = true;
    else _colStartOwed = true;
    _colGateRefused[path] = (_colGateRefused[path] ?? 0) + 1;
    return false;
  }
  function _colCatchUp() {
    const start = _colStartOwed, cont = _colContinueOwed, entry = _colEntryOwed;
    _colStartOwed = _colContinueOwed = false;
    _colEntryOwed = null;
    if (!simulationOn.value || !startAdmitted()) return;
    // the simulation's entry, asked while closed: asked again (ScrubBar's own)
    if (entry && simMode.value) runEntryCheck(entry.entry, entry.base);
    if (cont && collisionResumable.value && collisionStopped.value?.reason === "motion") {
      // the pose must still settle: the settle wait again, from now
      clearTimeout(_colSettleTimer);
      _colSettleTimer = setTimeout(_colOnRotarySettled, ROTARY_SETTLE_MS);
    }
    // the refused start replayed: the re-check timer — what a refused timer
    // body, run check or entry would have done goes through it once
    if (start) _colScheduleAuto();
  }
  const _offStartAdmission = onStartAdmission(() => nextTick(_colCatchUp));
  onUnmounted(_offStartAdmission);

  // The sweep keeps itself current — no manual trigger. Auto-runs: on
  // program load (base track — marks appear before sim is ever entered), on
  // sim entry (ScrubBar re-checks with the entry track), and on WCS/tool
  // changes while idle (results reflect check-time inputs; a change makes
  // them stale, so they clear and the sweep re-runs).
  let _colAutoTimer: ReturnType<typeof setTimeout> | undefined;
  // A check a RUN held off (the interpreter was busy when the timer fired —
  // a mid-run re-parse publishes during AUTO): it starts once the interpreter
  // is idle again, whether or not another parse follows (Codex R40 MR-I03).
  let _colHeldByRun = false;
  // Whether a re-check timer is set (__viewerDiag.checkTimerPending): a spec's
  // proof that a change scheduled none.
  let _colAutoPending = false;
  function _colScheduleAuto() {
    clearTimeout(_colAutoTimer);
    if (!simulationOn.value) { _colAutoPending = false; return; }   // this device runs no check
    // a run the check does not cover (P6-d0): nothing is scheduled; its end
    // starts the idle check (the interp watcher reads the hold)
    if (_colNotChecked()) { _colAutoPending = false; _colHeldByRun = true; return; }
    _colAutoPending = true;
    _colAutoTimer = setTimeout(() => {
      _colAutoPending = false;
      _debounceFired.check++;
      if (!simulationOn.value) return;
      // no NEW check on a state the page has not seen fresh (plan checks v3 §2)
      if (!_colStartAdmitted("auto")) return;
      if (_colNotChecked()) { _colHeldByRun = true; return; }
      if (simMode.value) return;               // ScrubBar re-checks with the entry track
      if (!machineReady.value) return;         // geometry loading — machineReady watcher retries
      if (previewBasisPending.value) return;   // the payload at the new basis schedules it (VP-I23)
      // VP188-02 E1 (plan basiswechsel-last 3e): while the gateway re-parses
      // the program the re-check is noted, not started — its publication
      // brings the new version's check; an end without one asks again once
      if (!_holdApply({ kind: "check" }).check) return;
      if ((status.value?.data?.interp_state ?? INTERP_IDLE) !== INTERP_IDLE) {
        if (!_startRunCheck()) _colHeldByRun = true;
        return;
      }
      _colHeldByRun = false;
      if (!viewerGcode.value?.scrubTrack) return;
      // P2b-2: the gateway's drift decision first, then its named parse and
      // the page's adoption of it — never a check the next publication cancels
      if (!_colDriftReady()) return;
      if (collisionBusy.value || collisionResumable.value) cancelCollisionCheck();
      runCollisionCheck();
    }, 400);
  }
  // ---- P2b-2: the idle check waits for the drift decision (plan v4 variant 1) ----
  // Two waits (viewer/driftWait.ts): the decision at most 3 s — then ONE named
  // fallback (collision.check_fallback) —, a named parse under its own bound
  // and the page's adoption (decoded, no basis hold). The wait belongs to
  // decision ROUND (its number on the wire) and connection — Codex R446 MT-I26.
  let _colDriftWait: DriftWait | null = null;
  let _colDriftTimer: ReturnType<typeof setTimeout> | undefined;
  let _colDriftWaiting = false;
  /** What the open wait waits for (decision / parse / adoption), null when none. */
  let _colDriftWhy: string | null = null;
  let _colDriftSaid = "";
  let _colNoDecisionSaid = false;
  let _colConnSeq = 0;
  watch(connected, c => { if (c) _colConnSeq++; else _colDriftWait = null; });
  function _colAdopted(version: number): boolean {
    const g = viewerGcode.value;
    return !!g && (g.publishedVersion ?? -1) >= version && !previewBasisPending.value && !previewDecoding.value;
  }
  function _colDriftReady(): boolean {
    clearTimeout(_colDriftTimer);
    const { verdict, wait } = driftVerdict(driftDecision.value, _colDriftWait, performance.now(), _colConnSeq, _colAdopted);
    _colDriftWait = wait;
    const gen = wait?.gen ?? null;
    const round = wait?.round ?? null;   // the decision round (Codex R446 MT-I26)
    if (verdict.go) {
      _colDriftWaiting = false;
      _colDriftWhy = null;
      const n = verdict.named;
      if (n?.kind === "no_decision") {
        if (!_colNoDecisionSaid) { _colNoDecisionSaid = true; emitTelemetry("collision.check_no_decision", {}); }
      } else if (n) {
        const key = `${n.kind}:${gen}:${round}`;
        // (the event's own `kind` is its name: never a field's)
        const { kind, ...fields } = n;
        if (key !== _colDriftSaid) { _colDriftSaid = key; emitTelemetry(`collision.check_${kind}`, { ...fields, gen, round }); }
      }
      return true;
    }
    _colDriftWaiting = true;
    _colDriftWhy = verdict.why;
    const key = `${verdict.why}:${gen}:${round}`;
    if (key !== _colDriftSaid) {
      _colDriftSaid = key;
      emitTelemetry("collision.check_waits", { why: verdict.why, gen, round, job: driftDecision.value?.job ?? null });
    }
    if (verdict.retryInMs != null) _colDriftTimer = setTimeout(_colScheduleAuto, verdict.retryInMs + 1);
    return false;
  }
  // a new decision, a publication adopted: a waiting check looks again
  watch(driftDecision, () => { if (_colDriftWaiting) _colScheduleAuto(); });
  watch(() => [viewerGcode.value?.publishedVersion, previewBasisPending.value, previewDecoding.value],
        () => { if (_colDriftWaiting) _colScheduleAuto(); });
  /** Start the check during the run when the displayed payload is admitted
   *  (plan 3a): the provisional range from the run's point — read once, here —
   *  then the full check; without an attached position the full one at once. */
  function _startRunCheck(): boolean {
    if (!simulationOn.value || !_colStartAdmitted("run") || _colNotChecked()) return false;
    const g = viewerGcode.value, track = g?.scrubTrack, rb = runBasis.value;
    if (!g || !track || !rb || collisionRun.value) return false;
    const adm = admitRunCheck({ origin: previewOrigin.value, shownVersion: g.publishedVersion ?? null,
      shownFile: g.file ?? null, shownProgramId: g.programId ?? null, run: rb, running: _runInProgress(status.value?.data),
      adopted: !previewBasisPending.value && !previewDecoding.value });
    if (!adm.ok) {
      emitTelemetry("collision.run_check_refused", { why: adm.why, version: g.publishedVersion ?? null, run: rb.runId });
      return false;
    }
    const basis = basisFromRun(rb, g.toolBasis ?? null);
    if (!basis) return false;
    const hint = runPlayhead.value;
    // The program's start-dependent beginning (parity-ef plan E5/E7): bound to
    // the run's start joints and swept beside the run check; a range from
    // inside it starts at K, where the base track's checked part begins.
    // Without the joints it stays unchecked, named (the base result's
    // `startDependent`).
    const K = track.depEnd ?? 0;
    let from = hint && hint.track === track && hint.index >= 1 && hint.index < track.count ? hint.index - 1 : null;
    if (from != null && K > 0 && from < K) from = K;
    const bound = K > 0 ? _runBoundTrack(track, basis) : null;
    const begin = runBeginOf(K, !!bound, !!track.startUnbound?.length, !!basis.startJoints);
    const gen = ++_colRunGen;
    collisionRun.value = { version: g.publishedVersion!, runId: rb.runId, gen, basis, path: adm.path,
      begin, beginWhy: begin === "nojoints" ? rb.start?.jointsWhy ?? null
        : begin === "failed" ? "no start could be bound to it" : null,
      phase: from != null ? "provisional" : "full", fromIndex: from,
      // the line the operator sees there: inside a called file its call line
      // (a point nothing vouches for keeps its own number, collision.ts noteLine)
      fromLine: from != null ? displayLineForPoint(track, from + 1, true).line ?? track.lines[from + 1] ?? null : null };
    if (collisionBusy.value || collisionResumable.value) cancelCollisionCheck();
    emitTelemetry("collision.run_check_start", { version: g.publishedVersion ?? null, run: rb.runId, from, gen, path: adm.path });
    _colRunLog.push(from != null ? `start provisional ${from}` : "start full");
    runCollisionCheck(track, { basis, gen, ...(from != null ? { range: { from } } : {}) });
    if (bound) _colPostSide(sliceTrack(bound, 0, Math.min(K + 1, bound.count - 1) + 1), bound, track,
                            bound.cum[Math.min(K + 1, bound.count - 1)]!, false, { gen, basis });
    return true;
  }

  /** A run admitted by its start proof (path 2, start message) whose shown
   *  idle MAIN result is finished on the same publication object under the
   *  same job key (viewer/colJobKey.ts: the message the run's own main sweep
   *  would post — machine, model, tool, wcs, external offset, options …): the
   *  result is taken over by a NEW run generation instead of being swept
   *  again (Codex R502 MT502-02, R504 points 2–4). The beginning is never
   *  taken over — neither the idle result's nor a simulation entry's: it is
   *  bound to the run's start joints and swept as the run's own side job. No
   *  coverage figure comes from another track. A running or parked main is
   *  never reused — the run check is posted as the run's own job (its run
   *  basis and range, the witness, the deltas in flight belong to it; Codex
   *  R514 Q-C4): the caller re-posts it. */
  function _colReuseFinishedMain(): boolean {
    if (!_colStartAdmitted("reuse")) return false;
    const g = viewerGcode.value, track = g?.scrubTrack, rb = runBasis.value, r = collisionResult.value;
    if (!g || !track || !rb || !r || collisionBusy.value || collisionResumable.value || collisionRun.value) return false;
    if (collisionTrack.value !== track || !_colBasis || _colBasis.kind !== "idle" || _colResultReq == null) return false;
    const job = _colReqJob.get(_colResultReq);
    if (!job || job.side || job.range != null) return false;
    const basis = basisFromRun(rb, g.toolBasis ?? null);
    if (!basis) return false;
    const key = _colKeyFor(track, basis);
    if (!key || key !== job.key) {
      emitTelemetry("collision.run_check_reuse_refused", { why: key ? "another job" : "no key", run: rb.runId });
      return false;
    }
    const K = track.depEnd ?? 0;
    const bound = K > 0 ? _runBoundTrack(track, basis) : null;
    const begin = runBeginOf(K, !!bound, !!track.startUnbound?.length, !!basis.startJoints);
    const gen = ++_colRunGen;
    _colDropEntry();   // the simulation's own beginning is never the run's
    collisionRun.value = { version: g.publishedVersion!, runId: rb.runId, gen, basis, path: "verified_start", reused: true,
      begin, beginWhy: begin === "nojoints" ? rb.start?.jointsWhy ?? null
        : begin === "failed" ? "no start could be bound to it" : null,
      phase: "full", fromIndex: null, fromLine: null };
    // the result belongs to the run's generation from here: its end, an abort,
    // another publication, the connection and idle discard it like any run check
    _colReqRunGen = gen;
    _colBasis = basis;
    // the card names THIS run (Codex R517 MT-I56): its start, the rotary axes
    // at its start joints, the publication the result was swept on (the same
    // track and key) — never the idle check's basis; and that the program part
    // was taken over
    _colPendingCtx = _colContextFor(basis, track, { basis, gen }, true);
    collisionContext.value = _colPendingCtx;
    emitTelemetry("collision.run_check_reused", { version: g.publishedVersion ?? null, run: rb.runId, gen, key });
    _colRunLog.push("reuse");
    if (bound) _colPostSide(sliceTrack(bound, 0, Math.min(K + 1, bound.count - 1) + 1), bound, track,
                            bound.cum[Math.min(K + 1, bound.count - 1)]!, false, { gen, basis });
    return true;
  }

  /** A run from line 0 admitted by its start proof began (start message):
   *  its check is the reused finished main or a fresh run check from the
   *  record as the run's own job (its 20 ms slices; the general shard rule). A
   *  pinned parse's run check starts when its
   *  publication arrives (path 1, unchanged). */
  function _colOnRunEntry(): void {
    if (!simulationOn.value || !_colStartAdmitted("run_entry") || _colNotChecked() || collisionRun.value) return;
    const g = viewerGcode.value, rb = runBasis.value;
    if (!g?.scrubTrack || !rb) return;
    const adm = admitRunCheck({ origin: previewOrigin.value, shownVersion: g.publishedVersion ?? null,
      shownFile: g.file ?? null, shownProgramId: g.programId ?? null, run: rb, running: _runInProgress(status.value?.data),
      adopted: !previewBasisPending.value && !previewDecoding.value });
    if (!adm.ok || adm.path !== "verified_start") return;
    if (_colReuseFinishedMain()) return;
    if (!_startRunCheck()) _colHeldByRun = true;
  }
  watch(() => (_runInProgress(status.value?.data) ? runBasis.value?.runId ?? null : null), (id, old) => {
    if (id != null && id !== old) _colOnRunEntry();
  });

  /** The base track's start-dependent beginning bound to a run's start
   *  joints (parity-ef plan E5): the same entry construction the simulation
   *  and the parity harness use, under the run's basis. Null without a
   *  beginning or without the joints. */
  function _runBoundTrack(base: ScrubTrack, basis: CheckBasis): ScrubTrack | null {
    const init = viewerInit.value, g = viewerGcode.value;
    if (!init || !basis.startJoints || !(base.depEnd ?? 0)) return null;
    const wcs = _colWcs(basis);
    const terms = base.wcsEvents ? epochTermsFor(base.wcsEvents, wcs, basis.wcsTable ?? undefined) : undefined;
    return buildEntryTrack(base, basis.startJoints, init.axes ?? [], wcs, specFromWire(init.kins), terms, null,
      { linear: g?.rapid_rate, rotary: g?.rot_rapid_rate, axisVmax: g?.axis_vmax, trajVmax: g?.traj_vmax });
  }
  /** Discard the check during the run (plan 3a): its result is no longer the
   *  displayed preview's on the run's basis. Its verdict stays named; the full
   *  check follows at idle. */
  function _discardRunCheck(why: string) {
    if (!collisionRun.value) return;
    emitTelemetry("collision.run_check_discarded", { why, gen: collisionRun.value.gen });
    _colRunLog.push(`discard ${why}`);
    collisionRun.value = null;
    collisionRunSide.value = null;
    collisionRunSideState.value = null;
    if (_colSide?.run && _colWorker) { _colWorker.postMessage({ cancel: _colSide.id }); _colSide = null; collisionSideFirst.value = null; }
    const prev = collisionResult.value;
    if (prev) collisionPrevious.value = _colPreviousOf(prev, null);
    cancelCollisionCheck();
    collisionResult.value = null;
    collisionTrack.value = null;
    emit("collision-lines", null);
    _updateClashTint(null, null);
    _colHeldByRun = true;
  }
  /** The simulation switched OFF on this device (settings split package 2,
   *  plan Codex R335 SS334-03) — at load or later, from another device too.
   *  Every start path is closed first (the choke points read simulationOn:
   *  runCollisionCheck, _colPostSide, continueCollisionCheck, runEntryCheck,
   *  _colScheduleAuto, _startRunCheck); then the timers end, the collision
   *  worker is TERMINATED with its shard pool and resident model (a cancel
   *  would keep both), its late words are no one's (_colGetWorker), and every
   *  result, mark and tint goes — no "0 collisions" stays behind. A late
   *  reply, a reconnect, an offset or tool change or a new parse starts
   *  nothing: only the switch does. The timeline and the Sim tab leave with
   *  it (ScrubBar v-if, App's tab list); the toolpath, the model and the run
   *  display stay (viewer/runDisplay.ts). */
  function _simulationOff() {
    clearTimeout(_colAutoTimer);
    _colAutoPending = false;
    clearTimeout(_colDriftTimer);
    _colDriftWaiting = false;
    clearTimeout(_colSettleTimer);
    clearTimeout(_contactsTimer);
    _contactsTimer = undefined;
    const w = _colWorker;
    _colWorker = null;
    _colModelSent = null;
    w?.terminate();
    _colProgressEnd();
    _colSide = null;
    collisionSideFirst.value = null;
    collisionRun.value = null;
    collisionRunSide.value = null;
    collisionRunSideState.value = null;
    _colHeldByRun = false;
    cancelCollisionCheck();   // the busy flag, the progress, the partial, the contact tables
    collisionResult.value = null;
    collisionTrack.value = null;
    collisionPrevious.value = null;
    collisionEntry.value = null;
    _colPendingTrack = null;
    emit("collision-lines", null);
    _updateClashTint(null, null);
    emitTelemetry("collision.simulation_off", { had_worker: !!w });
  }
  // On again: a fresh check of the current program on the current basis; the
  // operator enters the simulation mode by hand.
  watch(simulationOn, on => { if (on) _colScheduleAuto(); else _simulationOff(); });
  // The run display and the code panel's marks — on every device, with or
  // without the timeline.
  useRunDisplay();
  useProgramMarks();

  watch(previewOrigin, (o) => {
    const run = collisionRun.value;
    if (run && (!o || o.version !== run.version || o.toolBasisRevNow !== o.toolBasisRev)) _discardRunCheck("origin");
    // the origin of the payload on screen arrived after the payload: admit now
    else if (!run && _colHeldByRun && !collisionBusy.value && _runInProgress(status.value?.data)) _startRunCheck();
  });
  watch(runBasis, (rb) => {
    if (collisionRun.value && rb?.runId !== collisionRun.value.runId) _discardRunCheck("run");
  });
  /** A run the check does not cover began (P6-d0, Codex R464): every owner of
   *  an earlier check lets go at once — the run check and its beginning, the
   *  side job (an entry move's, a run's beginning) with the entry overlay, the
   *  main job running, parked or resumable (cancelled: its late replies and
   *  continues are no one's), a finished result with its context and the earlier preview's
   *  verdict — no contact, coverage or tint comes back. Its end starts the
   *  idle check under its own contract (the interp watcher reads the hold);
   *  that check proves nothing of this run. */
  function _colEnterNotChecked(key: string) {
    emitTelemetry("collision.run_not_checked", { key, start_line: runBasis.value?.startLine ?? null,
      had_result: !!collisionResult.value, busy: collisionBusy.value, resumable: collisionResumable.value,
      side: !!_colSide, run_check: !!collisionRun.value });
    _colRunLog.push(`not checked ${runBasis.value?.startLine ?? "?"}`);
    clearTimeout(_colAutoTimer);
    _colAutoPending = false;
    clearTimeout(_colDriftTimer);
    _colDriftWaiting = false;
    clearTimeout(_colSettleTimer);
    collisionRun.value = null;
    collisionRunSide.value = null;
    collisionRunSideState.value = null;
    _colDropEntry();
    cancelCollisionCheck();
    collisionResult.value = null;
    collisionTrack.value = null;
    collisionPrevious.value = null;
    _colPendingTrack = null;
    // the check's context too (P6-e): a text that arrives in the run adds its
    // program header to no card — the cache drops what no context binds
    collisionContext.value = null;
    _colPendingCtx = null;
    emit("collision-lines", null);
    _updateClashTint(null, null);
    _colHeldByRun = true;
  }
  watch(_runNotCheckedKey, (k, old) => { if (k && k !== old) _colEnterNotChecked(k); });
  watch(connected, (c) => { if (!c) _discardRunCheck("connection"); });
  watch(() => status.value?.data?.interp_state, (st, prev) => {
    // The run ended (or was aborted): a check during it stops; the full check
    // on the state now follows (plan 3a: idle starts it as before).
    if (st === INTERP_IDLE && collisionRun.value) {
      _discardRunCheck("idle");
      collisionPrevious.value = null;
      _colScheduleAuto();
      return;
    }
    // The run ended: a result it kept (plan 2) whose basis is not the state
    // now is re-checked — the next start begins from here.
    if (st === INTERP_IDLE && prev != null && prev !== INTERP_IDLE && _colBasis
        && (collisionResult.value || collisionBusy.value || collisionResumable.value)
        && !sameCheckInputs(_colBasis, _liveCheckBasis())) _colOnInputChange();
    if (st === INTERP_IDLE && _colHeldByRun) _colScheduleAuto();
    // back to idle: the interpreter synched its parameters — G30 may have moved
    if (st === INTERP_IDLE && prev != null && prev !== INTERP_IDLE) refreshG30();
  });

  // Live WCS or tool dims changed: current results are stale — clear them
  // honestly and re-run (debounced; touch-off sequences change several
  // values in quick succession).
  function _colOnInputChange(st?: any) {
    timeSpan("col_cancel", () => _colOnInputChangeNow(st));
  }
  function _colOnInputChangeNow(st?: any) {
    _colInputsRev.value++;   // the card's "changed since" (step 4 plan 1c)
    // A run in progress changes these itself (an early G92, its M6): the
    // result stays with the basis it was built from (plan „Prüfung im Lauf“
    // 2) — decided on the SAME status frame as the change; the end of the
    // run compares that basis with the state then (the interp watcher).
    if (st && _runInProgress(st)) return;
    if (!collisionResult.value && !collisionBusy.value && !collisionEntry.value && !_colSide) return;
    cancelCollisionCheck();
    collisionResult.value = null;
    collisionTrack.value = null;
    _colDropEntry();
    emit("collision-lines", null);
    _updateClashTint(null, null);
    _colScheduleAuto();
  }

  // A verified tool basis not yet on screen (VP-I23): the sweep's findings
  // belong to the old basis — gone now, and the sweep starts again when the
  // payload decoded at the new basis lands (the viewerGcode watcher below).
  watch(previewBasisPending, (pending) => {
    if (!pending) return;
    cancelCollisionCheck();
    clearTimeout(_colAutoTimer);
    _colAutoPending = false;
    collisionResult.value = null;
    collisionTrack.value = null;
    _colDropEntry();
    emit("collision-lines", null);
    _updateClashTint(null, null);
  });

  // A new program (or unload) invalidates results — never show stale clashes.
  // A preview published DURING a run (the mid-run table parse): the earlier
  // preview's verdict stays NAMED, without its marks, counts or jumps (plan 1c
  // „bisherige Vorschau“), until a check of the displayed preview begins.
  watch(viewerGcode, (g, old) => {
    if (collisionRun.value && g?.publishedVersion !== collisionRun.value.version) collisionRun.value = null;
    const prev = collisionResult.value;
    // one LOAD (P2b-F1-2): the same identity, never the path — null never matches
    const sameLoad = !!g && !!old && !!g.programId && g.programId === old.programId && g.file === old.file;
    collisionPrevious.value = prev && sameLoad && _runInProgress(status.value?.data)
      ? _colPreviousOf(prev, old!.publishedVersion ?? null)
      : (sameLoad ? collisionPrevious.value : null);
    cancelCollisionCheck();
    collisionResult.value = null;
    collisionTrack.value = null;
    _colDropEntry();
    emit("collision-lines", null);
    _updateClashTint(null, null);
    _colScheduleAuto();
  });
  watch(machineReady, (ready) => {
    if (ready && !collisionResult.value) _colScheduleAuto();
  });

  function createDiagnostics() {
    return {
      checkTimerPending: () => _colAutoPending,
      // Collision findings on the swept track without a model that collides
      // (`frac` = a place on the track's axis): the layout spec measures the
      // findings row with them (review round 7, UI-DI15). Needs a finished
      // sweep; a program change drops them with the result.
      setCollisionShards: (n: number | null) => { _colMaxShards = n ?? undefined; },
      // The measurement's lifted runaway backstop (checks-through, decisions
      // deviation 15): a positive integer for every main request from now
      // on, null = the sweep's own limit again. Nothing else sets it.
      setCollisionMaxSamples: (n: number | null) => {
        if (n !== null && !(Number.isInteger(n) && n > 0)) throw new Error("setCollisionMaxSamples: a positive integer or null");
        _colMaxSamplesDiag = n ?? undefined;
      },
      getCollisionMaxSamples: () => _colMaxSamplesDiag ?? null,
      // The phase proof's seams (plan checks v3 §3, e2e/phaseProof.ts): every
      // main check carries the witness (idle ones too), the driver issues a
      // witness tick on the ONE counter the heartbeat's ticks use, and the
      // witness log holds what the evaluator binds — ticks with their issue
      // time, words and compute ends with their receipt (page clock), the
      // model words (instance ↔ shard), the results' receipt.
      setCollisionWitness: (on: boolean) => { _colWitnessAll = on; },
      // The start admission (plan checks v3 §2): open or not, what is
      // owed, the refusals by path, the logical job owned.
      getStartGate: () => ({ admitted: startAdmitted(), owed: _colStartOwed, continueOwed: _colContinueOwed,
                             refused: { ..._colGateRefused }, job: _colJob }),
      getWitnessLog: () => ({ ticks: _colWitLog.ticks.slice(), words: _colWitLog.words.slice(), ends: _colWitLog.ends.slice(),
                              models: _colWitLog.models.slice(), results: _colWitLog.results.slice() }),
      clearWitnessLog: () => { for (const a of Object.values(_colWitLog)) a.length = 0; },
      // The shown sweep's shape: how many workers swept it (the parallel
      // sweep), what it found and left out.
      // The contact tables held here (round B2): per request and generation
      // the rows, the pairs named, the deltas; the memory they take.
      /** Every kind of question of the published main view, each timed —
       *  the worst of its kind in ms (Codex R158's budget measurement): a
       *  target's words, its key where it stood, moved and anywhere, the
       *  steps, the tint, a line's mark, the list's window, a gone key. */
      timeContactQueries: () => {
        const trk = collisionTrack.value, sv = trk ? _contacts.viewOf(trk) : null;
        if (!sv) return null;
        const v = sv.view, out: Record<string, number> = {}, end = sv.derived?.axisEnd ?? 1;
        const t = (k: string, f: () => unknown) => { const t0 = performance.now(); f(); const ms = performance.now() - t0; out[k] = Math.max(out[k] ?? 0, Math.round(ms * 100) / 100); };
        const step = Math.max(1, Math.floor(v.n / 64));
        for (let i = 0; i < v.n; i += step) {
          t("target", () => targetAt(v, i, sv.lineAt));
          const key = targetKey(v, i), pos = targetPos(v, i);
          t("key where it stood", () => findKey(v, key, pos)); t("key moved", () => findKey(v, key, pos + end / 3)); t("key anywhere", () => findKey(v, key));
          t("next", () => indexAfter(v, pos, { key, pos }));
        }
        for (let s = 0; s < 64; s++) {
          const x = (s / 64) * end;
          t("tint", () => tintAt(v, x)); t("mark", () => lineMark(v, s, [[x, x + end / 64]], sv.lineAt)); t("next from a position", () => indexAfter(v, x, null));
        }
        t("window of 400", () => targetWindow(v, v.n >> 1, 400, sv.lineAt));
        t("key gone", () => findKey(v, "C0|999999|0"));
        return { targets: v.n, ms: out };
      },
      getContacts: () => {
        const one = (id: number) => {
          const tb = _contacts.tablesOf(id), cur = tb?.pub ?? null, held = tb?.held ?? null;
          const rows = (t: typeof cur) => t ? t.stores.reduce((a, st) => ({ episodes: a.episodes + st.episodes.rows,
            intervals: a.intervals + st.intervals.rows, gaps: a.gaps + st.gaps.rows }), { episodes: 0, intervals: 0, gaps: 0 }) : null;
          return cur ? { id, generation: cur.generation, shards: cur.stores.length, pairs: cur.pairs?.length ?? 0,
                         deltas: cur.deltas, rows: rows(cur), held: held ? { generation: held.generation, rows: rows(held) } : null } : null;
        };
        // the shown side results' tables too (Codex R147 VP-I106), and every
        // request held
        return { main: one(_colReqId), side: _colSide ? one(_colSide.id) : null,
                 entry: collisionEntry.value ? { id: collisionEntry.value.id, tables: one(collisionEntry.value.id) } : null,
                 runSide: collisionRunSide.value ? { id: collisionRunSide.value.id, tables: one(collisionRunSide.value.id) } : null,
                 ids: _contacts.ids(), stats: _contacts.stats(), dropped: _contacts.dropped, ...(_contactsLog),
                 passes: _contacts.passes, discards: _contacts.discards, publications: _contacts.version, lastPassMs: _contacts.lastPassMs,
                 running: _contacts.running, pending: _contacts.pending, phase: _contacts.phase, longestStepMs: _contacts.longestStepMs.slice() };
      },
      // A request's contact rows by name (round B3): the shown result's, or
      // the request in flight's.
      getContactRows: (which: "result" | "main" = "result") => {
        const id = which === "main" ? _colReqId : (_colResultReq ?? _colReqId);
        const cur = _contacts.tablesOf(id)?.pub ?? null;
        if (!cur) return null;
        return cur.stores.flatMap(st => {
          const E = st.episodes, I = st.intervals, out = [];
          for (let e = 0; e < E.rows; e++) {
            const ivs: number[][] = [];
            for (let iv = E.get(e, "firstIv"); iv !== NONE; iv = I.get(iv, "next")) ivs.push([I.get(iv, "enter"), I.get(iv, "exit"), I.get(iv, "flags")]);
            out.push({ pair: cur.pairs?.[E.get(e, "pair")] ?? [String(E.get(e, "pair")), ""], flags: E.get(e, "flags"), onset: E.get(e, "onset"),
                       end: E.get(e, "end"), closeAt: E.get(e, "closeAt"), closeDist: E.get(e, "closeDist"), ivs });
          }
          return out;
        });
      },
      // Hold the main sweep — the TEST seam's hold, the only one there is
      // (operator 2026-11-26: no product path pauses a check). It lives
      // like the former re-parse hold: kept through a stop (the stop parks
      // at once), a park and continue, the pool and its fall back, released
      // only by setSweepHold(false) (plan checks v2 §1.2; round B2's guard:
      // a side run finishing while the main one still sends its tables).
      setSweepHold: (on: boolean) => {
        _diagHold = on;
        _colSetPaused(on);
      },
      getSimulationWork: () => ({ worker: !!_colWorker, busy: collisionBusy.value, result: !!collisionResult.value,
                                  run: !!collisionRun.value, scheduled: _colAutoPending }),
      getCollisionSummary: () => {
        const r = collisionResult.value;
        if (!r) return null;
        // what it found: the published view's targets — its touch
        // intervals and near misses (step 4 package 2, C2: a result
        // carries no records)
        const sv = contactViewFor(collisionTrack.value);
        const onsets = sv ? Array.from({ length: sv.view.n }, (_, i) => targetAt(sv.view, i, sv.lineAt).line) : [];
        return { shards: r.shards ?? 1, hits: onsets.length, pairCount: r.pairCount, pairsPrescreened: r.pairsPrescreened,
          staticContacts: r.staticContacts.length, truncated: r.truncated, sweepMs: r.sweepMs, samples: r.samples,
          onsets, uncertified: r.uncertified };
      },
      // The basis the last main sweep was built from (plan „Prüfung im
      // Lauf“ 1c): kind, run, the inputs it read.
      getCollisionBasis: () => (_colBasis ? JSON.parse(JSON.stringify(_colBasis)) : null),
      // The checks during runs, in order (plan 3), and the result's range.
      getRunCheckLog: () => _colRunLog.slice(),
      // P6-e: the proven text on the page (its identity and version), the
      // text's state, and the publication of the check the bar shows
      getHeaderText: () => ({ state: gcodeTextState.value,
        proven: gcodeShownText.value ? { programId: gcodeShownText.value.programId, version: gcodeShownText.value.version } : null,
        shownCheck: colShown.value?.context ? { ...colShown.value.context.program } : null }),
      getCollisionRequestMeta: () => (_colReqMeta ? { ..._colReqMeta } : null),
      getCollisionStopped: () => (collisionStopped.value ? { ...collisionStopped.value } : null),
      getCollisionHoldLog: () => _colHoldLog.slice(),
      getDriftWait: () => ({ waiting: _colDriftWaiting, why: _colDriftWhy, since: _colDriftWait?.since ?? null,
                             gen: _colDriftWait?.gen ?? null, round: _colDriftWait?.round ?? null, now: performance.now() }),
      // Main checks started, and whether one runs, waits parked, or has a
      // result (VP188-02 E1: the check waits at the re-parse hold).
      getCollisionActivity: () => ({ starts: _colStarts, busy: collisionBusy.value,
        resumable: collisionResumable.value, result: !!collisionResult.value, progress: collisionProgress.value }),
      getCollisionRange: () => (collisionResult.value?.range ? { ...collisionResult.value.range,
        boundary: (collisionResult.value.boundaryContacts ?? []).length } : null),
      // The earlier preview's verdict, kept named while a run goes on (1c).
      getCollisionPrevious: () => (collisionPrevious.value ? { ...collisionPrevious.value } : null),
      // The result's `uncertified` note alone (Codex R87 VP-I46: a body
      // left out must stay visible whatever else the result says).
      setCollisionNote: (note: string | null) => {
        const r = collisionResult.value;
        if (!r) return false;
        collisionResult.value = { ...r, uncertified: note };
        return true;
      },
      // The result's start-dependent beginning alone (operator 2026-10-31:
      // the bar's coverage after the check names only what was checked).
      setCollisionStartDependent: (sd: CollisionResult["startDependent"] | null) => {
        const r = collisionResult.value;
        if (!r) return false;
        collisionResult.value = { ...r, startDependent: sd ?? undefined };
        return true;
      },
      // Made-up findings over the result on screen: a point contact per hit
      // in the middle of its line's first move, or at `frac` of the track
      // (its line is then the track's there) — a possible one, a near miss
      // `near` mm apart, one the program starts in.
      setCollisionHits: (hits: { line: number; frac?: number; rapid?: boolean; possible?: boolean; near?: number; atStart?: boolean; ordinal?: number }[]) => {
        const r = collisionResult.value, t = collisionTrack.value;
        if (!r || !t || !t.count) return false;
        const end = t.cum[t.count - 1]!;
        // A model without moving pairs (the layout mock's) reads "No moving
        // pairs" whatever the hits say — a collision implies a pair.
        const placeOf = (h: { line: number; frac?: number }) => {
          if (h.frac !== undefined) return h.frac * end;
          const span = lineSpanCum(t, h.line);
          return span ? (span[0] + span[1]) / 2 : NaN;
        };
        const at = hits.map(placeOf);
        if (at.some(c => Number.isNaN(c))) return false;
        collisionResult.value = { ...r, pairCount: Math.max(1, r.pairCount) };
        // ...and the tables the views read (round B3): a point contact per
        // hit, at its place on the track — its line is the track's there
        if (_colResultReq === null) return false;
        const st = new ContactStore(_colResultReq, 0);
        hits.forEach((h, k) => {
          const c = at[k]!, near = (h.near ?? 0) > 0;
          const ep = st.episodes.append({ pair: 0, ordinal: h.ordinal ?? k, flags: (h.rapid ? EP_RAPID : 0) | (h.atStart ? EP_AT_START : 0),
                                          onset: c, end: c, closeAt: c, closeDist: near ? h.near! : 0, firstIv: NONE, ivCount: near ? 0 : 1 });
          if (near) return;
          st.episodes.set(ep, "firstIv", st.intervals.append({ episode: ep, enter: c, exit: c,
            flags: IV_ENTER_DECIDED | IV_EXIT_DECIDED | (h.possible ? IV_POSSIBLE : 0), next: NONE, witness: c, freeAt: NaN }));
        });
        _contacts.inject(_colResultReq, [st], [["tool", "table"]], x => x.copy());
        _colKick(true);
        return true;
      },
    };
  }

  function dispose() {
    clearTimeout(_colAutoTimer);
    _colAutoPending = false;
    clearTimeout(_colDriftTimer);
    clearTimeout(_colSettleTimer);
    clearTimeout(_colFullTimer);
    clearTimeout(_contactsTimer);
    _colWorker?.terminate();
    _colWorker = null;
    _colProgressEnd();
  }

  return {
    collisionBusy, collisionProgress, collisionRunNotChecked, contactsVersion,
    colShown, collisionHeader, onTimelineColumns, contactViewFor,
    runEntryCheck, _colInvalidate, _colTick, _colOnInputChange,
    _colScheduleAuto, _runInProgress,
    createDiagnostics, dispose, contactStats: () => _contacts.stats(),
  };
}
