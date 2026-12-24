<script setup lang="ts">
// Program-scrub / SIMULATION bar (offline dry run, stages 2+3). Overlaid
// along the bottom of the 3D viewer.
//
// Simulation is an EXPLICIT mode (simMode.ts): while active, the model poses
// along the loaded program instead of the live machine — an intentionally
// wrong display — so every machine-action gate is closed (permissions.ts
// SIM_GATES), including Machine On. Entry requires the machine to be OFF and
// the interpreter idle; exit is the Exit button or one of the auto-exits
// (program run start, program change, machine powered on elsewhere, real
// joint motion as a backstop). ThreeViewer shows the .simBanner while active.
import { computed, markRaw, onMounted, onUnmounted, ref, shallowRef, watch, watchEffect } from "vue";
import { status, viewerGcode, viewerInit, gcodeContent, coordBasis } from "./lcncWs";
import { shownPreviewInvalid } from "./previewValidity";
import { clearWithheld } from "./coordBasisView";
import { INTERP_IDLE } from "./lcnc";
import { simMode } from "./simMode";
import { simulationOn } from "./defaults";
import { timeSpan } from "./viewerPerf";
import {
  sampleTrack, jointsForSample, buildEntryTrack,
  displayLineForPoint, atTrackEnd, lineRunAround,
  programEndLine,
  type ScrubSample,
} from "./viewer/scrubTrack";
import { runLineState, subExecState } from "./trackHighlight";
import { publishSubExec, runCum, runOffPath, runStartPos, spanAtOrAfterLine, toolChangeLines, wcsOf } from "./viewer/runDisplay";
import { specFromWire } from "./viewer/kins";
import { epochTermsFor, epochWcsList, usedWcsRowsKey, type WcsTableRow } from "./viewer/wcsEpochs";
import { twpPlaneForSample } from "./viewer/twpPlaneFrame";
import { isNearMiss } from "./viewer/clashTargets";
import { boundaryStretches, contactBands, displayLineAt, startTargets, targetAt, undecidableNote, viewCounts, type LineAt } from "./viewer/contactView";
import type { ShownContacts } from "./viewer/shownContacts";
import { wordsOfCounts } from "./viewer/sweepWords";
import { mapAcrossEntry, sampleCum, type NavSelection } from "./viewer/findingNav";
import { toolChangeLinesFromText } from "./viewer/toolChangeScan";
import type { WcsTerms } from "./viewer/partFrame";
import type { ScrubTrack } from "./ws/bulkData";
import type { CollisionResult } from "./viewer/collision";
import { mergedSweptFraction } from "./viewer/sweepMerge";
import { fmtElapsedAs, NO_VALUE } from "./format";
import { Ban, Play, Pause, SkipBack, Square, SquareArrowOutUpRight } from "lucide-vue-next";
import MachineSelect from "./MachineSelect.vue";
import MachineBtn from "./MachineBtn.vue";
import MachineSlider from "./MachineSlider.vue";
import { buildSimRows, limitStopOf, lineWordAt, measurementsOf, placelessLimitRows, type SimRowKind, partLabel } from "./viewer/simRows";
import { limitPlaces, type LimitTarget } from "./viewer/limitPlaces";
import { LIST_WINDOW as LIST_WINDOW_ROWS, MergedList, NO_CLASH, clashIndexOfView, clashTicks, nextTarget, stepTarget, windowCenter, windowFirst, type ClashIndex, type Pick, type SimTargets } from "./viewer/simWindow";
import { m600Events, m600ToolNotes, parseProbeBands, parseProbeNotes, parseProbeStops, probeStopTitle, toolsetterBasisLine } from "./viewer/probeStop";
import { confirmedToolsetter, toolsetterVarMap } from "./toolsetterVars";
import { simRows, simView, claimSimActions, SIM_FILTER_KINDS, SIM_SPEEDS, type SimSweepView } from "./simPanelStore";
import { beginSentence, depTimeSentence, type RunBegin } from "./viewer/startDep";
import { checkCard, type CheckContext } from "./viewer/checkContext";
import type { ToolHeaderScan } from "./viewer/programToolHeader";
import MachineToggle from "./MachineToggle.vue";

const props = defineProps<{
  // Collision sweep state, owned by ThreeViewer (it holds the machine def
  // and geometries); this bar is the control surface + scrub-to-hit.
  collisionBusy: boolean;
  collisionProgress: number;
  /** Loaded tool the sweep checks with (null num = nothing loaded). */
  sweepTool?: { num: number | null; diam: number | null;
                /** Program tools the sweep poses per segment (schema 8);
                 *  null = channel absent (loaded tool / stub throughout). */
                programTools?: Array<{ num: number; diam: number }> | null } | null;
  /** The program's own (base) sweep result — see collisionTrack. */
  collisionResult: CollisionResult | null;
  // The exact track `collisionResult` was swept on (the base track). Hit
  // cums only mean anything on THAT track — entering sim swaps in the
  // entry-extended track (every cum shifts by the entry duration), whose
  // result is `collisionEntryResult` (the entry segment's side sweep merged
  // onto the base result, 2026-09-12). The clash UI shows the result swept
  // on exactly the displayed track, else nothing.
  collisionTrack: ScrubTrack | null;
  /** The LIVE sweep-so-far while the base sweep runs (2026-09-13): unrefined
   *  hits at their discovering samples, replaced by `collisionResult` when
   *  the sweep ends or parks. Shown on `collisionPartialTrack`. */
  collisionPartial: CollisionResult | null;
  collisionPartialTrack: ScrubTrack | null;
  /** `checking`: the entry move's side sweep still runs — what it found so
   *  far (its first confirmed contact) is shown (Codex R136 VP-I93). */
  collisionEntryResult: { track: ScrubTrack; result: CollisionResult; checking?: boolean } | null;
  /** What the check on screen was computed with (step 4 plan 1c), and
   *  whether an idle check's basis is no longer the machine's state. */
  collisionContext?: CheckContext | null;
  collisionContextStale?: boolean;
  /** The program header of that context's OWN publication (P6-e): the card's
   *  tool rows name a header diameter that differs from the table's. */
  collisionHeader?: ToolHeaderScan | null;
  /** The sweep is PARKED by a rotary jog (its track is about to be re-parsed)
   *  — with the covered fraction. The partial result is in `collisionResult`
   *  (marks show); `collisionResumable` says the worker still holds it, and
   *  it continues by itself once the pose settles. */
  collisionStopped: { covered: number; reason: "motion" } | null;
  collisionResumable: boolean;
  /** The verdict of the preview shown before the one displayed now, kept
   *  while a run goes on (plan „Prüfung im Lauf“ 1c): named, nothing more. */
  collisionPrevious?: { collisions: number; text: string; complete: boolean; version: number | null } | null;
  /** The check during a run (plan „Prüfung im Lauf“ 3b–3d): its phase, where
   *  the provisional range starts, and whether the provisional result is the
   *  one on screen while the full check runs. */
  collisionRunCheck?: { phase: "provisional" | "full"; fromLine: number | null; fromCum: number | null;
                        provisionalShown: boolean;
                        /** the admission: a pinned parse for the run, or the start proof (start message) */
                        path?: "pinned" | "verified_start";
                        /** the program's start-dependent beginning in this run check (Codex R133 VP-I86) */
                        begin?: RunBegin; beginWhy?: string | null } | null;
  /** A run the collision check does not cover is in progress (P6-d0, Codex
   *  R464): a run from line N (`startLine`), or one whose start line is not
   *  proven (null). It overrides every result branch: no result, contact,
   *  mark, coverage or card of a check is shown — the slot and the tab say
   *  "not checked". The limit and tool-change marks are the program's and stay. */
  collisionRunNotChecked?: { startLine: number | null; started?: boolean } | null;
  /** The contact view of what a track shows (step 4 package 2, round B3):
   *  every finding the bar and the tab name, mark, band and step through is
   *  read from it — the result objects carry what the check covered and why.
   *  `contactsVersion` changes whenever it is rebuilt. */
  contactViewFor?: ((t: ScrubTrack | null) => ShownContacts | null) | null;
  contactsVersion?: number;
}>();

const emit = defineEmits<{
  // joints: per-JOINT machine values (null entry = keep live joint), or null
  // to return the model to the live pose. line/cum: sample position; trk:
  // the track the cum lives on (ThreeViewer gates the clash tint on it).
  // `line` is the RAW sample line (the clash tint's key — sub-relative
  // numbers are self-consistent within the drawn data);
  // `displayLine` is the per-point-trust-GATED line for the text panel
  // (W3 P4) — null = suppress (untrusted / entry / end), never raw.
  // `tlo`/`tool`: the sample's tool offset + tool number (schema 8) —
  // ThreeViewer's phase 3 subtracts the offset the joints were lifted
  // with, and the marker follows the tool; null = live.
  // `start`: the simulation stands at the program's BEGINNING — position 0
  // of a track with an entry move, nothing run (P6-b F11): a new number per
  // arrival there and per Back to start, so a return at an unchanged
  // position still brings the code view to its top; null = not there. Never
  // a line number: a null `displayLine` alone also means an untrusted line,
  // a sub's or the end without M2.
  // `back`: Back to start where position 0 is a FIRST POINT (a track
  // without an entry move — no start state there; Codex R458 MT-I32): a
  // new number per press, held while the position stays on that point —
  // the press itself, never a line: the code view brings the first point's
  // line (the gated `displayLine`) back into view; null = no such press.
  (e: "pose", joints: (number | null)[] | null, line: number | null, cum: number | null, trk: ScrubTrack | null, displayLine: number | null, plane: number[] | null, tlo: number[] | null, tool: number | null, start: number | null, back: number | null): void;
  /** A finding navigated to (limit or collision); `onRapid`: its sample is
   *  a rapid, `run`: its section in BASE-track segments (null = on the
   *  entry move) — the viewer shows that section of a hidden layer
   *  (viewer/pathReveal.ts). */
  (e: "finding", onRapid: boolean, run: [number, number] | null): void;
  /** A finding's temporary view ends: the operator moved the timeline by
   *  hand, or a jump went to a tool change (a place, not a finding). */
  (e: "manual-scrub"): void;
  /** Sim entry: the entry-extended track + the base it was built from —
   *  ThreeViewer sweeps only the ENTRY SEGMENT when the base result is
   *  current, and nothing at all when the machine sits at the first point. */
  (e: "check-entry", track: ScrubTrack, base: ScrubTrack | null): void;
  /** A sim-time input edge (the WCS rows this track re-adds): nothing is
   *  current — followed by check-entry with the rebuilt entry track. */
  (e: "cancel-check"): void;
  // the timeline's width in columns: the marks and bands are built at it with
  // the contact view (plan 3.6)
  (e: "timeline-columns", n: number): void;
  /** The bar's link: show the side pane's Sim tab (findings, check, list). */
  (e: "open-sim-tab"): void;
}>();

const st = computed<Record<string, any>>(() => status.value?.data ?? {});
const baseTrack = computed(() => viewerGcode.value?.scrubTrack ?? null);
// Base track + the ENTRY MOVE (live machine position → program first point),
// captured at sim entry — run-time-only motion no parse can know. Kept after
// exit so marks/results stay consistent; rebuilt on each entry.
// shallowRef + markRaw: a deep `ref` re-wrapped the track's nested arrays
// (frames, wcsEvents, subNames) in Vue Proxies; the collision worker post
// then threw DataCloneError ("Proxy object could not be cloned") AFTER the
// busy flag was set, pinning the Check chip at 0% for the whole sim session
// (trace: browser.error.console ×8 over two days). Nothing watches the
// track deeply — consumers react to the ref reassignment only.
const entryTrack = shallowRef<ScrubTrack | null>(null);
// the base track the entry track was built from (the time form counts an
// entry move only for its own publication, Codex R238)
let _entryBase: ScrubTrack | null = null;
const track = computed(() => entryTrack.value ?? baseTrack.value);
const running = computed(() => (st.value.interp_state ?? INTERP_IDLE) !== INTERP_IDLE);
const machineOff = computed(() => !st.value.is_enabled);
// Why a findings stop is unavailable — told at the button through the one
// explain path (design wave D1, UI-N32), not a hover title on a wrapper.
const SIM_OFF_REASON = "Machine on — power off to simulate";
/** The device's simulation switched off while the bar still stands under a
 *  press (simShown): its controls that would START the mode are closed —
 *  same place, same size — until the bar leaves (Codex R340). */
const DEVICE_SIM_OFF = "Simulation off on this device";
// M1 (Codex R585/R586 MT-I95): what the view shows of the active load is
// not current (its parse attempt failed, or it is the publication an attempt
// failed to replace) — no simulation of it (previewValidity.ts)
const PREVIEW_STOPPED = "Preview stopped — reload to retry";
const previewFailedHere = shownPreviewInvalid;
const hitNavReason = computed(() => (!simulationOn.value ? DEVICE_SIM_OFF
  : !simMode.value && !machineOff.value ? SIM_OFF_REASON : undefined));
// Visible whenever a track exists — during a real run the bar is a
// READ-ONLY display (all controls are dead via the existing gating): live
// playhead on the estimate axis, findings/tool marks as look-ahead.
const visible = computed(() => !!track.value);

const sPos = ref(0);          // scrub parameter (seconds on a time-based track)
const playing = ref(false);
// Playback speed, ×0.1 … ×100 in fixed steps — chosen beside Play
// (operator 2026-10-29: "otherwise it makes no sense"; the Sim tab shows the
// same value, simPanelStore). On a time-based track ×1 is REAL TIME; on the
// distance fallback the base pace is BASE_MM_S.
const speed = computed(() => simView.speed);
const speedChoice = computed({
  get: () => String(simView.speed),
  set: (v: string) => { simView.speed = Number(v); },
});
const BASE_MM_S = 30;

const cumMax = computed(() => {
  const t = track.value;
  return t ? t.cum[t.count - 1]! : 0;
});
// ONE time form per program version (Codex R237 SP-02): the longest time
// this publication has shown — its estimate and every displayed track, the
// entry move's included. It only grows until the next publication: the entry
// track is kept after the simulation and dropped at a run start, and the
// form must flip with neither ("0:00:00" in the bar, the Sim tab and the
// Program tab's clock alike). Sync: no displayed total is ever missed. Only
// what belongs to THIS publication counts (Codex R238): an entry move built
// from its own track — a new publication arrives while the last one's entry
// track still stands, the base watch drops it after this — and a track's end
// only when its axis is time (a distance axis is millimetres, not seconds).
const timeForm = ref(0);
let _timeFormOf: unknown = null;
watch([viewerGcode, baseTrack, entryTrack], ([g, base, entry]) => {
  const t = entry && _entryBase === base ? entry : base;
  const shown = t?.timeBased ? Math.floor(t.cum[t.count - 1]!) : 0;
  const seen = g === _timeFormOf ? timeForm.value : 0;
  _timeFormOf = g;
  timeForm.value = Math.max(seen, shown, Math.floor(g?.stats?.totalTime ?? 0));
  simView.timeForm = timeForm.value;
}, { immediate: true, flush: "sync" });
const curLine = ref(0);
const curRapid = ref(false);
// Per-point line trust + marked-sub name at the scrub position (W2 P6);
// null trust = legacy track → fall back to the wholesale flag.
const curLineOk = ref<boolean | null>(null);
const curSubName = ref<string | null>(null);
// W4: the displayed line is the sub's CALL/trigger line (readout shows
// both, e.g. "L9 (square)").
const curViaCall = ref(false);
const curDispLine = ref<number | null>(null);
const curAtEnd = ref(false);
// The start state (P6-b F11): position 0 of a track WITH an entry move is
// the program's beginning — the machine where it stands, nothing run; the
// code view shows the program's top with nothing marked. A track without
// one keeps its first point and that point's line. `_startSeq` numbers the
// arrivals: a re-pose AT the start (an offset edge, a rebuilt entry move)
// keeps the number — a hand-scrolled code view stays where it is — while
// Back to start always takes a new one (`_startAsked`). Where position 0 is
// a first point (no entry move, no start state) the press travels as its
// own number (`_back`, Codex R458 MT-I32): neither the position nor the line
// changes there, and the code scrolled away by hand must come back to that
// line — never the top, never a line the trust gate holds back.
let _startSeq = 0;
let _atStartShown = false;
let _startAsked = false;
let _backSeq = 0;
let _back: number | null = null;
// W5: the unique program-end line (M2/M30 text scan) — what the playhead
// displays when pinned at the track's terminal vertex.
const endLine = computed(() => programEndLine(gcodeContent.value));
const pct = computed(() => (cumMax.value > 0 ? Math.round((sPos.value / cumMax.value) * 100) : 0));

// Reused per-frame scratch — the sPos watcher runs at animation rate.
const _sample: ScrubSample = { px: 0, py: 0, pz: 0, pa: 0, pb: 0, pc: 0, line: 0, rapid: false, kinstype: null, frame: null, wcsEpoch: null, tlo: null, index: 0 };
const _joints: (number | null)[] = [];
// Wire kins declaration → spec, cached: specFromWire allocates, and this
// feeds the per-frame pose path — recompute only when viewer_init changes.
const _kinsSpec = computed(() => specFromWire(viewerInit.value?.kins));

/** Per-epoch WCS re-add terms (review P2): the pose, the entry inverse and
 *  the run playhead all convert program coords through the segment's OWN
 *  epoch basis (live table row / rewritten snapshot). undefined = legacy
 *  single-basis track. */
// Per-epoch raw offsets. The plane's ORIGIN is a workpiece feature, so it
// needs the epoch's g5x/g92 — NOT wcsTerms, which folds the tool offset in.
const _epochWcs = computed(() => {
  const evs = track.value?.wcsEvents;
  if (!evs?.length) return undefined;
  return epochWcsList(evs, _wcs(), st.value.wcs_table as WcsTableRow[] | undefined);
});
const _aIndex = computed(() => (viewerInit.value?.axes ?? []).indexOf("A"));

const _epochTerms = computed<WcsTerms[] | undefined>(() => {
  const evs = track.value?.wcsEvents;
  if (!evs?.length) return undefined;
  return epochTermsFor(evs, _wcs(), st.value.wcs_table as WcsTableRow[] | undefined);
});

function applyPos() {
  const t = track.value;
  if (!t || !simMode.value) return;
  sampleTrack(t, sPos.value, _sample);
  curLine.value = _sample.line;
  curRapid.value = _sample.rapid;
  curAtEnd.value = atTrackEnd(t, sPos.value);
  // Per-point trust + sub name for the sim readout (W2 P6): the sample's
  // upper track index addresses the wire trust channels directly.
  curLineOk.value = t.lineOk ? t.lineOk[_sample.index] === 1 : null;
  // Text-panel line: the ONE shared gating rule (W3 P4) — the raw sample
  // line still rides the emit for the clash tint, but GcodePanel only
  // ever sees the gated value (blank main-file lines stopped lighting,
  // scrollToLine(remap lineno) stopped firing). End state suppresses too.
  const disp = displayLineForPoint(t, _sample.index,
                                   !viewerGcode.value?.lines_untrusted);
  curSubName.value = disp.subName;
  curViaCall.value = disp.viaCall;
  curDispLine.value = disp.line;
  if (curAtEnd.value) subExecState.value = null;   // end state collapses the indent
  else publishSubExec(t, _sample.index, disp.subName);
  jointsForSample(_sample, _wcs(), viewerInit.value?.axes ?? [], _joints,
                  _kinsSpec.value, _epochTerms.value);
  // The PROGRAM's tilted plane at this sample (null unless this segment
  // establishes one). Simulation must not fall through to live machine
  // state: the model shows the program, so the overlay has to as well.
  const _ew = _sample.wcsEpoch != null ? _epochWcs.value?.[_sample.wcsEpoch] : undefined;
  const _ai = _aIndex.value;
  const _plane = (_ew && _ai >= 0 && _joints[_ai] != null)
    ? twpPlaneForSample({
        spec: _kinsSpec.value, kinstype: _sample.kinstype, frame: _sample.frame,
        g5x: _ew.g5x, g92: _ew.g92, rotationDeg: _ew.rotationDeg,
        a: _joints[_ai] as number })
    : null;
  // the start: index 0 of the ENTRY track (its entry point, line 0) — never
  // the end, never another point whose line does not show
  const atStart = !curAtEnd.value && t === entryTrack.value && _sample.index === 0;
  const start = atStart ? (_atStartShown && !_startAsked ? _startSeq : ++_startSeq) : null;
  // Back to start on a FIRST point (a track without an entry move): a new
  // number per press, kept while the position stays there
  const atFirstPoint = !curAtEnd.value && t !== entryTrack.value && _sample.index === 0;
  if (!atFirstPoint) _back = null;
  else if (_startAsked) _back = ++_backSeq;
  _atStartShown = atStart;
  _startAsked = false;
  emit("pose", _joints.slice(), _sample.line, sPos.value, t,
       curAtEnd.value ? (endLine.value ?? null) : disp.line, _plane,
       _sample.tlo ? [..._sample.tlo.xyz] : null, _sample.tlo?.tool ?? null, start, _back);
}

/** ---------- explicit mode entry / exit ---------- */
// Live-joint baseline at entry: real machine motion while simulating (only
// possible from outside this tab — its own controls are gated) exits the
// mode. 0.05 units/degrees: above servo dither, below any deliberate move.
let _baseJoints: number[] = [];
const MOTION_EXIT_THRESHOLD = 0.05;

/** The offsets the track's program coordinates convert with (viewer/runDisplay.ts). */
function _wcs() {
  return wcsOf(st.value);
}

function _buildEntryTrack() {
  timeSpan("entry_track", _buildEntryTrackNow);
}
function _buildEntryTrackNow() {
  const base = baseTrack.value;
  if (!base || !_baseJoints.length) {
    entryTrack.value = null;
    return;
  }
  // Entry labeling (W3 P3) lives in scrubTrack.buildEntryTrack — ONE
  // implementation shared with the sim-vs-actual gate harness (W6 P1).
  const g = viewerGcode.value;
  const built = buildEntryTrack(
    base, _baseJoints, viewerInit.value?.axes ?? [], _wcs(), _kinsSpec.value,
    _epochTerms.value, st.value.kins_type ?? null,
    { linear: g?.rapid_rate, rotary: g?.rot_rapid_rate, axisVmax: g?.axis_vmax, trajVmax: g?.traj_vmax });
  _entryBase = base;   // before the assignment: the sync time-form watch reads it
  entryTrack.value = built ? markRaw(built) : null;
}

function enterSim(): boolean {
  // the device's switch admits the mode — a bar still shown under a press
  // after the switch went off starts nothing (Codex R340)
  if (!simulationOn.value) return false;
  if (simMode.value) return true;
  if (previewFailedHere.value) return false;
  if (!baseTrack.value || running.value || !machineOff.value) return false;
  simMode.value = true;
  const jp = st.value.joint_pos;
  _baseJoints = Array.isArray(jp) ? [...jp] : [];
  _buildEntryTrack();
  sPos.value = 0;   // 0 = the machine's live position (entry-move start)
  applyPos();       // pose immediately — the mode announces itself
  // The entry move is the only new motion: ThreeViewer sweeps just that
  // segment against the current base result (or nothing, when the machine
  // already sits at the first point) — no full re-sweep on entry.
  if (track.value) emit("check-entry", track.value, baseTrack.value);
  return true;
}

function exitSim() {
  playing.value = false;
  if (!simMode.value) return;
  simMode.value = false;
  // The entry track STAYS after exit: the entry move is the rapid the next
  // cycle start will actually make from where the machine sits, and its
  // verdict (operator-caught 2026-09-12: a clash in sim, "clear" on exit)
  // must not vanish with the mode. It is dropped when a run starts or the
  // program changes, and REBUILT from the new pose when the machine moves
  // (the joint watcher below) — the base result keeps its own identity, so
  // keeping the entry track no longer costs a re-sweep on re-entry.
  emit("pose", null, null, null, null, null, null, null, null, null, null);
  _atStartShown = false;   // the next entry arrives at the start anew
  _back = null;
  subExecState.value = null;
}

// Pose-only watcher: programmatic sPos writes never change the mode.
watch(sPos, () => {
  if (simMode.value) applyPos();
});

// The pose depends on the live WCS — touch-off from another client while
// simulating must move the posed model. tool_offset is a pose input too
// (joint-space transform is G43-inclusive): a tool change / G43 while
// simulating must re-pose and re-check. Keyed on values so idle status
// ticks don't re-emit (render-on-demand stays effective).
const _wcsKey = computed(() => {
  const d = st.value;
  // Fixture rows are a pose input on an epoch-aware track — but ONLY the
  // rows its non-rewritten epochs actually re-add (W2 P5: the whole-table
  // stringify fired on every idle table publish and, with wcs_frames on
  // every modern payload, its epoch-aware guard was always open).
  const table = usedWcsRowsKey(track.value?.wcsEvents,
                               d.wcs_table as WcsTableRow[] | undefined);
  return `${(d.g5x_offset ?? []).join()},${(d.g92_offset ?? []).join()},${d.rotation_xy ?? 0},${(viewerGcode.value?.toolBasis ?? d.tool_offset ?? []).join()},${table}`;
});
// The pose (and the entry move's program coords) depend on the live WCS.
// While simulating, a WCS change also re-runs the sweep with the rebuilt
// entry track (outside sim, ThreeViewer's input watcher handles it).
let _wcsCheckTimer: ReturnType<typeof setTimeout> | undefined;
watch(_wcsKey, () => {
  if (entryTrack.value) _buildEntryTrack();
  applyPos();
  clearTimeout(_wcsCheckTimer);
  if (simMode.value) {
    _wcsCheckTimer = setTimeout(() => {
      if (simMode.value && track.value) {
        emit("cancel-check");
        emit("check-entry", track.value, baseTrack.value);
      }
    }, 500);
  }
});

// Auto-exits: execution starts, program changes, machine powered on
// (another client — this tab's Machine On is gated), or real joint motion.
// Keyed on the BASE track — entering sim swaps in the entry track, which
// must not itself trigger an exit.
watch(running, (r) => {
  if (!r) return;
  exitSim();
  entryTrack.value = null;   // the run's approach is real motion, followed positionally
});
watch(baseTrack, () => {
  exitSim(); entryTrack.value = null; sPos.value = 0;
  // a run's hidden start stays where it was proven (plan run-playhead B rule 7)
  if (running.value && runStartPos.value) sPos.value = runStartPos.value.cum ?? 0;
});
watch(machineOff, (off) => { if (!off) exitSim(); });
// The device's simulation switched off: the mode and the playback end NOW —
// the bar itself leaves once no press is moved by it (simShown).
watch(simulationOn, on => { if (!on) exitSim(); });
// the shown publication stopped being current (M1, R586 MT-I95 A): a running
// simulation of it ends — the playback with it
watch(shownPreviewInvalid, bad => { if (bad) exitSim(); });
// Outside sim a kept entry track built from ANOTHER pose is stale: once the
// machine has held its new pose this long, rebuild the entry move from it and
// re-check the segment (milliseconds — ThreeViewer's side sweep). Not per
// status tick: a rebuild copies the whole track. The wait begins anew when the
// machine left the pose it is held at — never with a mere status: the gateway
// sends one every 200 ms at a standstill, and no wait of 500 ms ever ended.
const ENTRY_SETTLE_MS = 500;
let _entrySettleTimer: ReturnType<typeof setTimeout> | undefined;
let _settlePose: number[] | null = null;   // where the running wait began
function _movedFrom(pose: number[], jp: unknown): jp is number[] {
  if (!Array.isArray(jp) || !pose.length) return false;
  for (let i = 0; i < jp.length; i++) {
    const base = pose[i];
    if (base != null && Math.abs((jp[i] ?? 0) - base) > MOTION_EXIT_THRESHOLD) return true;
  }
  return false;
}
watch(st, (d) => {
  const jp = d.joint_pos;
  if (simMode.value) {
    if (_movedFrom(_baseJoints, jp)) exitSim();
    return;
  }
  if (!entryTrack.value || !_movedFrom(_baseJoints, jp)) return;
  if (_settlePose && !_movedFrom(_settlePose, jp)) return;   // held there: the wait runs on
  clearTimeout(_entrySettleTimer);
  _settlePose = [...jp];
  _entrySettleTimer = setTimeout(() => {
    _settlePose = null;
    const now = st.value.joint_pos;
    if (simMode.value || running.value || !entryTrack.value || !Array.isArray(now)) return;
    _baseJoints = [...now];
    _buildEntryTrack();
    if (track.value) emit("check-entry", track.value, baseTrack.value);
  }, ENTRY_SETTLE_MS);
});

/** ---------- playback (distance-proportional, v1) ---------- */
let raf = 0;
let lastT = 0;
function tick(t: number) {
  if (!playing.value) return;
  const dt = Math.min(0.1, (t - lastT) / 1000);
  lastT = t;
  const rate = track.value?.timeBased ? speed.value : speed.value * BASE_MM_S;
  sPos.value = Math.min(cumMax.value, sPos.value + rate * dt);
  if (sPos.value >= cumMax.value) {
    playing.value = false;
    return;
  }
  raf = requestAnimationFrame(tick);
}

function togglePlay() {
  if (playing.value) {
    playing.value = false;
    return;
  }
  if (!enterSim()) return;
  if (sPos.value >= cumMax.value) sPos.value = 0;
  navSel.value = null;   // playback moves the position: no finding is shown
  applyPos();
  playing.value = true;
  lastT = performance.now();
  raf = requestAnimationFrame(tick);
}

/** Back to start (P6-b F10): the simulation's position 0 — the program's
 *  beginning, F11's start state. Play's entry rules (enterSim: the device's
 *  switch, the machine off, no run — a refusal does nothing); playback
 *  stops, no finding is shown, and the code view returns to its top even
 *  when the position already stood at 0 (a scroll by hand meanwhile): the
 *  return takes a new start number, an unchanged sPos would swallow it — on
 *  a track without an entry move a new `back` number (its first point's
 *  line comes back into view, marked; Codex R458 MT-I32). */
function backToStart() {
  if (!enterSim()) return;
  playing.value = false;
  cancelAnimationFrame(raf);
  navSel.value = null;   // the operator took the position over
  emit("manual-scrub");
  _startAsked = true;
  sPos.value = 0;
  applyPos();
}

/** A drag on the timeline PAUSES playback (operator, 2026-09-12: it used to
 *  resume from the new position the moment the drag ended). The native
 *  `input` event fires for USER changes only — the playback loop's
 *  programmatic writes never reach here. Play resumes from the scrubbed
 *  position. */
function onScrubInput() {
  navSel.value = null;   // the operator took the position over
  emit("manual-scrub");
  if (!playing.value) return;
  playing.value = false;
  cancelAnimationFrame(raf);
}

// A tool measurement the preview cannot predict (M600, payload
// `probe_unpredicted`): from there the positions — and so the time — are
// unknown; the total is the time to it, "+" says there is more.
const probeStops = computed(() => parseProbeStops(viewerGcode.value?.probe_unpredicted));
// Each measurement of the routine, bound to its call's row where the call
// line is verified (Codex R105 VP-I63); the rest is named in general.
const m600Notes = computed(() => m600ToolNotes(
  m600Events(probeStops.value, viewerGcode.value?.toollen_table, linearUnit.value,
             parseProbeNotes(viewerGcode.value?.probe_notes))));
// Position readout: elapsed/total time on a time-based track, percent on
// the distance fallback.
const posLabel = computed(() => {
  if (track.value?.timeBased) {
    // "+" too where a feed in the program's start-dependent beginning has
    // only a shortest duration, or none (parity-ef plan E7)
    const more = probeStops.value.length || track.value.depTime;
    // both in the program's form (timeForm): the readout keeps one width
    return `${fmtElapsedAs(Math.floor(sPos.value), timeForm.value)}/${fmtElapsedAs(Math.floor(cumMax.value), timeForm.value)}${more ? "+" : ""}`;
  }
  return `${pct.value} %`;
});

/** ---------- run-time display (unified timeline phase 2 + review P3) ---------- */
// The run's playhead, line and hint are made on the program's track by
// viewer/runDisplay.ts (ThreeViewer runs it — a device without the
// simulation has no timeline, and still sees its run); the bar follows it.
const motionLine = computed(() => st.value.motion_line as number | null | undefined);
// Both run sources apply at the bar's own mount too (Codex R738 MT-I196): a
// bar rebuilt during a run (the device's simulation off and on) starts at 0,
// and while the machine stands neither source changes again.
watch(runCum, c => { if (c != null && running.value && !simMode.value) sPos.value = c; }, { immediate: true });
// A start the run display guards (plan run-playhead B rule 7): the last run's
// end never stands on the bar. A proven start stands at its place; an
// unproven one shows NO position — no thumb, no time, no percent — until this
// run's first own position (runStartPos turns null, runCum governs).
watch(runStartPos, p => { if (p && running.value && !simMode.value) sPos.value = p.cum ?? 0; }, { immediate: true });
const runNoPos = computed(() => running.value && !simMode.value && runStartPos.value != null && runStartPos.value.cum == null);

// Row-1 readouts live in FIXED slots (E: the timeline is the only flexible
// item, so every content-sized sibling used to steal its width — a longer
// "L14 (g544remap)" chip or RUNNING appearing shifted the slider edge).
const lineText = computed(() => {
  // Per-point trust (W2 P6) labels the readout; a point inside a marked
  // sub shows the sub's NAME instead of a colliding line number. Legacy
  // tracks (no per-point channel) fall back to the wholesale flag.
  const trusted = !viewerGcode.value?.lines_untrusted;
  if (simMode.value) {
    const ok = curLineOk.value ?? trusted;
    // "end" mirrors "entry" (W3 P4): the terminal vertex is where the
    // track's knowledge stops — never a guessed M2 highlight. Inside an
    // attributed sub span (W4) the readout names the CALL line and the
    // sub: "L9 (square)".
    const label = curAtEnd.value ? "end"
      : !curLine.value ? "entry"
      : ok ? `L${curLine.value}`
      : curViaCall.value && curDispLine.value
        ? `L${curDispLine.value}${curSubName.value ? ` (${curSubName.value})` : ""}`
      : curSubName.value ? `(${curSubName.value})` : "···";
    return `${label}${curRapid.value ? " →" : ""}`;
  }
  // "~": the run readout is the ESTIMATE clock (parse-time feeds/rapids) —
  // feed override, accel and dwells make real elapsed differ (GcodePanel
  // shows the wall clock).
  if (running.value) {
    // Off path (a toolchange park): the playhead is frozen — say so in the
    // line slot instead of a line number (the mode chip that used to say it
    // was an 8ch slot empty outside a run).
    if (runOffPath.value) return "off path";
    const rls = runLineState.value;
    const label = rls
      ? (rls.atEnd ? "end"
        : rls.trusted ? (rls.viaCall && rls.subName
          ? `L${rls.line} (${rls.subName})` : `L${rls.line}`)
        : rls.subName ? `(${rls.subName})` : "···")
      : trusted ? `L${motionLine.value ?? 0}` : "···";
    return label;
  }
  return "";
});
const lineOffPath = computed(() => running.value && runOffPath.value);
const lineTitle = computed(() => lineOffPath.value
  ? "The machine is somewhere the program's path never goes (e.g. a toolchange park) — the playhead is frozen until it returns"
  : lineText.value);
// Position readout: ALWAYS the timer — the scrub position over the total
// ("00:00/45:00" at idle, where the scrub sits at 0; "~" marks the run
// ESTIMATE axis; the distance fallback shows a percentage). "live" used to
// sit right-aligned in a slot sized for two timestamps (operator,
// 2026-09-12: "why live and not always the timer?").
const posText = computed(() => (runNoPos.value ? "" : running.value ? `~${posLabel.value}` : posLabel.value));
// The bar's readout in two parts: where the timeline stands, and the total —
// the narrow form shows the first only (a 30 h program's "30:00:00/30:00:00"
// left the timeline 78 px at 150 %, Codex R228 SB-03); the title and the Sim
// tab keep both.
const posNow = computed(() => {
  if (runNoPos.value || !track.value?.timeBased) return posText.value;
  return `${running.value ? "~" : ""}${fmtElapsedAs(Math.floor(sPos.value), timeForm.value)}`;
});
const posRest = computed(() => (posNow.value === posText.value ? "" : posText.value.slice(posNow.value.length)));
// The time's slot is as wide as the program's WIDEST readout, built from
// what the readout shows (the program's form, the run's "~", the "+"), so
// the timeline never moves while scrubbing or when a run begins; the narrow
// form keeps the first part. Sized from the rendered text (.stable-width),
// never in ch: the 16 ch of "~h:mm:ss/h:mm:ss" left 45 px of the slot empty
// (operator 2026-10-31). The form once with EVERY digit 0…9: tabular figures
// are one advance in the font but not on screen — Chromium on Linux rounds
// "0" to 8 px and "2" to 7 at 11 px, so "~0:00:00/1:56:00" was 1 px wider
// than "~1:56:00/1:56:00" (Codex R237 SP-01). Advances add up (no kerning
// between figures), so the widest of the ten bounds every readout, whatever
// figure a browser rounds widest.
const posWidest = computed(() => {
  const form = !track.value?.timeBased ? { now: "~100 %", rest: "" } : {
    now: `~${fmtElapsedAs(timeForm.value, timeForm.value)}`,
    rest: `/${fmtElapsedAs(timeForm.value, timeForm.value)}${probeStops.value.length || track.value.depTime ? "+" : ""}`,
  };
  return "0123456789".split("").map(d => ({ now: form.now.replace(/\d/g, d), rest: form.rest.replace(/\d/g, d) }));
});
// the probe's note as before (≤ 90 characters, the audit's LONG_TITLE);
// otherwise the whole readout — the narrow form shows only its first part
const posTitle = computed(() => probeStops.value.length
  ? "The time to the tool measurement the preview cannot predict — after it unknown" : posText.value);

// Sweep progress reads as "N %" right of the timeline (checkPct; operator
// 2026-10-29 — the swept band over the track is gone), 100 % once the check
// has covered the route (operator 2026-10-31), and the clashes found so far
// show as the sweep finds them (collisionPartial); the Sim tab keeps its own
// bar. There is no
// button (2026-09-13): sweeps are open-ended and run through (operator
// 2026-11-26: no pause for a run, a re-parse, a dialog, the camera or a
// hidden tab), park on a rotary jog and resume by themselves; a sweep is
// only dropped by a superseding change (program, touch-off, tool).
const stoppedTitle = computed(() => {
  const st = props.collisionStopped;
  if (!st) return "";
  return `Paused at ${pctOf(st.covered)} — a rotary moved. Continues once it settles; the rest is unchecked.`;
});

// Sim toggle v-model: the parent-authoritative MachineToggle resets its DOM
// checkbox when the model doesn't change — so a refused entry (machine on)
// simply snaps the switch back.
const simToggleModel = computed({
  get: () => simMode.value,
  set: (on: boolean) => { if (on) enterSim(); else exitSim(); },
});

/** ---------- soft-limit violations (stage 1) in the bar ---------- */
const violations = computed(() => viewerGcode.value?.violations ?? null);
const linearUnit = computed(() => (viewerGcode.value?.stats?.unit as string) ?? "mm");
/** ---------- position-aware finding navigation ---------- */
// Targets are timeline extents [cum, cumEnd] named by a key; prev/next go
// from the finding a jump showed (by its key, while the timeline still
// stands there) or else from the CURRENT scrub position, so scrubbing
// anywhere re-anchors the navigation; both wrap around at the ends. A jump
// samples INSIDE the finding's extent — no fixed window decides whether a
// short move or a close finding is reachable (viewer/findingNav.ts, Codex
// R32 VP-I06).
interface FindingTarget { cum: number; cumEnd: number; key: string; line: number; rapid?: boolean; dist?: number; spanEndLine?: number; reentry?: boolean; entry?: boolean }
/** The finding the last jump showed and where it left the timeline. */
const navSel = shallowRef<NavSelection | null>(null);
// Its identity lives only until the timeline leaves the jump's position
// (Codex R33 VP-I08): ANY other position ends it for good — coming back to
// the same value by hand is a position, not the finding. Sync: a jump writes
// the position, then its own selection, in one task. Another displayed track
// (sim entry, a rebuilt entry move, another program) is a new binding; a
// jump sets its selection after the entry it caused. A collision result
// arriving (the entry's side sweep) changes neither and keeps it.
watch(sPos, p => { if (navSel.value && p !== navSel.value.pos) navSel.value = null; }, { flush: "sync" });
watch(track, () => { navSel.value = null; }, { flush: "sync" });


// Where the limit records stand (viewer/limitPlaces.ts, Codex R177 VP-I130):
// each record carries its origin and its violating stretches by seq — a line
// number is the raw number of the file the move ran in, no place of the
// program. Found on the BASE track, read on the displayed one (Codex R33
// VP-I05: the entry move ends at the program's first point and carries its
// line); the line is the display line at the first violating move.
const limitPlace = computed(() => limitPlaces(violations.value, baseTrack.value, track.value,
                                               !viewerGcode.value?.lines_untrusted));
const violationTargets = computed<LimitTarget[]>(() => limitPlace.value.targets);
// The code panel's marks of the same lines are viewer/runDisplay.ts's
// (limitMarks — on the program's track, with or without this bar).

// The result swept on exactly the DISPLAYED track (see the collisionTrack
// prop): the base result on the base track, the entry-overlaid one on the
// entry track, nothing otherwise. Hits are cum-sorted by the sweep.
const shownResult = computed<CollisionResult | null>(() => {
  const t = track.value;
  if (!t || props.collisionRunNotChecked) return null;
  if (props.collisionResult && props.collisionTrack === t) return props.collisionResult;
  if (props.collisionPartial && props.collisionPartialTrack === t) return props.collisionPartial;
  const e = props.collisionEntryResult;
  return e && e.track === t ? e.result : null;
});
/** The contact view of the displayed track (round B3). */
const shownView = computed<ShownContacts | null>(() => {
  void props.contactsVersion;
  if (props.collisionRunNotChecked) return null;   // P6-d0: no check's contacts
  return props.contactViewFor?.(track.value) ?? null;
});
/** The displayed track's DISPLAY line at a position (plan 1.3, C3): the
 *  view's, else the track's own — a result's metadata (a range's boundary
 *  contacts) shows before the first table does, and never by its raw line
 *  (Codex R172 VP-I126). */
const displayLineAtShown = computed<LineAt | null>(() => {
  const sv = shownView.value;
  if (sv) return sv.lineAt;
  const t = track.value;
  return t ? displayLineAt(t, !viewerGcode.value?.lines_untrusted) : null;
});
// What the displayed track IS, for the coverage wording: on the entry track
// a merged result's fraction covers the whole route (TWP-12), never "the
// program" alone.
const routeWord = computed(() =>
  baseTrack.value && track.value !== baseTrack.value ? "route (entry move + program)" : "program");
// The verdict's "why" in ONE help (design wave D1, UI-N32): how much was
// checked, what stopped it, which contacts were excluded and whether the
// guarantee holds — it used to ride four long hover titles, invisible on a
// touchscreen. The verdict words stay short.
const verdictDetail = computed<string>(() => {
  const r = shownResult.value;
  if (!r) return "";
  // Short and precise (operator, D1 live look: "nobody reads an abstract").
  const parts: string[] = [];
  const stopped = props.collisionStopped;
  if (props.collisionBusy && !provisionalOnScreen.value) parts.push("Still checking — positions refine when it ends.");
  else if (stopped && props.collisionResumable) parts.push(stoppedTitle.value);
  // a provisional check began at the run's point: where it stopped, not how much
  else if (r.truncated) parts.push(r.range
    ? `Stopped at ${pctOf(r.truncated.covered)} of the program — the rest is unchecked.`
    : `${pctOf(r.truncated.covered)} checked — the rest is unchecked.`);
  if (r.pairCount === 0) parts.push(r.uncertified ? "No part that could be checked moves against another." : "No parts move against each other — nothing to check.");
  if (clashIndex.value.n) parts.push("A stop shows the first contact (machine off).");
  // step 4 plan 1d: a start in contact is said with its pair; pairs touching
  // at rest too are the model's mounts, excluded (each one in Check basis)
  const startPairs = startPairNames.value;
  if (startPairs.length) parts.push(`The program starts in contact: ${startPairs.join(", ")}.`);
  if (r.staticContacts.length) {
    const k = r.staticContacts.length;
    parts.push(`${k} pair${k === 1 ? "" : "s"} already in contact at rest — excluded.`);
  }
  if (sweepCaveat.value) parts.push(`Not certified: ${sweepCaveat.value}.`);
  // parity-ef plan E7: the beginning stands where the machine stands — in
  // the simulation and in a run, checked or not (Codex R133 VP-I84/I86)
  const sd = r.startDependent;
  if (sd) parts.push(beginSentence(sd, props.collisionRunCheck));
  const text = parts.join(" ") || "Tool and machine parts checked against each other along the whole program.";
  // the beginning's time, from where it is only bounded or unknown (VP-I89)
  const dt = track.value?.depTime;
  return dt ? `${text} ${depTimeSentence(dt)}` : text;
});

// Reasons this sweep's no-missed-crossing guarantee does NOT hold. Null when
// it does. Both cases mean the same thing to an operator — the result is a
// sample, not a proof — so they share one marker rather than hiding one of
// them next to a green "clear".
/** The result on screen is not the running sweep's: the provisional check
 *  during a run, shown while the full one runs (Codex R116 VP-I68) — its
 *  limits are the shown result's own. */
const provisionalOnScreen = computed(() =>
  props.collisionBusy && !!props.collisionRunCheck?.provisionalShown && !!shownResult.value?.range);
const sweepCaveat = computed<string | null>(() => {
  const r = shownResult.value;
  // a live partial claims nothing yet — a shown provisional result does
  if (!r || (props.collisionBusy && !provisionalOnScreen.value)) return null;
  const why: string[] = [];
  if (r.uncertified) why.push(r.uncertified);
  // the track's undecidable inside answers — the contact tables' gaps, named
  // per pair (C2), each at its display lines — a folded source's own (VP-I125)
  const sv = shownView.value;
  for (const u of sv?.derived?.undecidable ?? []) {
    const note = undecidableNote(u, sv!.lineAt, NO_VALUE);
    if (!why.includes(note)) why.push(note);
  }
  // after a sweep worker failed the check ran again on one core; where the two
  // runs contradict each other a confirmed contact is kept and named (plan 3.5)
  const cf = shownView.value?.view.conflicts;
  if (cf?.count) {
    const at = shownView.value!.lineAt(cf.at);
    why.push(`its two runs disagree at ${cf.count} place${cf.count > 1 ? "s" : ""}${at != null ? ` (from L${at})` : ""} — kept as contact`);
  }
  if (r.coarsened) why.push("coarsened to fit the sample budget");
  if (r.truncated && r.truncated.reason !== "running" && !props.collisionResumable) {
    // a full contact table (step 4 package 2, plan 2.4): where it stopped writing
    const from = r.truncated.reason === "budget" && r.incompleteFrom != null && track.value === baseTrack.value
      ? shownView.value?.lineAt(r.incompleteFrom) ?? null : null;
    const reason = r.truncated.reason === "samples" ? "sample backstop"
      : r.truncated.reason === "budget" ? `contact tables full${from != null ? `, not checked from L${from}` : ""}` : r.truncated.reason;
    why.push(`stopped at ${pctOf(r.truncated.covered)} of the ${routeWord.value} (${reason}) — the rest is unchecked`);
  }
  return why.length ? `Clearance guarantee not certified for this sweep: ${why.join("; ")}` : null;
});
/** Covered fraction for the operator: never a rounded "0 %" for a sweep
 *  that did run — that would read as "nothing", not "very little". */
function pctOf(f: number): string {
  return f < 0.01 ? "<1 %" : `${Math.round(f * 100)} %`;
}
/** Swept fraction of the DISPLAYED track's axis — the timeline's swept band:
 *  the running progress, the parked/truncated covered part, 1 when done.
 *  Sweep values are BASE-relative (progress and the parked `covered` are
 *  base-track fractions since 2026-09-12) and are re-based past the entry
 *  segment on the entry track — EXCEPT a merged result's `truncated`, which
 *  mergeEntryResult already expresses on the merged axis (TWP-12). */
const sweptFrac = computed(() => {
  const t = track.value, b = baseTrack.value;
  if (!t || cumMax.value <= 0) return 0;
  let f: number;
  let merged = false;
  // the full check during a run behind the provisional result on screen: the
  // band is the provisional's own coverage — cut short, as far as it got
  // (Codex R116 VP-I68); the full one's progress is the Sim tab's
  if (props.collisionBusy && !provisionalOnScreen.value) f = props.collisionProgress;
  else if (provisionalOnScreen.value) {
    const r = shownResult.value!;
    f = r.truncated ? r.truncated.covered : 1;
  }
  else {
    const r = shownResult.value;
    if (!r) return 0;
    if (props.collisionStopped && props.collisionResumable) f = props.collisionStopped.covered;
    else if (r.truncated) { f = r.truncated.covered; merged = !!(b && t !== b); }
    else f = 1;
  }
  if (b && t !== b && t.count > 1) return mergedSweptFraction(f, merged, t.cum[1]!, b.cum[b.count - 1]!, cumMax.value);
  return Math.min(1, Math.max(sweptFrom.value, f));
});
/** Where the swept band begins: a provisional check during a run covers its
 *  range only — from the run's point (plan „Prüfung im Lauf“ 3c). */
const sweptFrom = computed(() => {
  if (cumMax.value <= 0) return 0;
  const r = shownResult.value, rc = props.collisionRunCheck;
  const from = r?.range ? r.range.fromCum
    : props.collisionBusy && rc?.phase === "provisional" ? rc.fromCum : null;
  return from == null ? 0 : Math.min(1, Math.max(0, from / cumMax.value));
});

// One navigation target per contact INTERVAL (a re-entry is a stop of its
// own) and per near miss, from the contact view (step 4 package 2, plan
// 4.1) — read BY INDEX (plan 4.4): the count, the marks, the list's window
// and prev/next all read the view; nothing lists every target (at the budget
// a row and a mark per target held the page for minutes). A contact carried
// across lines is one interval — the tint and the code marks show its whole
// extent.
const clashIndex = computed<ClashIndex>(() => {
  const sv = shownView.value;
  return sv ? clashIndexOfView(sv.view, sv.lineAt) : NO_CLASH;
});
/** The words' counts, from the index (once per view). */
const clashCounts = computed(() => {
  const sv = shownView.value;
  // built with the view in bounded steps and published with it (plan 3.6)
  return sv ? sv.derived?.counts ?? viewCounts(sv.view) : { collisions: 0, entryCollisions: 0, nearMisses: 0, possible: 0, startsIn: false };
});
/** The pairs the program starts in contact by (step 4 plan 1d): proven at
 *  the first pose — never the entry move's, a possible contact or a near miss. */
const startPairNames = computed<string[]>(() => {
  const sv = shownView.value;
  if (!sv) return [];
  const hs = (sv.derived?.starts ?? startTargets(sv.view)).map(i => targetAt(sv.view, i, sv.lineAt)).filter(h => !h.entry && !h.possible && !isNearMiss(h));
  return [...new Set(hs.map(h => `${partLabel(h.a)} ↔ ${partLabel(h.b)}`))];
});
/** What the tab lists and the steps reach, by kind. */
const simTargets = computed<SimTargets<LimitTarget, FindingTarget & { tool: number }>>(() => ({ clash: clashIndex.value, limit: violationTargets.value, tool: toolTargets.value }));
/** A picked target as the jump takes it. */
function targetOfPick(p: Pick): FindingTarget {
  return p.kind === "clash" ? clashIndex.value.target(p.index) : otherTargets(p.kind)[p.index]!;
}
/** A target by its key; `near` where it should be (a collision is found there). */
function targetByKey(kind: SimRowKind, key: string, near?: number): FindingTarget | null {
  if (kind !== "clash") return otherTargets(kind).find(f => f.key === key) ?? null;
  const c = clashIndex.value, i = c.find(key, near);
  return i >= 0 ? c.target(i) : null;
}


/** The entry move's length on a track built from the base (0 = the base). */
function entryLenOf(x: ScrubTrack): number {
  const b = baseTrack.value;
  if (!b || x === b || x.count < 1 || b.count < 1) return 0;
  return x.cum[x.count - 1]! - b.cum[b.count - 1]!;
}

function jumpTo(pick: FindingTarget | null, kind: SimRowKind) {
  if (!pick) return;
  const from = track.value;
  if (!enterSim()) return;
  playing.value = false;
  // The CHOSEN finding on the DISPLAYED track (Codex R32 VP-I05): entering
  // the simulation puts the entry move in front, and the pick's cum was on
  // the track before — by its key when the list already has it, else
  // re-expressed across the entry move (a finding on the entry move stays
  // on it). Never "next" again: that could pick another finding.
  const t = track.value;
  let target = pick;
  if (t && from && t !== from) {
    const moved = mapAcrossEntry(pick, entryLenOf(from), entryLenOf(t));
    target = targetByKey(kind, pick.key, moved.cum) ?? moved;
  }
  // Inside the finding's extent: its start cum is the previous move's end,
  // whose sample names the previous line and misses the contact tint.
  sPos.value = Math.min(cumMax.value, Math.max(0, sampleCum(target)));
  navSel.value = { key: target.key, pos: sPos.value };
  applyPos();
  // A tool change is a place on the timeline, not a finding: nothing of a
  // hidden layer to reveal — and the previous finding's reveal ends with the
  // jump (Codex R78 VP-I39: its move and its line stayed shown at the tool
  // change), the stored layers untouched.
  if (kind === "tool") { emit("manual-scrub"); return; }
  // The finding's SECTION (Codex R31 VP-I03): the run of its move around the
  // jumped-to segment, in BASE-track indices — the drawn streams' source
  // map addresses the base track, the entry track prepends its points. A
  // finding on the entry move itself is on nothing drawn: null.
  const b = baseTrack.value;
  let run: [number, number] | null = null;
  if (t && b) {
    const off = t.count - b.count;
    const [ra, rb] = lineRunAround(t, _sample.index);
    if (rb - off >= 1) run = [Math.max(1, ra - off), rb - off];
  }
  emit("finding", _sample.rapid, run);
}

// Tool-change events on the timeline + the next-tool countdown (ahead of
// the current position, NON-wrapping — a past change is not "next").
// Canon M6 events from the wire PLUS the text's M6 / M600 / M601 lines: a
// preview-skipped remap contributes no canon event ("T13 M600" had no mark
// — operator-caught on perfmatrix). Union by line, the wire's tool wins.
// The scan is per program text (cached), not per track.
const textToolLines = computed(() => toolChangeLinesFromText(gcodeContent.value));
// A tool-change line has no motion of its own: its timeline position is
// where the next line that has one STARTS moving (spanAtOrAfterLine — read
// on the DISPLAYED track: a change before the first motion runs before the
// entry move, at its start). A target like a finding (key T<line>, the
// extent of the move it starts): the Simulation tab lists it and a tap shows
// it. The code panel's marks of the same lines are viewer/runDisplay.ts's
// (toolMarks).
const toolTargets = computed(() => {
  const t = track.value;
  const out: Array<FindingTarget & { tool: number }> = [];
  if (!t) return out;
  for (const [line, tool] of toolChangeLines(textToolLines.value)) {
    const span = spanAtOrAfterLine(t, line);
    if (span) out.push({ cum: span[0], cumEnd: span[1], key: `T${line}`, line, tool });
  }
  return out.sort((a, b) => a.cum - b.cum);
});

/** ---------- timeline marks + extents (2026-09-12) ---------- */
// Every mark is the same tick, told apart by colour AND a glyph under the
// track — × clash, ▲ soft limit, ● tool change (operator: the dark theme's
// red and amber were hard to tell apart, and the old height tiers carried
// no meaning; "rapid" stays in the readout and the tooltip). `near` = within
// the margin but never touching. Clash last = paints on top. A violating line
// the track doesn't know (comment-line attribution edge) simply has no mark;
// the GcodePanel banner still lists it.
type MarkKind = "tool" | "limit" | "clash";
/** A glyph's width on the timeline (the 9 px lucide glyph and a pixel apart). */
const GLYPH_PX = 10;
const marks = computed(() => {
  const max = cumMax.value;
  const out: Array<{ pct: number; kind: MarkKind; near: boolean; glyph: boolean }> = [];
  if (max <= 0) return out;
  const pctOfCum = (c: number) => Math.min(100, (c / max) * 100);
  // a tick per occupied column; a glyph at most one per glyph width of its
  // kind — packed one per column they ran together into a red line under the
  // track (operator 2026-10-20); the ticks and bands keep every finding
  const add = (kind: MarkKind, xs: Iterable<{ pct: number; near: boolean }>) => {
    let last = -Infinity;
    for (const x of xs) {
      const px = (x.pct / 100) * bandCols.value, glyph = px - last >= GLYPH_PX;
      if (glyph) last = px;
      out.push({ pct: x.pct, kind, near: x.near, glyph });
    }
  };
  add("tool", toolTargets.value.map(x => ({ pct: pctOfCum(x.cum), near: false })));
  add("limit", violationTargets.value.map(x => ({ pct: pctOfCum(x.cum), near: false })));
  // one mark per occupied column of the timeline, never one per target (plan 4.4)
  const sv = shownView.value;
  add("clash", sv?.derived?.ticks ?? clashTicks(clashIndex.value, bandCols.value, max));
  return out;
});
// Extent bands (timeline percentages): where a soft-limit line runs (warn)
// and where contact persists (danger — every record's refined intervals,
// continuations included, so the whole extent paints; red after yellow in
// DOM order = red wins). Near-misses have no extent. Merged per kind so
// overlapping records don't stack their tint.
function mergeSpans(spans: Array<[number, number]>): Array<[number, number]> {
  spans.sort((a, b) => a[0] - b[0]);
  const out: Array<[number, number]> = [];
  for (const sp of spans) {
    const last = out[out.length - 1];
    if (last && sp[0] <= last[1]) last[1] = Math.max(last[1], sp[1]);
    else out.push([sp[0], sp[1]]);
  }
  return out;
}
const limitBands = computed(() => {
  const max = cumMax.value;
  if (max <= 0) return [];
  // each violating stretch of every record — never the entry move, never a
  // called file's line of that number (limitPlaces)
  return mergeSpans(limitPlace.value.bands.map(([a, b]) => [(a / max) * 100, (b / max) * 100]));
});
// Contact bands at the timeline's own resolution (plan 4.3): a column per
// CSS pixel of the thumb's travel — a contact narrower than a pixel keeps
// its column; never the source of a count or a step.
const sliderWrap = ref<HTMLElement | null>(null);
const bandCols = ref(1024);
let _bandRO: ResizeObserver | null = null;
function measureBandCols() {
  const el = sliderWrap.value;
  if (!el) return;
  const thumb = parseFloat(getComputedStyle(el).getPropertyValue("--range-thumb")) || 0;
  bandCols.value = Math.max(1, Math.floor(el.clientWidth - thumb));
}
watch(bandCols, n => emit("timeline-columns", n), { immediate: true });
onMounted(() => {
  if (typeof ResizeObserver !== "undefined") {
    _bandRO = new ResizeObserver(measureBandCols);
    watch(sliderWrap, (el, old) => { if (old) _bandRO?.unobserve(old); if (el) { _bandRO?.observe(el); measureBandCols(); } }, { immediate: true });
  }
});
onUnmounted(() => _bandRO?.disconnect());
const clashBands = computed(() => {
  const sv = shownView.value, max = cumMax.value;
  if (!sv || max <= 0) return [] as Array<[number, number]>;
  // built with the view (plan 3.6); at another axis end the fractions are the view's own
  const bands = sv.derived && sv.derived.axisEnd === max ? sv.derived.bands : contactBands(sv.view, bandCols.value, max);
  return bands.map(([a, b]) => [a * 100, b * 100] as [number, number]);
});

onUnmounted(() => {
  cancelAnimationFrame(raf);
  clearTimeout(_wcsCheckTimer);
  clearTimeout(_entrySettleTimer);
  exitSim();
});

// ─── The Simulation tab (operator 2026-10-05) ───────────────────────────
// The bar keeps Sim, play, the timeline and the time; the findings, the
// collision check and the speed live in the side pane's Simulation tab. Its
// list is built from THIS component's targets and its actions are this
// component's jumps (simPanelStore.ts), so the marks, the list and prev/next
// are one navigation. The bar has no compact form any more: nothing in it
// changes its width with the content.
function otherTargets(kind: "limit" | "tool"): FindingTarget[] {
  return kind === "limit" ? violationTargets.value : toolTargets.value;
}
/** The first point of the displayed track a move ends beyond the joint
 *  window at — the first predicted limit crossing, not where the run stops
 *  (simRows markLimitStop; Codex R96/R97 VP-I55). Null without the
 *  gateway's flags. */
const limitStop = computed(() => limitStopOf(track.value));
// The predicted tool measurements on the displayed track: every row after
// one's trip point is conditional on it (parity-ef plan F3).
const measurements = computed(() => measurementsOf(track.value,
  parseProbeBands(viewerGcode.value?.probe_bands).map(b => b.line)));
// The list is a WINDOW of the filter's kinds (plan 4.4): at most
// LIST_WINDOW rows around the shown row, else the next one ahead. Where it
// begins is a number that changes only when that row comes near the
// window's edge — the rows are built then, never per frame.
const listKinds = computed(() => SIM_FILTER_KINDS[simView.filter]);
const mergedList = computed(() => new MergedList(simTargets.value, listKinds.value));
let _winFirst: number | null = null;
// another filter: a window of its own, centred afresh
watch(listKinds, () => { _winFirst = null; }, { flush: "sync" });
const winFirst = computed(() => {
  const m = mergedList.value;
  _winFirst = windowFirst(m.total, windowCenter(m, listKinds.value, sPos.value, navSel.value), _winFirst);
  return _winFirst;
});
const rowsNow = computed(() => {
  const m = mergedList.value, first = winFirst.value, part = m.slice(first, first + LIST_WINDOW_ROWS);
  const rows = buildSimRows({
    clash: part.clash, limit: part.limit, tool: part.tool,
    unit: linearUnit.value,
    timeBased: !!track.value?.timeBased, axisEnd: cumMax.value, timeForm: timeForm.value,
    stop: limitStop.value,
    toolNotes: m600Notes.value.byLine,
    measurements: measurements.value,
  });
  // the records with no place close the list (Codex R177 answer 1): no
  // position, so no place among the others — after the last window's rows
  const placeless = listKinds.value.includes("limit") ? placelessLimitRows(limitPlace.value.placeless, linearUnit.value) : [];
  const atEnd = first + rows.length >= m.total;
  return { rows: atEnd ? [...rows, ...placeless] : rows, before: first,
           after: m.total - first - rows.length + (atEnd ? 0 : placeless.length) };
});
// (a FUNCTION source: what throws in one is caught where the bar's parent runs
// it — a computed given as the source threw through the whole page's update)
watch(() => rowsNow.value, r => { if (!r) return; simRows.value = r.rows; simView.window = { before: r.before, after: r.after }; }, { immediate: true });
// Per frame while playing, but it only CHANGES where the playhead passes a
// target — the tab re-renders then, not per frame.
const nextKeyNow = computed(() => nextTarget(simTargets.value, SIM_FILTER_KINDS.all, sPos.value)?.key ?? null);
/** What the collision check has done, in the tab's words. */
const sweepView = computed<SimSweepView | null>(() => {
  // a run the check does not cover (P6-d0): no check is this run's — before
  // every branch, a lagging busy flag or "No moving pairs" included
  if (props.collisionRunNotChecked) return null;
  const r = shownResult.value;
  if (!r && !props.collisionBusy) return null;
  // ONE line, three statements (step 4 plan 1a): the RESULT by kind — a
  // collision, a near miss (never called one), a possible contact, the entry
  // move's apart, a start in contact —, the COVERAGE, the CAVEATS (records
  // the cap left out; the "*" beside it). "Clear" only for a check that has
  // ended: never while it runs ("No contact so far"), never for a part.
  // The parts go to the tab apart, so it can shorten the result and keep the
  // coverage (Codex R136 VP-I94).
  const n = clashIndex.value.n;
  const fw = wordsOfCounts(clashCounts.value);
  const findTone = fw.danger ? "danger" : "warn";
  const startsIn = fw.startsIn ? " · starts in contact" : "";
  const result = (none: string, running = false) =>
    n ? `${fw.text}${running ? " so far" : ""}${startsIn}` : running ? "No contact so far" : none;
  const tools = sweepToolSentence.value;
  const detail = (r ? verdictDetail.value + " " : "") + tools;
  const caveat = !!sweepCaveat.value;
  type Tone = SimSweepView["tone"];
  // the coverage in the fewest words — the tab's last form keeps the count,
  // and the check's state (Codex R137 VP-I94)
  const shortCov = (cov: string) => cov
    .replace(/^checked in full$/, "in full").replace(/^checked to the end$/, "to the end")
    .replace(/^(.+%) checked$/, "$1").replace(/^provisional from (.+), stopped at (.+%)$/, "from $1, $2")
    .replace(/^provisional from /, "from ").replace(/^(stopped|paused) at /, "$1 ")
    .replace(/^start still checking$/, "start checking").replace(/^start not checked$/, "start unchecked")
    .replace(/^entry move still checking$/, "entry checking");
  /** One view: the result, the coverage and both
   *  joined; `short` the result as a count. */
  const view = (state: SimSweepView["state"], frac: number, tone: Tone, cav: boolean, det: string,
                res: string, cov: string, label?: string): SimSweepView => {
    const coverage = cov;
    // the start question's class (start message, Codex R502 MT502-03): the
    // calculation's end apart from its coverage — never "Clear" for a
    // result that checked nothing or less than the whole program
    const klass: SimSweepView["klass"] = state === "checking" || state === "paused" ? "running"
      : state === "partial" ? "restricted"
      : state === "nopairs" ? (res === "No moving pairs" ? "full-clear" : "not_checked")
      : res === "Not checked" || res === "Depends on the machine's position" ? "not_checked"
      : cov === "checked in full" && !cav ? (n ? "full-findings" : "full-clear")
      : "restricted";
    return { state, frac, tone, caveat: cav, detail: det, ...(label ? { label } : {}),
             verdict: coverage ? `${res} · ${coverage}` : res, result: res, coverage,
             coverageShort: cov ? shortCov(cov) : "",
             short: n ? `${n}${state === "done" ? "" : "…"}` : res, klass };
  };
  // No moving pair: nothing to check — unless a body was left out or lost
  // damaged facets (VP-I46, Codex R87): then "nothing to check" would hide
  // that a part could not be checked, so the view says it and is marked
  // like every result the guarantee does not cover.
  if (r && r.pairCount === 0) {
    return r.uncertified ? view("nopairs", 0, "warn", caveat, detail, "Not checked", "")
      : view("nopairs", 0, "muted", false, detail, "No moving pairs", "");
  }
  const rc = props.collisionRunCheck;
  if (rc) {
    // The check during a run (plan „Prüfung im Lauf“ 3d): provisional from
    // the machine's presumed line, then in full — never "measured".
    // a pinned parse made for the run (its tool table changed) or the
    // start proof of the shown publication (start message, path 2)
    const label = rc.path === "verified_start" ? "Run check" : "Run check · tool table updated";
    const from = rc.fromLine != null ? `L${rc.fromLine}` : "the run's point";
    const runDetail = (rc.phase === "provisional" || rc.provisionalShown
      ? `Checked from ${from}, where the machine presumably is; the program's start follows in the full check. `
      : "") + boundaryDetail.value + detail;
    if (rc.phase === "provisional" && props.collisionBusy) {
      return view("checking", sweptFrac.value, n ? findTone : "muted", false, runDetail, result("", true), `provisional from ${from}`, label);
    }
    if (rc.provisionalShown) {
      const stop = r?.truncated ? `, stopped at ${pctOf(r.truncated.covered)}` : "";
      return view("checking", props.collisionProgress, n ? findTone : "muted", !!sweepCaveat.value, runDetail,
        result("No contact"), `provisional from ${from}${stop}`, label);
    }
    if (props.collisionBusy) {
      return view("checking", sweptFrac.value, n ? findTone : "muted", false, runDetail, result("", true),
        `${pctOf(sweptFrac.value)} checked`, label);
    }
    // The program's start-dependent beginning (plan E7, Codex R133 VP-I86):
    // a run check covers it only with its bound side result merged — the
    // shown result then names no `startDependent`. Still sweeping, or with
    // no start to bind it to: never "checked in full"; dependent to its
    // end: never "Clear".
    const sd = r?.startDependent;
    if (r && sd && !r.truncated && !r.range) {
      if (rc.begin === "checking") {
        return view("checking", sweptFrac.value, n ? findTone : "muted", caveat, runDetail, result("No contact"), "start still checking", label);
      }
      return sd.whole && !n
        ? view("done", 1, "warn", caveat, runDetail, sd.unbound ? "Not checked" : "Depends on the machine's position", "", label)
        : view("done", 1, n ? findTone : "warn", caveat, runDetail, result("Clear"), "start not checked", label);
    }
    // "checked in full" only for a full sweep that is neither cut short nor
    // uncertified — a finished worker alone is no full check (Codex R115)
    if (r && !r.truncated && !r.range) {
      return view("done", 1, n ? findTone : "ok", caveat, runDetail, result("Clear"), caveat ? "checked to the end" : "checked in full", label);
    }
    if (r?.range) {
      // a provisional result with no full check behind it: still provisional
      return view("partial", sweptFrac.value, n ? findTone : "warn", caveat, runDetail, result("No contact"), `provisional from ${from}`, label);
    }
    if (r?.truncated) {
      const cov = props.collisionStopped && props.collisionResumable ? props.collisionStopped.covered : r.truncated.covered;
      return view("partial", sweptFrac.value, n ? findTone : "warn", caveat, runDetail, result("No contact"), `stopped at ${pctOf(cov)}`, label);
    }
  }
  if (props.collisionBusy) {
    return view("checking", sweptFrac.value, n ? findTone : "muted", false, detail, result("", true), `${pctOf(sweptFrac.value)} checked`);
  }
  // the entry move's side sweep runs and has found a contact (Codex R136
  // VP-I93): shown, and said still checking
  const ec = props.collisionEntryResult;
  if (ec?.checking && r && r === ec.result) {
    return view("checking", sweptFrac.value, n ? findTone : "muted", false, detail, result("", true), "entry move still checking");
  }
  const paused = !!(props.collisionStopped && props.collisionResumable);
  const covered = paused ? props.collisionStopped!.covered : r?.truncated ? r.truncated.covered : null;
  if (covered != null) {
    return view(paused ? "paused" : "partial", sweptFrac.value, n ? findTone : "warn", caveat, detail,
      result("No contact"), `${paused ? "paused" : "stopped"} at ${pctOf(covered)}`);
  }
  // A track that is start-dependent to its end has nothing checked here: it
  // never reads "Clear" (parity-ef plan E7, Codex R122 answer 4). A start no
  // entry move can bind is checked nowhere, the simulation included: its
  // beginning is said on the bar (Codex R134 VP-I84).
  const sd = r?.startDependent;
  if (sd?.whole && !n) {
    return view("done", 1, "warn", caveat, detail, sd.unbound ? "Not checked" : "Depends on the machine's position", "");
  }
  if (sd?.unbound) {
    return view("done", 1, n ? findTone : "warn", caveat, detail, result("Clear"), "start not checked");
  }
  return view("done", 1, n ? findTone : "ok", caveat, detail, result("Clear"), caveat ? "checked to the end" : "checked in full");
});
/** The view shown — a finished check without findings on a publication
 *  whose coordinate basis is not confirmed says NO verdict word: never
 *  Clear, and no notice in its place (F-G5X step 1; operator 2026-11-26 —
 *  the start reads anyway). Its coverage stays; findings stand as they are. */
const sweepShown = computed<SimSweepView | null>(() => {
  const v = sweepView.value;
  const g = viewerGcode.value;
  const shown = g ? { version: g.publishedVersion, programId: g.programId } : null;
  if (!v || v.state !== "done" || v.result !== "Clear" || !clearWithheld(coordBasis.value, shown)) return v;
  return { ...v, tone: "muted", result: "", short: "", verdict: v.coverage };
});
/** The check's coverage beside the timeline: how far it has come while it
 *  checks, is paused by a rotary jog or stopped short — the SHOWN result's
 *  own coverage, the swept band's `sweptFrac` it replaces: a full check
 *  running behind a provisional result on screen is the Sim tab's bar
 *  (Codex R116 VP-I68 — the provisional "stopped at 75 %" reads 75 %).
 *  Once done it stays at 100 % (operator 2026-10-31: the empty slot read as
 *  missing), but only where the summary names a coverage: no moving pair, or
 *  a track that depends on the machine's position to its end, checked
 *  nothing — the number has no words beside it here, the tab's bar has. */
const checkPct = computed(() => {
  const w = sweepShown.value;
  if (w?.state === "done") return w.coverage ? pctOf(1) : "";
  return w && (w.state === "checking" || w.state === "paused" || w.state === "partial") ? pctOf(sweptFrac.value) : "";
});
/** paused (a rotary jog parked it) or stopped short: a glyph beside the
 *  number in the warn role — the number alone read the same in every state
 *  (Codex R228 SB-02). It is the SHOWN result's state, like the number: a
 *  provisional result that stopped short keeps its stop while the full
 *  check runs behind it (the tab's state says "checking" for that one —
 *  Codex R229). */
const checkHalt = computed<"paused" | "stopped" | null>(() => {
  if (!checkPct.value) return null;
  const s = sweepShown.value?.state;
  if (s === "paused") return "paused";
  if (s === "partial") return "stopped";
  return provisionalOnScreen.value && shownResult.value?.truncated ? "stopped" : null;
});
// The number is where the shown check REACHES — a provisional one began at
// the run's line, so "75 %" there is "up to 75 %", never a share of the
// program checked (Codex R228 SB-02): its words are the summary's own
// coverage ("provisional from L7, stopped at 75 %", "42 % checked").
/** A run the check does not cover (P6-d0, Codex R464), in the coverage's
 *  words — the Sim tab's summary ("Not checked · run from line 7") and the
 *  slot's name. Never "Clear", never that the lines before were not run
 *  (the skim may move). Null otherwise. */
const notChecked = computed<string | null>(() => {
  const u = props.collisionRunNotChecked;
  if (!u) return null;
  // a run from 0 started before its check (start message, Codex R503 Q-C5)
  if (u.started) return "started before the check";
  return u.startLine != null ? `run from line ${u.startLine}` : "start line not proven";
});
const checkPctTitle = computed(() => (notChecked.value ? `Collision check: not checked · ${notChecked.value}`
  : checkPct.value ? `Collision check: ${sweepShown.value?.coverage || checkPct.value}` : undefined));
/** A provisional check's boundary contacts (plan 3b): the pairs in contact
 *  where it started — their onset and kind are the full check's. */
const boundaryDetail = computed(() => {
  const r = shownResult.value;
  const bc = r?.boundaryContacts ?? [];
  if (!bc.length) return "";
  // every one of them (Codex R116 VP-I69: the fourth and fifth were cut
  // off), with the last line its contact stays on — provisional (the
  // boundary stays in the contact view, round B3)
  const sv = shownView.value, la = displayLineAtShown.value;
  const stretches = sv ? sv.derived?.boundaries ?? boundaryStretches(sv.view) : [];
  const lastLine = (b: { a: string; b: string }) => stretches
    .filter(x => (x.a === b.a && x.b === b.b) || (x.a === b.b && x.b === b.a))
    .reduce((m, x) => Math.max(m, sv!.lineAt(x.e, true) ?? 0), 0);
  const named = bc.map(b => {
    // its display line at its place (plan 1.3, C3) — never the sweep's raw one (VP-I126)
    const line = la ? la(b.cum) ?? 0 : 0, last = lastLine(b);
    const more = last > line ? `, provisional to L${last}` : "";
    return `${partLabel(b.a)} ↔ ${partLabel(b.b)} (${lineWordAt(la, b.cum)}${more}${b.cutting ? ", the cutter in the stock" : ""})`;
  }).join("; ");
  return `In contact at the check's start: ${named} — where each began and what it is, the full check says. `;
});
/** The card "Check basis" (step 4 plan 1c) for the check the tab shows: its
 *  context as taken at the request, the result on screen for what it left
 *  out. The entry move is included when the shown result is the entry
 *  track's merge. No check on screen, no card. */
const checkCardView = computed(() => {
  if (!sweepShown.value) return null;
  const e = props.collisionEntryResult;
  return checkCard(props.collisionContext ?? null, shownResult.value, {
    stale: !!props.collisionContextStale, unit: linearUnit.value, lineAt: displayLineAtShown.value,
    header: props.collisionHeader ?? null,
    entry: !!e && e.track === track.value && shownResult.value === e.result });
});
/** Which tools the check poses — said in the check's "?", not on the bar.
 *  From the check's own context (step 4 plan 1c: the card and the "?" say the
 *  same — a run's own M6 changes the live tool, not the check's); the live
 *  tool only for a check without one. */
const sweepToolSentence = computed(() => {
  const ctx = props.collisionContext;
  const pt = ctx
    ? ctx.programTools.filter(t => !t.unknown && (t.len != null || t.diam != null)).map(t => ({ num: t.num, diam: t.diam }))
    : props.sweepTool?.programTools;
  if (pt?.length) return "Checked with the program's tools "
    + pt.map(t => `T${t.num}${t.diam != null && t.diam > 0 ? ` Ø${t.diam.toFixed(1)}` : ""}`).join(", ") + ".";
  const n = ctx ? ctx.basis.toolNum : props.sweepTool?.num;
  if (n == null || !Number.isFinite(n) || n <= 0) return "No tool loaded: checked with a 6 mm stub.";
  const d = ctx ? ctx.basis.toolDiam : props.sweepTool?.diam;
  return `Checked with the loaded T${n}${d != null && d > 0 ? ` Ø${d.toFixed(1)}` : ""} throughout.`;
});
watchEffect(() => {
  simView.available = visible.value;
  simView.shownKey = navSel.value?.key ?? null;
  simView.nextKey = nextKeyNow.value;
  simView.line = lineText.value;
  simView.lineOffPath = lineOffPath.value;
  simView.lineTitle = lineTitle.value;
  simView.time = posText.value;
  simView.sweep = sweepShown.value;
  simView.notChecked = notChecked.value;
  simView.card = checkCardView.value;
  const prev = props.collisionPrevious;
  simView.previous = prev && !sweepShown.value && !notChecked.value
    ? (prev.text ? `${prev.text}${prev.complete ? "" : " so far"}` : prev.complete ? "Clear" : "No contact so far")
    : null;
  const v = violations.value;
  simView.limits = { total: v == null ? null : viewerGcode.value?.violations_total ?? v.length, records: v?.length ?? 0,
                     placeless: limitPlace.value.placeless.reduce((n, g) => n + g.length, 0),
                     cut: violationTargets.value.filter(t => t.cuts).length,
                     cutShown: Math.max(0, ...violationTargets.value.flatMap(t => t.cuts?.map(c => c.shown) ?? [])) };
  simView.stop = probeStops.value.length ? probeStopTitle(probeStops.value[0]!) : null;
  simView.unboundMeasurements = m600Notes.value.unbound.length;
  simView.unboundWarnings = m600Notes.value.unbound.filter(e => e.warnings?.length).length;
  const ts = confirmedToolsetter();
  simView.basis = toolsetterBasisLine(viewerGcode.value?.toolsetter_basis, ts.ok ? toolsetterVarMap(ts.values) : null);
  simView.jumpReason = hitNavReason.value;
  simView.counts = { clash: clashIndex.value.n, limit: violationTargets.value.length, tool: toolTargets.value.length };
});
const releaseSim = claimSimActions({
  jump(key: string, near?: number) {
    for (const kind of ["clash", "limit", "tool"] as const) {
      const t = targetByKey(kind, key, near);
      if (t) { jumpTo(t, kind); return; }
    }
  },
  step(kinds, dir) {
    // the list's own order (simRowOrder), ties included — Codex R78 VP-I38 —
    // each kind's candidate from its index (plan 4.4)
    const p = stepTarget(simTargets.value, kinds, dir, sPos.value, navSel.value);
    if (p) jumpTo(targetOfPick(p), p.kind);
  },
});
// Only this bar's claim: a re-mounted bar has claimed the tab before this
// hook runs.
onUnmounted(releaseSim);
</script>

<template>
  <!-- ONE row (operator 2026-10-05, 2026-10-29): Sim, back to start, play,
       the speed, the timeline with its marks, the check's coverage (100 %
       once done), the time, the Sim tab link. Nothing here changes its width
       with the content, so the bar never folds; the findings and the check's
       detail are in the side pane's Simulation tab. A bar under 620 px takes
       two rows — by the bar's width, never by content — and there Back to
       start takes the link's room (the side pane reaches the Sim tab). -->
  <div v-if="visible" class="scrubBar overlay-card denseArea">
    <div class="row-controls scrubRow">
      <!-- Sim mode toggle — same switch as settings/coolant toggles. The
           parent-authoritative model snaps it back if entry is refused. -->
      <MachineToggle gate="simToggle" v-model="simToggleModel" label="Sim"
                     :disabled="!simulationOn || (!simMode && (!machineOff || previewFailedHere))"
                     help="Poses the 3D model along the program. Machine must be OFF; machine controls lock until you exit." />

      <!-- Back to start (P6-b F10): its own fixed slot LEFT of Play (a
           player's skip back; the speed stays directly beside Play — operator
           2026-10-29/31), Play's gate and reason — the simulation's
           position 0, the program's top in the code view. -->
      <MachineBtn type="scrub" class="iconBtn" :disabled="!simulationOn || (!simMode && (!machineOff || previewFailedHere))"
                  :reason="!simulationOn ? DEVICE_SIM_OFF : (!simMode && previewFailedHere ? PREVIEW_STOPPED : undefined)"
                  aria-label="Back to start" title="Back to start"
                  @click="backToStart">
        <SkipBack :size="14" />
      </MachineBtn>
      <MachineBtn type="scrub" class="iconBtn" :disabled="!simulationOn || (!simMode && (!machineOff || previewFailedHere))"
                  :reason="!simulationOn ? DEVICE_SIM_OFF : (!simMode && previewFailedHere ? PREVIEW_STOPPED : undefined)"
                  :title="playing ? 'Pause playback' : 'Play the program through the machine model'"
                  @click="togglePlay">
        <Pause v-if="playing" :size="14" />
        <Play v-else :size="14" />
      </MachineBtn>
      <MachineSelect gate="simSpeed" v-model="speedChoice" name="scrubSpeed" aria-label="Playback speed" class="speedSelect">
        <option v-for="v in SIM_SPEEDS" :key="v" v-memo="[v]" :value="String(v)">×{{ v }}</option>
      </MachineSelect>
      <!-- the narrow form's line break (CSS below): Sim, Back to start, Play
           and the speed above; the timeline, the coverage and the time below -->
      <span class="rowBreak" aria-hidden="true"></span>
      <div ref="sliderWrap" class="sliderWrap">
        <MachineSlider gate="scrubPos" class="sliderInput rangeOverlayTrack" :class="{ noPos: runNoPos }" :min="0" :max="cumMax"
                       :step="cumMax / 2000 || 1" v-model="sPos" :disabled="!simMode" live
                       title="Scrub the program — poses the machine model, nothing moves"
                       @input="onScrubInput" />
        <!-- Timeline overlays, non-interactive (the Simulation tab
             navigates). ONE coordinate system — the thumb-centre travel: the
             thumb's centre runs from half its diameter to width − half
             (--range-thumb, 16px / 20px on touch — read the token, never a
             literal), and every overlay maps cum onto that span: ticks at the
             thumb's centre for their cum, bands from the centre for their
             start to the centre for their end, and the visible TRACK itself.
             The native track is transparent here (.rangeOverlayTrack,
             style.css) because it spans the input's full width, half a thumb
             past the travel at each end — against it a band either stopped
             short of the track's ends or began before its own tick (both
             operator-caught, 2026-09-12/13). Paint order: track, swept band,
             limit extents (warn), clash extents (danger, on top), the ticks
             with their glyphs (× clash, ▲ soft limit, ● tool change), and the
             input's thumb above them all. -->
        <div class="scrubBand track"></div>
        <div v-for="(b, i) in limitBands" :key="'lb' + i" class="scrubBand limit"
             :style="{ left: `calc(var(--range-thumb) / 2 + (100% - var(--range-thumb)) * ${b[0] / 100})`, width: `calc((100% - var(--range-thumb)) * ${(b[1] - b[0]) / 100})` }"></div>
        <div v-for="(b, i) in clashBands" :key="'cb' + i" class="scrubBand clash"
             :style="{ left: `calc(var(--range-thumb) / 2 + (100% - var(--range-thumb)) * ${b[0] / 100})`, width: `calc((100% - var(--range-thumb)) * ${(b[1] - b[0]) / 100})` }"></div>
        <div v-for="(m, i) in marks" :key="m.kind + i" class="scrubTick" :class="[m.kind, { near: m.near }]"
             :style="{ left: `calc(var(--range-thumb) / 2 + (100% - var(--range-thumb)) * ${m.pct / 100})` }">
          <!-- lucide's own X, Triangle and Circle, as the components render
               them, written out: a component per mark (one per occupied
               column) cost ~18 ms of a large first publication (plan 3.6) -->
          <span v-if="m.glyph" class="scrubGlyph">
            <template v-if="m.kind === 'clash'"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" width="9" height="9" fill="none" stroke-width="3" class="lucide lucide-x-icon lucide-x"><path d="M18 6 6 18" /><path d="m6 6 12 12" /></svg></template>
            <template v-else-if="m.kind === 'limit'"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" width="9" height="9" fill="currentColor" stroke-width="2" class="lucide lucide-triangle-icon lucide-triangle"><path d="M13.73 4a2 2 0 0 0-3.46 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" /></svg></template>
            <template v-else><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" width="9" height="9" fill="currentColor" stroke-width="2" class="lucide lucide-circle-icon lucide-circle"><circle cx="12" cy="12" r="10" /></svg></template>
          </span>
        </div>
      </div>
      <!-- The coverage and the time in FIXED slots: the timeline is the
           one flexible item, so it never moves. The time's is as wide as the
           program's widest readout (its hidden .alt, one per figure). -->
      <!-- a run the check does not cover (P6-d0): "not checked" in two lines
           inside the slot's own width — the timeline keeps its box —, in the
           two-row form (its second row as low as the timeline) the glyph -->
      <span class="val-slot checkSlot val-status mono" :class="{ 'text-warn': checkHalt || notChecked }" :title="checkPctTitle"
            :role="notChecked ? 'img' : undefined" :aria-label="notChecked ? checkPctTitle : undefined">{{ checkPct }}<template v-if="notChecked"><span class="notCheckedWords">not checked</span><Ban :size="10" class="checkGlyph notCheckedGlyph" aria-hidden="true" /></template><Pause v-else-if="checkHalt === 'paused'" :size="10" class="checkGlyph" aria-hidden="true" /><Square v-else-if="checkHalt === 'stopped'" :size="10" class="checkGlyph" aria-hidden="true" /></span>
      <span class="posSlot val-status mono" :class="{ muted: !simMode && !running }" :title="posTitle"><span class="stable-width"><span><span>{{ posNow }}<span class="posRest">{{ posRest }}</span></span></span><span v-for="(w, i) in posWidest" :key="i" class="alt" aria-hidden="true"><span>{{ w.now }}<span class="posRest">{{ w.rest }}</span></span></span></span></span>
      <MachineBtn type="scrub" class="iconBtn simTabLink" aria-label="Open the Sim tab" title="Open the Sim tab" @click="emit('open-sim-tab')">
        <SquareArrowOutUpRight :size="14" />
      </MachineBtn>
    </div>
  </div>
</template>

<style scoped>
/* Layout only — chrome comes from the global .overlay-card (shared with the
   viewer HUD) / .row-controls. --gap-section is the one offset every viewer
   overlay keeps from the frame. */
.scrubBar {
  /* Placed by ThreeViewer's bottom column (.viewerBottom: the findings card
     above it, the viewer's --gap-section around it). */
  position: relative;
  padding: var(--gap-tight) var(--gap-controls);
  /* its own width decides the narrow form below (the bottom column sets it,
     never the content) */
  container-type: inline-size;
}
.scrubRow {
  align-items: center;
}
.speedSelect { width: auto; flex: 0 0 auto; }
/* The check's coverage ("<1 %" … "100 %") and its glyph when it is paused
   or stopped short: a fixed slot (the glyph's room always kept), 100 % once
   done, empty where nothing was checked. */
.checkSlot { --slot-w: calc(5ch + 10px + var(--gap-micro)); white-space: nowrap; }
.checkGlyph { margin-left: var(--gap-micro); vertical-align: baseline; }
/* "not checked" (P6-d0): its two words under each other, as wide as the
   longer one — inside the slot's width and the row's height. */
.notCheckedWords { display: inline-block; width: min-content; white-space: normal; line-height: 1.1; vertical-align: middle; }
.notCheckedGlyph { display: none; }
.sliderWrap {
  flex: 1;
  min-width: 0;
  position: relative;
  display: flex;
  align-items: center;
}
.sliderInput {
  width: 100%;
  /* The overlays map cum onto THIS input's box, so its box must be the
     wrapper's box. Browsers give every range input a 2px UA margin (Firefox
     forms.css and Chrome html.css alike); in the flex wrapper that shrank
     the slider 4px and shifted it 2px right, so the thumb's centre travelled
     10px .. width−10px against ticks at 8px .. width−8px — a tool-change
     mark at the program start sat 2px left of anywhere the thumb could go
     (operator-caught, 2026-09-13). Ranges carry no padding or border. */
  margin: 0;
  /* Above the overlays: the thumb covers the tick/band under it (it IS at
     that position) and nothing paints across the thumb. */
  position: relative;
  z-index: var(--z-raised);
}
/* A guarded run start without a proven place (runNoPos): the bar shows no
   position — the last run's end never stands there. */
.sliderInput.noPos::-webkit-slider-thumb { visibility: hidden; }
.sliderInput.noPos::-moz-range-thumb { visibility: hidden; }
/* Timeline overlays, all non-interactive, every one on the thumb-centre
   travel (half --range-thumb .. width − half; inline left/width — see the
   template). `track`
   is the slider's visible track (the native one is transparent on this
   slider; --range-track keeps the colour shared with every other range).
   Semantic tokens only: info = tool change / swept, warn = soft limit,
   danger = clash. */
.scrubBand {
  position: absolute;
  left: 0;
  top: 50%;
  height: 6px;                 /* the global input[type=range] track */
  transform: translateY(-50%);
  border-radius: var(--radius-sm);
  pointer-events: none;
}
/* The empty timeline is a bar that holds 3 : 1 against the card in every
   theme (--scrub-track; operator 2026-10-29 — the shared --range-track read
   1.22 : 1, dimmed outside the simulation 1.08 : 1, and was not seen). Not
   dimmed when the slider is disabled: the thumb and the disabled Play say
   that; the bar shows the program's extent and its marks. */
.scrubBand.track { left: calc(var(--range-thumb) / 2); width: calc(100% - var(--range-thumb)); background: var(--scrub-track); }
/* The findings fill the track itself, opaque (operator 2026-10-20: under
   translucent bands and the ticks' light edges both read pale). The check's
   progress is the "N %" beside the timeline (checkSlot). */
.scrubBand.limit { background: var(--mark-limit); }
.scrubBand.clash { background: var(--mark-clash); }
/* One tick for every mark kind, the track's height; the glyph under it is
   what tells the kinds apart when the colours don't (dark theme). No light
   edge: packed one per column, the edges washed the track out. */
.scrubTick {
  position: absolute;
  top: calc(50% - 3px);
  height: 6px;
  width: 2px;
  transform: translateX(-50%);
  pointer-events: none;
}
.scrubTick.tool  { background: var(--mark-tool);  color: var(--mark-tool); }
.scrubTick.limit { background: var(--mark-limit); color: var(--mark-limit); }
.scrubTick.clash { background: var(--mark-clash); color: var(--mark-clash); }
.scrubTick.near  { opacity: var(--opacity-muted); }   /* clearance warning, never touches */
.scrubGlyph {
  position: absolute;
  top: calc(100% + 1px);
  left: 50%;
  transform: translateX(-50%);
  line-height: 0;
}
/* The time's fixed slot: as wide as the program's widest readout (its
   .alt cells, posWidest) — FIXED, so the timeline, the one flex:1 item, keeps its
   edges while the text changes (2026-09-12). Each readout is ONE inline
   span in its .stable-width cell: the two parts as the cell's flex items
   read as two lines. */
.posSlot { flex: none; white-space: nowrap; }
/* A bar under 620 px takes TWO rows — the timeline kept ~90 px in one
   (the fixed items take ~450 px; at 620 one row leaves the timeline ~160):
   Sim, Back to start, Play and the speed above; the timeline, the coverage
   and the time below, as low as the timeline itself. Never a third, and no
   button in the second: a portrait viewer at 150 % holds the DRO card above
   the bottom column only so (layout.spec — TWP's six DRO rows). The bar is a
   dense area, its symbol buttons take the compact touch floor in width too
   (36 px, the strip's), and the gaps --gap-tight. Measured there (P6-b,
   portrait 150 %, a 255 px row): Sim, Play, the speed and the link took
   252 px; Back to start beside the link needs 292 — the link went to a
   third row. So Back to start takes the link's room in the two-row form
   (252 px); the Sim tab stays in the side pane's navigation. After the
   base rules. */
.rowBreak { display: none; }
html.touch-device .scrubBar.denseArea .scrubRow .iconBtn.b { min-width: var(--touch-target-compact); }
@container (max-width: 620px) {
  .scrubRow { flex-wrap: wrap; gap: var(--gap-tight); }
  .simTabLink { display: none; }
  .rowBreak { display: block; order: 2; flex: 0 0 100%; height: 0; }
  .sliderWrap, .checkSlot, .posSlot { order: 3; }
  .posRest { display: none; }
  .notCheckedWords { display: none; }
  .notCheckedGlyph { display: inline-block; }
}
</style>
