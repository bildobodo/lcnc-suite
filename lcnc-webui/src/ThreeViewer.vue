<script setup lang="ts">
import { collisionModelKey } from "./viewer/collisionModelKey";
import { computed, inject, onMounted, onUnmounted, reactive, ref, shallowRef, toRaw, watch, type Ref, nextTick } from "vue";

import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { Text } from "troika-three-text";
import { resolveViewerPalette, type ViewerPalette } from "./viewer/viewerPalette";
import { makeBoxEdges, makeGeoTwoTone, GeoDashState, patternDiag, worldPerPixel, MACHINE_BOX_PX, REACH_PX, type BoxEdges, type GeoTwoTone } from "./viewer/boxLines";
import { buildChains } from "./viewer/geoDash";
import { drawableToolGeometries, type ToolMeta } from "./toolGeometry";
import { toolUnitsPerMillimeter } from "./toolUnits";
import { AXIS_HEX } from "./axisColors";
import {
  failedParts, loadMachineAssets, getCachedGeometry, getCollisionGeometry, getToolMeta, setToolMeta, machineReady,
} from "./viewer/machineAssetCache";

import { shownPreviewInvalid } from "./previewValidity";
import { statusCurrent } from "./ws/statusStore";
import { viewerInit, viewerGcode, status, statusReceiptOf, emitTelemetry, noteWitnessDone, previewRefresh, previewWaitView, previewRefreshElapsedMs, previewRefreshLabel, previewRefreshPct, previewTableStale, previewBasisPending, runBasis, previewOrigin, previewDecoding, previewDecodeFailure, gcodeRevision, connected, driftDecision, startAdmitted, onStartAdmission, coordBasis, surfaceMap, type ViewerInit, type ViewerGcode } from "./lcncWs";
import { droLine } from "./coordBasisView";
import { driftVerdict, type DriftWait } from "./viewer/driftWait";
import { loadViewerDefaults, ALL_LAYERS, ON_TOP_FALLBACK, ON_TOP_LAYERS, settingsVersion, simulationOn, deviceSettingsBlock, type OnTopLayer, type TrackMode, type Vec3, type Layer } from "./defaults";
import { pipVisible, storeCard } from "./cameraCard";
import { useProgramMarks, useRunDisplay } from "./viewer/runDisplay";
import { simShown } from "./simShown";
import { displayBeat } from "./displayGuard";
import { featureShown } from "./features";
import { applyOnTop, LABEL_RANK, ON_TOP_ORDER, type LabelKind } from "./viewer/onTop";
import { layerAvailable, machineCapsOf } from "./viewerLayerGroups";
import { confirmedToolsetter } from "./toolsetterVars";
import { toolChangePlacement, toolsetterPlacement } from "./viewer/toolsetterMarker";
import { toolOffsetState, toolOffsetWarning, toolOffsetWord } from "./viewer/toolOffsetState";
import { useHudTool } from "./hudTool";
import HudToolDetails from "./HudToolDetails.vue";
import { axesLabelScreen, buildPointMarker, LABEL_LIFT_PX, LABEL_ROW_PX, labelRows, posePointMarker, POINT_MARKER, type LabelBox, type PointMarker } from "./viewer/pointMarker";
import { disposeSceneLabel, ensurePlate, LABEL_PLATE, labelCurrent, labelKindOf, labelPlateOf, labelSlotWidthPx, labelWidthPx, makeSceneLabel, styleSceneLabel,
  type LabelStyle } from "./viewer/labelPlate";
import { fetchG30, type G30Response } from "./lcncApi";
import { g30Confirmed } from "./g30Shared";
import { INTERP_IDLE, TASK_MODE_AUTO } from "./lcnc";
import { runInProgress } from "./runBasis";
import { admitRunCheck, basisFromLive, basisFromRun, sameCheckInputs, uncheckedRun, type CheckBasis } from "./viewer/checkBasis";
import { jobKey } from "./viewer/colJobKey";
import { captureCheckContext, headerOf, nextHeaderCache, type CheckContext, type HeaderCache } from "./viewer/checkContext";
import { runPlayhead } from "./viewer/runPlayhead";
import { fmtCoord, fmtProgressTimes, fmtRpm, fmtNum, fmtPct, NO_VALUE } from "./format";
import { framePose as defaultFramePose, DEFAULT_FRAME_DIR, orthoEyeDistance } from "./viewer/cameraFraming";
import { useAxes, DEFAULT_AXES } from "./useAxes";
import { issueWitnessTick, notePendingReceipt, recordApply, recordPoseDecision, recordRafTick, recordRender, setViewerPerfContext, setViewerPerfGl, setWitnessTickSink, timeSpan } from "./viewerPerf";
import { disposeObject } from "./viewer/disposal";
import { normalizeKinematics, type KinRuntime } from "./viewer/kinematics";
import { lineDistances, tipWcs, wcsTerms, type PartFrameMachine, type PartFrameWcs, anchorTerms, type AnchorTerms } from "./viewer/partFrame";
import type { ReachInfo } from "./viewer/reachEnvelope";
import type { LineIndex } from "./viewer/lineIndex";
import { MACHINE_PALETTE, defaultPartHex } from "./viewer/palette";
import { toolDimsFor, unknownProgramTools } from "./viewer/tloEvents";
import { parseProbeBands, parseProbeStops } from "./viewer/probeStop";
import { boundsOf, epochTermsFor, previewWcsStaleFor, rebasePositions, usedWcsRowsKey, type WcsTableRow } from "./viewer/wcsEpochs";
import { specFromWire, worldModeForSpec, semanticKinsMode } from "./viewer/kins";
import { workMarkers, markerInputsChange, newMarkerInputsPrev, G5X_NAMES, chainRotaryLetters, type ProgramZeroPose } from "./viewer/programZero";
import { buildEntryTrack, displayLineForPoint, lineSpanCum, roomEndOf, sliceTrack } from "./viewer/scrubTrack";
import { boundsFromJointLimits, sameBox, type JointLimits, type MachineBox } from "./viewer/machineBounds";
import { displayDecision } from "./viewer/displayPipeline";
import type { CollisionBody, CollisionResult, ModelUse } from "./viewer/collision";
import { partCollides, startDependentOf } from "./viewer/collision";
import type { CollisionLineQuery } from "./viewer/collisionMarks";
import type { ClkReply, CollisionComputeEnd, CollisionWitness, PauseWhy, ShardCost, ShardExpect, ShardWord } from "./viewer/collisionWorker";
import { CLK_EVERY_MS, CollisionProgressTelemetry } from "./viewer/collisionProgress";
import { attachCameraMarks, noteCameraFrame, noteEnvironment } from "./guidedMarks";
import { copyTrackForWorker } from "./viewer/colTrackCopy";
import { freeHold, holdStep, type Hold, type HoldEvent, type HoldStep } from "./viewer/bakeHold";
import { bakeFollowsOffsets, bakeKey, pathBehind, type BakeMode } from "./viewer/pathBasis";
import { mergeBeginningOntoBase, mergeEntryResult } from "./viewer/sweepMerge";
import { runBeginOf, runBeginView, type RunBeginStart, type RunSide } from "./viewer/startDep";
import { planEntryCheck } from "./viewer/sweepEntry";
import { previewSchemaMismatch, parseTloMismatch, gcodeShownText, gcodeTextState, type ScrubTrack } from "./ws/bulkData";
import { ContactPublisher, contactOwners, type PublisherMessage } from "./viewer/contactPublisher";
import { ContactStore, EP_AT_START, EP_RAPID, IV_ENTER_DECIDED, IV_EXIT_DECIDED, IV_POSSIBLE, NONE, type StoreDelta } from "./viewer/contactStore";
import { findKey, heldBytes, indexAfter, displayLineAt, displayLineRuns, lineMark, retireView, runsOf, targetAt, targetKey, targetPos, targetWindow, tintAt, viewCounts, type LineAt, type LineRuns } from "./viewer/contactView";
import { buildShownSteps, specKey, type ShownContacts, type ShownSource, type ShownSpec } from "./viewer/shownContacts";
import { wordsOfCounts } from "./viewer/sweepWords";
import { createBackplotController } from "./viewer/backplotController";
import { DrawnReference, isDrawable, type PoseDrawReason } from "./viewer/renderBound";
import { createSurfaceController } from "./viewer/surfaceController";
import { createToolpathController, type ToolpathCtx } from "./viewer/toolpathController";
import type { ViewerCtx } from "./viewer/viewerContext";
import { createMachineLighting, MACHINE_SURFACE, createGroundGrid, updateGroundGridColors, createMachineEdgeMaterial } from "./viewer/sceneAppearance";
import HelpIcon from "./HelpIcon.vue";
import DisplayPart from "./DisplayPart.vue";
import ViewCube from "./ViewCube.vue";
import MachineBtn from "./MachineBtn.vue";
import CameraPip from "./CameraPip.vue";
import ScrubBar from "./ScrubBar.vue";
import { simMode } from "./simMode";
import { pathReveal, revealFor, revealText, sectionOf } from "./viewer/pathReveal";
import { twpPoseStale, twpDatumStale, kinsModeChip, fixtureOffDatum, stampAForFixture, poseAbcOf } from "./twpPose";
import { planeView, type PlaneView } from "./viewer/planeView";
import { Axis3d, Camera, ChevronDown, ChevronUp, Drill, LocateOff } from "lucide-vue-next";

const themeMode = inject<Ref<string>>("themeMode", ref("auto"));

// Deep-reactive so template bindings (e.g. HUD opacity) update when the
// settingsVersion watcher refreshes the values from the server.
const viewerDefaults = reactive(loadViewerDefaults());
// The palette as drawn (design wave D8c, UI-K08): the theme's --viewer-*
// roles, the operator's colours over them in Custom mode — ONE resolver
// (viewer/viewerPalette.ts), re-resolved on a theme switch and on every
// settings change (refreshPalette). Nothing here keeps a colour of its own.
const readRootToken = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name);
let palette: ViewerPalette = resolveViewerPalette(readRootToken, viewerDefaults);

// ─── Camera PIP visibility ───────────────────────────────────────
// THIS tab's (cameraCard.ts, operator 2026-12-08): read once per page load,
// never following another tab; Show/Hide stores the tab's whole card state.
// Set at teardown: a part-frame worker asked for after it is said loudly
// (Codex R195 VP-I133 — the hold's timer used to create one).
let _unmounted = false;
// The re-parse hold of the path and the check (VP188-02 E2/E1, plan
// basiswechsel-last 3a/3e) — declared here: the check's pauses read it.
let _hold: Hold = freeHold();
let _holdTimer: ReturnType<typeof setTimeout> | undefined;
let _connEpoch = 0;

// The camera's switch (a machine section, settings split package 3).
const cameraShown = featureShown.camera;
function togglePip() {
  pipVisible.value = !pipVisible.value;
  storeCard();
}

function closePip() {
  pipVisible.value = false;
  storeCard();
}

// ViewerInit and ViewerGcode imported from lcncWs.ts — shared with App.vue
// so the ref types and consumer types are in lockstep.

/** A straight view is named by the ViewCube face it shows (viewer/cubeFaces:
 *  "z+" looks from above at Z+, "y-" from −Y at Y−) — FRONT/LEFT were fixed
 *  to the world frame and read wrong on a machine whose front is −Y. */
type ViewPreset = "x+" | "x-" | "y+" | "y-" | "z+" | "z-" | "iso" | "dimetric" | "reset";


type ViewerState = {
  ts?: number;

  machine_pos?: number[];
  joint_pos?: number[];
  tool_offset?: number[];

  g5x_offset?: number[];
  g92_offset?: number[];
  rotation_xy?: number;
  /** The external Z offset (reader; null when the reader has none). */
  eoffset_z?: number | null;
  eoffset_enabled?: boolean | null;
  /** All nine fixture rows (lowercase axis letters + "r") — the per-epoch
   *  re-add source for multi-fixture previews (review P2). */
  wcs_table?: WcsTableRow[];

  active_file?: string;
  motion_line?: number;

  tool_number?: number | null;
  tool_diameter?: number | null;
  tool_length?: number | null;
  /** The spindle tool's table Z offset, SIGNED (tool_length is its magnitude); null: no table row. */
  tool_table_z?: number | null;
  /** Active G-codes ×10 (STAT.gcodes): 490 = G49 (viewer/toolOffsetState.ts). */
  gcodes?: number[] | null;
  // Folded in by the status watcher from the envelope top level — gateway
  // sends `status_msg["tool_meta"]` (sibling of `data`), not inside `data`.
  tool_meta?: ToolMeta | null;

  work_pos?: Vec3;

  current_vel?: number | null;
  spindle_speed?: number | null;
  spindle_direction?: number | null;

  // Kinematics-mode inputs for the active-fixture triad (2026-08-30): the
  // fixture's numbers are table-frame on identity/TCP but TOOL-frame under
  // kins 2 with a reserved fixture (G59..G59.3) active. All ride the same
  // status `data` object _twpRefresh already reads untyped.
  kins_type?: number | null;
  g5x_index?: number | null;
  kins_pre_rot?: number | null;
  kins_primary_angle?: number | null;
  kins_secondary_angle?: number | null;
  rotary_abc?: number[] | null;
  twp_defined?: boolean | null;
  /** The datum the plane rides on (the remap's G54), TABLE frame. */
  twp_datum?: number[] | null;
  twp_active?: boolean | null;
  twp_pose_a?: number | null;
  twp_pose_b?: number | null;
  twp_pose_c?: number | null;
  wcs_prov_a?: (number | null)[] | null;
  wcs_prov_open?: boolean[] | null;
};



const props = defineProps<{
  g5xLabel?: string;
  linearUnit?: string;
  /** What the camera follows (this device's setting, App). */
  trackMode: TrackMode;
  active?: boolean;
  activeFile?: string | null;
  spindleActual?: number | null;
  spindleDirection?: number | null;
  surfacePoints?: [number, number, number][] | null;
  compGrid?: { x: number[]; y: number[]; zi: number[][]; method: number } | null;
  axes?: string[];
}>();

const emit = defineEmits<{
  /** The camera-follows button: the next mode (App saves it for this device). */
  (e: "track-mode", mode: TrackMode): void;
  // Source line at the current scrub position (null = not scrubbing) — App
  // forwards it to GcodePanel for the code-view highlight.
  (e: "scrub-line", line: number | null): void;
  // The simulation at the program's beginning (P6-b F11: ScrubBar's start
  // number — a new one per arrival and per Back to start; null = not there,
  // and never while not simulating) — App forwards it to GcodePanel, which
  // shows the program's top with nothing marked.
  (e: "scrub-start", start: number | null): void;
  // Back to start on a FIRST point (a track without an entry move, Codex
  // R458 MT-I32): ScrubBar's `back` number — the press, never a line; null
  // otherwise and never while not simulating. App forwards it to
  // GcodePanel, which brings the scrub line back into view.
  (e: "scrub-back", back: number | null): void;
  // Source lines with collision hits after a sweep (null = no/stale results,
  // [] = checked clean) — App forwards to GcodePanel for line markers.
  (e: "collision-lines", lines: CollisionLineQuery | null): void;
  // The scrub bar's link: App shows the side pane's Sim tab.
  (e: "open-sim-tab"): void;
}>();
// The camera-follows button cycles None → Tool → WCS; the mode is a setting of
// this DEVICE (Settings › 3D Viewer), closed until the device is saved (M8).
const TRACK_NEXT: Record<TrackMode, TrackMode> = { none: "tool", tool: "wcs", wcs: "none" };
const TRACK_LABELS: Record<TrackMode, string> = { none: "None", tool: "Tool", wcs: "WCS" };
const trackLabel = computed(() => `Camera follows: ${TRACK_LABELS[props.trackMode]}`);
const trackBlock = computed(() => deviceSettingsBlock());

// HUD data (read from status for template)
const vst = computed(() => status.value?.data ?? null);
// HUD mode line: the kins/TWP mode is otherwise visible only in the strip
// radios and the tiny fixture labels (operator-caught). ONE derivation with
// SetupStrip's chip (kinsModeChip) so the two can never disagree.
const hudMode = computed(() => {
  const d = vst.value;
  if (!d || d.kins_type == null) return null;
  // The FRAME the raw pin means on this family (R-01) — the strip chip is
  // derived the same way, so the HUD and the strip cannot disagree.
  const mode = semanticKinsMode(d.kins_type, viewerInit.value?.kins);
  return kinsModeChip({
    kinsType: mode,
    twpActive: d.twp_active,
    twpStale: twpPoseStale(poseAbcOf(d), d.rotary_abc, d.twp_defined),
    twpDatumMoved: twpDatumStale(d.wcs_table?.[0], d.twp_datum, d.twp_defined, stampAForFixture(d.wcs_prov_a, d.wcs_prov_open, 1)),
    offDatum: fixtureOffDatum(mode, stampAForFixture(d.wcs_prov_a, d.wcs_prov_open, d.g5x_index), d.rotary_abc?.[0]),
    g5xIndex: d.g5x_index,
  });
});
// The drawn plane's one display decision (viewer/planeView.ts, viewer
// contrast plan V4): its colour, its label on the object and this word.
const planeViewState = shallowRef<PlaneView | null>(null);
const hudPlaneWord = computed(() => planeViewState.value?.hudWord ?? null);

// g5x index (1..9) -> label, matching the gateway's _G5X_MAP.
const WCS_LABELS = G5X_NAMES;
const wcsLabel = (idx: number) => WCS_LABELS[idx - 1] ?? `G5x#${idx}`;

// Fixtures the program actually CUTS IN that are not the active one.
//
// Straight from the parse: the canon samples the work system at every emitted
// segment, so M2's reset to G54 never counts and a mid-program switch cannot
// be missed. This replaced a regex over the first 8 KB of source that took the
// FIRST WCS word — which saw a preamble and nothing after it, so a program
// starting in G54 and later switching to G55 produced no hint at all.
//
// The hint is real and worth saying: such a program cuts THERE, not where the
// operator's DRO reads. It is NOT a statement about correctness — since the
// basis fix the preview is parsed against the ACTIVE WCS and the shipped
// points are right relative to it, whatever the program selects internally.
const foreignWcs = computed<string[]>(() => {
  const g = viewerGcode.value;
  // Epoch-aware payload (review P2): fixtures other than the active one are
  // TRACKED — every section renders against its own basis, so a foreign
  // fixture is normal operation, not a warning. The hint stays only for
  // legacy payloads whose sections would render displaced.
  if (g?.wcsEvents?.length) return [];
  const used: number[] | undefined = g?.wcs_used;
  const basis: number | null | undefined = g?.wcs_basis_index;
  if (!used?.length || basis == null) return [];
  return used.filter((i) => i !== basis).map(wcsLabel);
});

// Program-rewritten fixtures (review P2): the preview pins these epochs to
// the parse snapshot — live edits to that fixture's row do NOT move those
// sections (the program overwrites the row at run time anyway). Said in the
// HUD so a touch-off that "does nothing" is explained, not mysterious.
const rewrittenWcs = computed<string[]>(() => {
  const evs = viewerGcode.value?.wcsEvents;
  if (!evs?.length) return [];
  const idxs = [...new Set(evs.filter(e => e.rewritten && e.idx >= 1).map(e => e.idx))];
  return idxs.map(wcsLabel);
});

// Load-time lint (2026-09-03): the program switches kinematics and its last
// marker is not identity — M2 restores G54 but not the kins pin, so the run
// strands the machine in that frame and the NEXT program runs there too.
const kinsEndWarn = computed<{ text: string; title: string } | null>(() => {
  const k = viewerGcode.value?.kins_end_type;
  if (k == null) return null;
  // Which FRAME that raw type is depends on the kins family (R-01): on a trt
  // without `sparm=identityfirst` raw 0 is the world kins, so "0 means
  // identity, nothing to restore" was exactly backwards there.
  const m = semanticKinsMode(k, viewerInit.value?.kins);
  if (m === 0) return null;
  const mode = m === 1 ? "TCP" : m === 2 ? "TOOL (plane)" : `an unsupported (type ${k})`;
  return {
    text: `Program ends in ${mode} kinematics — ${m === 2 ? "add G69" : "restore the Machine frame"} before M2`,
    title: "M2 keeps this kinematics mode — Cycle Start stays refused until the Machine frame is selected.",
  };
});

// Preview payload from a different wire-format generation than this client
// build (P1) — a gateway that outlived a code upgrade keeps serving its
// cached payload (keyed on file+mtime only), and a hot-reloaded client would
// otherwise mis-read or silently degrade on it. `got: null` = legacy
// unstamped payload. Reparse spawns a fresh worker from the code on disk,
// which republishes with the current stamp.
const previewSchemaStale = computed(() => previewSchemaMismatch(viewerGcode.value));

// Preview parsed with a different tool length than the live table now holds
// for the spindle tool (W2 P4) — the per-line limit flags are stale. The
// gateway re-parses: when idle, and during a run too (the mid-run tool-table
// edge, operator 2026-09-29) with the program's start state pinned; this
// chip covers the seconds until the new payload lands.
const previewTloStale = computed(() =>
  parseTloMismatch(viewerGcode.value, vst.value?.tool_number, vst.value?.tool_length));

// Preview parsed against offsets that are no longer live — a touch-off after
// the file was loaded. Per FIXTURE on an epoch-aware payload (previewWcsStaleFor):
// the old active-vs-active comparison lit during every TWP run because the
// program itself switches G54→G59 at G53.x. The gateway's WCS-offset drift
// edge re-parses once idle and settled; the chip only reports the window.
const previewWcsStale = computed(() => {
  const g = viewerGcode.value;
  const s = vst.value;
  if (!g || !s) return false;
  return previewWcsStaleFor(
    g.wcsEvents, g.wcs_basis, s.wcs_table as WcsTableRow[] | undefined,
    { g5x: s.g5x_offset, g92: s.g92_offset, rotationDeg: s.rotation_xy });
});
// Its LINE (live look 2026-10-01: "Preview uses older offsets" flashed after
// every touch-off, then "Preview re-parsing" replaced it): in standstill the
// gateway's drift edge re-parses within its debounce, so the line waits
// WCS_STALE_GRACE_MS for that re-parse — shown only if none began (never a
// silent stale path); during a run (the re-parse waits for idle) it shows at
// once. The path is muted either way (pathStaleNow).
const WCS_STALE_GRACE_MS = 5000;
const wcsStaleGraceOver = ref(false);
let _wcsStaleTimer: ReturnType<typeof setTimeout> | undefined;
watch(previewWcsStale, stale => {
  clearTimeout(_wcsStaleTimer);
  wcsStaleGraceOver.value = false;
  if (stale) _wcsStaleTimer = setTimeout(() => { wcsStaleGraceOver.value = true; }, WCS_STALE_GRACE_MS);
});
onUnmounted(() => clearTimeout(_wcsStaleTimer));
const showWcsStaleLine = computed(() => previewWcsStale.value && !previewRefresh.value
  && ((status.value?.data?.interp_state ?? INTERP_IDLE) !== INTERP_IDLE || wcsStaleGraceOver.value));
// ---------- DOM ----------
const host = ref<HTMLDivElement | null>(null);
const hudVisible = ref(true);

// ---------- Three globals ----------
let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | THREE.OrthographicCamera | null = null;
let perspCam: THREE.PerspectiveCamera | null = null;
let orthoCam: THREE.OrthographicCamera | null = null;
const isOrtho = ref(false);
let controls: OrbitControls | null = null;
let _detachCameraMarks: (() => void) | null = null;
let raf = 0;

// Transform groups (logical)
const groups: Record<string, THREE.Group> = {};
let workOrigin: THREE.Group | null = null;
let workRotGroup: THREE.Group | null = null;  // rotated sub-group for stock/axes (WCS rotation)
// Baked-toolpath anchor: sibling of workOrigin, posed ONLY by toolpath.apply
// from the terms the drawn vertices were baked with (viewer/partFrame.ts
// anchorTerms). workOrigin keeps following the LIVE offsets for stock,
// surface map and axes; the toolpath must not, or it jumps ahead of its
// own re-bake (2026-09-03, operator-caught during a TWP run).
let pathAnchor: THREE.Group | null = null;
let pathRot: THREE.Group | null = null;
// The MACHINE frame node (the machine-bounds clip planes and the chunked
// path's overlay gate live in it): the work group's frame with every rotary
// DOF of the work chain at zero — machine coordinates by the machine.json
// convention (each model's chains carry the frame: joints-at-zero puts the
// tool tip on the work group's origin). A child of the PARENT of the work
// chain's topmost rotary node, so it follows table travel but never table
// rotation. 2026-09-11: the bounds box used to ride _workGrp and rotated
// with A — physically wrong on a rotary work chain (machine limits are
// joint limits, fixed in the room). Without a rotary on the work chain it
// IS _workGrp (3-axis and head-rotary-only machines: unchanged).
let machineFrameGrp: THREE.Group | null = null;
// Room-fixed toolpath parents under machineFrameGrp (2026-09-11), mirroring
// the table side one-to-one: roomOrigin/roomRotGroup follow the LIVE
// offsets (the programmed path), roomAnchor/roomRot are posed only by
// toolpath.apply from a bake's own terms. null when the work chain has no
// rotary (machineFrameGrp IS _workGrp — nothing to decouple).
let roomOrigin: THREE.Group | null = null;
let roomRotGroup: THREE.Group | null = null;
let roomAnchor: THREE.Group | null = null;
let roomRot: THREE.Group | null = null;
let _workGrp: THREE.Group | null = null;   // resolved from init.workGroup
let _toolGrp: THREE.Group | null = null;   // resolved from init.toolGroup

// Kinematics normalization lives in viewer/kinematics.ts — shared with the
// part-frame preview transform so both interpret machine.json identically.
// applyState() runs per animate frame; init.kinematics is stable across frames,
// so cache the normalized result by source identity and recompute only when
// init changes.
let _kinCacheSrc: ViewerInit["kinematics"] | null = null;
let _kinCacheVal: KinRuntime[] = [];
function normalizeKinematicsCached(kin: ViewerInit["kinematics"]): KinRuntime[] {
  if (kin === _kinCacheSrc) return _kinCacheVal;
  _kinCacheSrc = kin;
  _kinCacheVal = normalizeKinematics(kin);
  return _kinCacheVal;
}

// Static base position per group (the machine.json `translate`, unit-scaled),
// captured at scene build. applyState resets driven groups to these bases and
// composes DOFs on top, so a group can carry a static pivot offset AND any
// number of translate/rotate DOFs without them overwriting each other.
let _groupBase: Record<string, THREE.Vector3> = {};
const _toolBase = new THREE.Vector3();
// Reusable scratch — applyState is on the rAF hot path, keep it allocation-free.
const _kinQuat = new THREE.Quaternion();
const _tofsVec = new THREE.Vector3();
/** The physical tip offset of the last live pose — a change lifts the backplot's pen. */
let _bpTipOfs: [number, number, number] | null = null;

// Visual objects
let toolMarker: THREE.Group | null = null;
let toolCutterMesh: THREE.Mesh | null = null;
let toolBodyMesh: THREE.Mesh | null = null;
let _currentToolNum: number | null = null;
let _lastToolMeta: ToolMeta | null = null;
let workAxes: THREE.Group | null = null;
// The active-fixture triad's OWN group under _workGrp (table frame). It used
// to hang under workRotGroup ← workOrigin, i.e. at the raw fixture numbers —
// wrong under TOOL kinematics with G59 active (TOOL-frame numbers drawn as
// table coordinates: "the work origin hangs in space"). workOrigin itself
// stays at the raw numbers on purpose: the toolpath is right there by
// cancellation (partFrame peels the same offset). See activeFixtureFrame.ts.
let workAxesGroup: THREE.Group | null = null;
// The muted "program zero (machine)" marker: under identity kins, while the
// table sits away from the active fixture's touch-off angle, the room-fixed
// spot identity kins will send the tool to at program zero — the OTHER
// answer to "where is zero" (viewer/programZero.ts). Same shape as the
// triad: arrows in `ghostAxes` (the workzero layer toggles them), posed
// through `ghostGroup`.
let ghostAxes: THREE.Group | null = null;
let ghostGroup: THREE.Group | null = null;
// Marker labels (billboarded troika text, registered in _billboardLabels):
// three near-identical unlabeled triads were genuinely ambiguous
// (operator-caught) — each marker now says what it is. The active-fixture
// label is dynamic (fixture name from g5x_index, "· machine" when the
// stamp cannot place it on the part).
let workAxesLabel: Text | null = null;
let ghostLabel: Text | null = null;
let twpPlaneLabel: Text | null = null;
// Program-zero marker inputs: the part-frame machine (built once per
// viewer_init — _pfMachine JSON-copies, and programZero memoizes the chain
// by object identity) and the marker-only repaint diff.
let _markerMachine: PartFrameMachine | null = null;
let _markerDirty = true;
const _pvMarker = newMarkerInputsPrev();
const _markerScratch: { primary: ProgramZeroPose; ghost: ProgramZeroPose } = {
  primary: { pos: [0, 0, 0], x: [0, 0, 0], y: [0, 0, 0], z: [0, 0, 0] },
  ghost: { pos: [0, 0, 0], x: [0, 0, 0], y: [0, 0, 0], z: [0, 0, 0] },
};
// Surface map (probe heightmap) — owned by surfaceController.
const surface = createSurfaceController();
// Toolpath preview (feed/rapid/highlight lines, bounds box/labels/overflow) —
// owned by toolpathController. The HUD overflow flag stays here for the template.
const toolpathOverflow = ref(false);
const toolpathOverflowCount = ref(0);   // the validator's violation count behind the flag

// Pending layer visibility: stores calls made before scene objects exist
let pendingLayers: Map<Layer, boolean> | null = new Map();

// ---- Camera tracking ----
let trackingMode: "none" | "tool" | "wcs" = "none";

// ---- Render-on-demand ----
// _needsRender is set by anything that changes visible scene state (camera move,
// joint motion via applyState signature diff, layer toggle, theme change, etc.).
// animate() skips renderer.render() (and the prep work that feeds it — clipping
// plane transforms, billboard quaternion updates) when no flag set. Tween in
// flight and a non-zero tracking delta force a frame.
let _needsRender = true;
function requestRender() { _needsRender = true; }
// A change of the POSE alone — the joints' feedback, the table pose — waits
// for the decision in animate(): drawn only when something moved VISIBLY
// since the last draw (F16, plan R631–R633, viewer/renderBound.ts). On the
// real machine the encoder feedback moves on every status while the axes
// stand; the exact compare drew every status (1.6 M triangles, GPU behind).
let _poseDirty = false;
const _drawn = new DrawnReference();
/** The joints between the bounds planes' frame (machineFrameGrp) and the
 *  work group — the rotary chain of a 5-axis table; none where the two are
 *  one group — and their values in the applied state. Any change of them
 *  draws (a grazing clip edge slides far on a tiny relative move). */
let _clipChainJoints: number[] = [];
const _clipChainNow: number[] = [];
/** Since load, for the diagnostics (the guards of F16 read them). */
// decideN / decideMsSum / decideMsMax: the cost of a pose decision (the
// preparation and the bound), per decision — R633 asked for it at the built
// head; boundMsSum / boundMsMax: the bound's share alone (DrawnReference.decide)
/** Frame preparations, the one the last draw showed and the one a pose
 *  decision left undrawn (within half a px — getLabelBoxes' `shown`). */
let _prepSerial = 0, _drawnPrepSerial = 0, _skippedPrepSerial = 0;
const _drawStats = { draws: 0, poseSkip: 0, poseDraw: {} as Record<string, number>,
  /** Labels a draw showed not as their current text on its plate — the
   *  layout of an older text (LP-I01) or a text without its plate (LP-I07):
   *  never expected. */
  staleLabels: 0,
  decideN: 0, decideMsSum: 0, decideMsMax: 0, boundMsSum: 0, boundMsMax: 0 };
// renderer.info of the last main render (perf probe context).
let _glCalls = 0;
let _glLines = 0;

// Fresh per-call snapshot of the reassigned scene-graph pointers for the viewer
// controllers (they must never cache these — see viewer/viewerContext.ts).
function viewerCtx(): ViewerCtx {
  return { scene, workRotGroup, workOrigin, requestRender };
}

// Render-on-demand change detection. Replaces a per-tick JSON.stringify of all
// visually-relevant fields (~30 Hz) with cheap field-wise comparison against
// the last applied values. Arrays are copied only when they actually change.
const _pv: {
  jointPos: number[] | null; machinePos: number[] | null;
  g5x: number[] | null; g92: number[] | null; toolOffset: number[] | null;
  toolNum: number | null; toolDiam: number | null; toolLen: number | null; toolTableZ: number | null;
  toolMeta: unknown; rotationXy: number | null;
  /** Live fixture table (value-keyed — rows are re-copied each publish).
   *  A WCS-epoch preview re-adds per-fixture rows, so table edits must
   *  refresh the preview exactly like the active-fixture terms do. */
  wcsTableKey: string; wcsTable: WcsTableRow[] | null;
  /** The external Z offset (reader): a check basis records it — a note for
   *  a probe's braking range, not a sweep input (parity-ef F3). */
  eoffsetZ: number | null; eoffsetEnabled: boolean | null;
} = {
  jointPos: null, machinePos: null, g5x: null, g92: null, toolOffset: null,
  toolNum: NaN as unknown as number, toolDiam: NaN, toolLen: NaN, toolTableZ: NaN,
  toolMeta: undefined, rotationXy: NaN,
  wcsTableKey: "", wcsTable: null,
  eoffsetZ: null, eoffsetEnabled: null,
};
// Returns true if `next` differs from `prev`; when it differs, writes a fresh
// copy back into the owner so subsequent ticks compare against the new value.
function _numArrChanged(prev: number[] | null, next: unknown): boolean {
  const arr = Array.isArray(next) ? (next as number[]) : null;
  if (arr === null) return prev !== null;
  if (prev === null || prev.length !== arr.length) return true;
  for (let i = 0; i < arr.length; i++) if (prev[i] !== arr[i]) return true;
  return false;
}

// ---- Drawn over the machine, per layer (setLayerOnTop) ----
const _onTop: Record<OnTopLayer, boolean> = { ...ON_TOP_FALLBACK };

// ---- Unit scale ----
// 1 for mm machines, 1/25.4 for inch machines. Set in buildFromInit() from viewer_init.units.
let _unitScale = 1;

// ---- TWP plane visualization (P3.4) ----
// The live tilted-work-plane, drawn from the twp-helper comp's plane pins
// (status twp_plane: [ox,oy,oz, zx,zy,zz, xx,xy,xz], TABLE frame — the
// frame in which a table-fixed feature has constant coordinates, datum'd
// to coincide with machine coords at A=0; see status_runtime
// assemble_twp_plane and remap.py gui_update_twp).
// The group is attached under _workGrp (the A table's work group), whose
// local frame IS the table frame — applyState rotates it by the live A, so
// the plane rides the workpiece and is exact at EVERY table angle. The
// earlier MACHINE-frame pins drawn in this same rotating group double-
// counted A (wrong by the table angle, cancelling only at A=0); the
// table-frame storage is what removed that, not a change here. Not the
// scene root either: model chains carry static base translates (trsrn head
// chain at (-1000,1000,2000)), so a scene-root attach lands the plane a
// frame-offset away from the machine (operator-caught: invisible below the
// floor). Same attach rule as machineBoundsMesh. Heidenhain's simulation
// and the upstream TWP VTK GUI both draw this; the marker comments only
// ever carried it as numbers. Info-blue while TOOL kins is active;
// warn-amber when a plane is defined but the kins is back to identity
// (defined-but-inactive — the parked-in-TWP trap made visible). During
// simulation the PROGRAM's plane (viewer/twpPlaneFrame.ts) replaces it.
let twpPlaneGroup: THREE.Group | null = null;
let twpNormalArrow: THREE.ArrowHelper | null = null;
let twpPlaneMat: THREE.MeshBasicMaterial | null = null;
let twpGridMat: THREE.LineBasicMaterial | null = null;
// The plane's OPAQUE outline (viewer contrast plan, V4 / VK-03): the fill
// (12 %) and the inner grid (35 %) stay translucent, the edge carries the
// contrast (R2 on its drawn colour) and the state's pattern (dashed = stale).
let twpEdgeMat: THREE.LineDashedMaterial | null = null;
let _twpLayerOn = true;
// The plane's colours are the viewer palette's plane roles (viewer contrast
// plan, V4): --viewer-plane-active / -defined / -stale per theme.

// ---- Backplot (live toolpath history) — owned by backplotController ----
const backplot = createBackplotController(requestRender);
// Reused scratch vectors for the per-tick backplot append — avoids allocating
// two Vector3 every status tick (GC churn → motion-animation hiccups). The
// tool-tip world→work-local conversion (toolMarker/_workGrp) stays here in the
// orchestrator; only the ring-buffer push moved to the controller.
const _bpWorld = new THREE.Vector3();
const _bpLocal = new THREE.Vector3();
// Reused scratch for camera tracking — runs every rAF frame while tracking.
const _trackTarget = new THREE.Vector3();

let machineBoundsMesh: BoxEdges | null = null;
// The tool setter and the tool-change position (viewer/toolsetterMarker.ts
// decides where, viewer/pointMarker.ts draws the pin): the tool setter from
// the server-confirmed section (re-placed on every settings change), G30
// from GET /g30 — the parameter file as of the interpreter's last synch,
// read again whenever the interpreter comes back to idle (a G30.1, a Save in
// Settings › Toolsetter, a program end) — a display, no machine command.
let toolsetterMarker: PointMarker | null = null;
let _toolsetterLayerOn = true;
function applyToolsetterMarker() {
  if (!toolsetterMarker) return;
  const at = toolsetterPlacement(confirmedToolsetter());
  if (at) toolsetterMarker.position.set(at.x, at.y, at.topZ);
  toolsetterMarker.visible = !!at && _toolsetterLayerOn;
  requestRender();
}
watch(settingsVersion, applyToolsetterMarker);
let toolChangeMarker: PointMarker | null = null;
let _toolChangeLayerOn = true;
// The CONTROL POINT while the spindle tool's own offset is not in effect
// (operator 2026-10-01, viewer/toolOffsetState.ts): under G49 the DRO,
// zeroing and touch-off refer to the spindle nose, though the drawn
// (physical) tool sticks out. A pin there with its reason; posed in
// applyState next to the tip, shown with the Tool layer, never in a scrub.
let controlPointMarker: PointMarker | null = null;
let _controlPointLabel: Text | null = null;
const _cpDelta = new THREE.Vector3();
let _g30: G30Response | null = null;
let _g30Warned = false;
function applyToolChangeMarker() {
  if (!toolChangeMarker) return;
  const at = toolChangePlacement(_g30);
  if (at) toolChangeMarker.position.set(at.x, at.y, at.z);
  toolChangeMarker.visible = !!at && _toolChangeLayerOn;
  requestRender();
}
let _g30Timer: ReturnType<typeof setTimeout> | null = null;
/** Reads in flight are ORDERED (Codex R50 VP-I19): a reply — a failure too —
 *  applies only while no newer read was asked for and no confirmed value
 *  came (g30Shared); a rebuild asks again and the unmount ends them all.
 *  Two idle edges' reads answered in reverse used to put the pin back on
 *  the older position. */
let _g30Gen = 0;
/** Read the stored G30 again (debounced); a failure is said once, loudly,
 *  and shows no marker — never a position at 0. */
function refreshG30() {
  const gen = ++_g30Gen;   // every read still out is older than this one
  if (_g30Timer) clearTimeout(_g30Timer);
  _g30Timer = setTimeout(async () => {
    _g30Timer = null;
    let read: G30Response | null = null;
    let failure: unknown = null;
    try {
      read = await fetchG30();
    } catch (e) {
      failure = e;
    }
    if (gen !== _g30Gen) return;   // a newer read or a confirmed value is shown
    _g30 = read;
    if (!read?.ok && !_g30Warned) { _g30Warned = true; console.warn("[viewer] G30 not read:", read?.error ?? failure); }
    applyToolChangeMarker();
  }, 300);
}
// A confirmed read or save in Settings › Toolsetter moves the pin at once
// (Codex R50 VP-I18) — and outdates every read still out.
watch(g30Confirmed, c => {
  if (!c) return;
  _g30Gen++;
  _g30 = { ok: true, values: { ...c.values } };
  applyToolChangeMarker();
});
/** Every 3D label (operator 2026-12-13, viewer/labelPlate.ts): 13 CSS px
 *  of the viewer's text on a plate of the overlay card's chrome — the HUD
 *  card's pair (`--fg` / `--fg-muted` on `--panel` at `--overlay-alpha`),
 *  read here like the ground grid reads `--fg`: chrome, not a palette role
 *  a Custom colour moves. Re-read on every theme and palette change. */
function _labelStyle(): LabelStyle {
  const css = getComputedStyle(document.documentElement);
  const alpha = parseFloat(css.getPropertyValue("--overlay-alpha")) / 100;
  const radius = parseFloat(css.getPropertyValue("--radius-sm"));
  return {
    text: "#" + sceneForegroundFromTheme().getHexString(),
    muted: "#" + cssColor("--fg-muted", "#8b949e").getHexString(),
    plate: "#" + cssColor("--panel", "#121821").getHexString(),
    alpha: Number.isFinite(alpha) ? alpha : 0.92,
    radius: Number.isFinite(radius) ? radius : 3,
  };
}
/** A 3D label, registered for the billboard turn, the per-frame px pose and
 *  the theme. A label lays out in troika's worker AFTER the frame that added
 *  it, and the viewer renders on demand: every layout requests a render. */
function mkSceneLabel(text: string, kind: LabelKind, muted = false): Text {
  const t = makeSceneLabel({ text, kind, muted, fontSize: POINT_MARKER.labelPx,
    style: _labelStyle(), onLaidOut: requestRender });
  _billboardLabels.push(t);
  t.sync(requestRender);
  return t;
}
// The bounds' TYPE labels (package 4, plan Fassung 2 A'' — label variant
// (ii), Codex R62–R64's recommendation, the operator's choice 2026-10-02):
// "Machine bounds" at the machine box's (max, max, max) corner, "Program
// bounds" at the toolpath box's (min, min, max) one — apart even where the
// two boxes coincide; CSS-px sized like a pin's label. A label is drawn over
// the machine exactly when its BOX is (the layer's "On top", operator
// 2026-10-02 — setLayerOnTop); otherwise a model part hides it like the box.
// Posed per frame.
let _machineTypeLabel: THREE.Group | null = null;
let _programTypeLabel: THREE.Group | null = null;
/** Test seam: the operator's variant (i) render hides the type labels. */
let _boxTypeLabelsOn = true;
const _typeOff = new THREE.Vector3(), _typeUp = new THREE.Vector3();
const _machineCorner = new THREE.Vector3(), _programCorner = new THREE.Vector3();
function _mkTypeLabel(text: string, name: string, kind: LabelKind): THREE.Group {
  const g = new THREE.Group();
  g.name = name;
  g.add(mkSceneLabel(text, kind));
  g.visible = false;   // drawn on top or not by its box's layer (applyAllOnTop after the build)
  return g;
}
/** A type label's plate stands this far right of and above its corner (CSS px). */
const TYPE_LABEL_GAP_PX = 6;
/** Stand a type label at `at` (world), CSS-px sized, its plate 6 px up-right
 *  of the corner on screen, `row` rows higher (labelRows). */
function _poseTypeLabel(g: THREE.Group | null, at: THREE.Vector3 | null, hPx: number, row: number) {
  if (!g || !camera) return;
  g.visible = !!at && _boxTypeLabelsOn;
  if (!at || !g.visible) return;
  g.position.copy(at);
  g.scale.setScalar(worldPerPixel(camera, g, hPx));
  // the camera's own right and up: the diagnostics pose outside the frame loop too
  const t = g.children[0] as Text;
  _typeUp.set(0, 1, 0).applyQuaternion(camera.quaternion)
    .multiplyScalar(TYPE_LABEL_GAP_PX + LABEL_PLATE.heightPx / 2 + row * LABEL_ROW_PX);
  _typeOff.set(1, 0, 0).applyQuaternion(camera.quaternion)
    .multiplyScalar(TYPE_LABEL_GAP_PX + labelWidthPx(t) / 2).add(_typeUp);
  t.position.copy(_typeOff);
}
/** A type label's plate centre where row 0 puts it (CSS px), null while
 *  hidden. A label waiting for a new layout keeps its slot at its last width
 *  (labelSlotWidthPx — hidden meanwhile, its neighbours stay). */
function _typeLabelBox(g: THREE.Group | null, at: THREE.Vector3 | null, el: HTMLCanvasElement): LabelBox | null {
  if (!g || !at || !_boxTypeLabelsOn || !camera) return null;
  const w = labelSlotWidthPx(g.children[0] as Text);
  if (w === 0) return null;
  _pinPos.copy(at).project(camera);
  if (_pinPos.z > 1) return null;
  return { x: (_pinPos.x + 1) / 2 * el.clientWidth + TYPE_LABEL_GAP_PX + w / 2,
           y: (1 - _pinPos.y) / 2 * el.clientHeight - TYPE_LABEL_GAP_PX - LABEL_PLATE.heightPx / 2, w };
}

/** An axes label — "G54", the program-zero ghost, the work plane — stands
 *  over its triad (operator 2026-12-13: on its own origin in the top view):
 *  over the origin's x, as high as the highest arrow tip and 6 px more
 *  (axesLabelLift — a maximum, continuous), 13 CSS px at every zoom. */
interface AxesLabel { label: Text; frame: THREE.Object3D; len: number }
let _workZeroAxes: AxesLabel | null = null;
let _ghostAxesLabel: AxesLabel | null = null;
let _planeAxesLabel: AxesLabel | null = null;
const AXES_LABEL_GAP_PX = 6;
const _axO = new THREE.Vector3(), _axW = new THREE.Vector3(), _axS = new THREE.Vector3();
const _axTipW = [new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3()];
/** The triad's origin on screen (CSS px) and the label's lift over it
 *  (pointMarker.axesLabelScreen: the arrows clipped at the near plane); null
 *  while its layer or marker is hidden, the text empty, or the origin not
 *  in front of the eye. The walk starts at the label's PARENT — the label's
 *  own visibility is the placement's output (one writer, _placeLabels), and
 *  every axes label hangs under its own triad (the layer's switch). */
function _axesLabelScreen(a: AxesLabel | null, el: HTMLCanvasElement, tipLifts?: number[]): { x: number; y: number; lift: number } | null {
  if (!a || !camera || String(a.label.text ?? "") === "" || !a.label.parent) return null;
  let top: THREE.Object3D = a.label.parent;
  for (let p: THREE.Object3D | null = a.label.parent; p; p = p.parent) { if (!p.visible) return null; top = p; }
  if (top !== scene) return null;   // a group of a cleared scene
  a.frame.updateWorldMatrix(true, false);
  _axO.set(0, 0, 0).applyMatrix4(a.frame.matrixWorld);
  for (let i = 0; i < 3; i++)
    _axTipW[i]!.set(i === 0 ? a.len : 0, i === 1 ? a.len : 0, i === 2 ? a.len : 0).applyMatrix4(a.frame.matrixWorld);
  // a tip counts at most a label's room under the canvas top (Fable LP-C01)
  return axesLabelScreen(_axO, _axTipW, camera, el.clientWidth, el.clientHeight, tipLifts, AXES_LABEL_GAP_PX + LABEL_PLATE.heightPx);
}
function _axesLabelBox(a: AxesLabel | null, el: HTMLCanvasElement): LabelBox | null {
  const w = a ? labelSlotWidthPx(a.label) : 0;
  if (w === 0) return null;
  const s = _axesLabelScreen(a, el);
  if (!s) return null;
  return { x: s.x, y: s.y - s.lift - AXES_LABEL_GAP_PX - LABEL_PLATE.heightPx / 2, w };
}
/** Pose an axes label in its row; false when it has no place (hidden by
 *  the caller — never left standing in an old pose, Fable LP-B05). */
function _poseAxesLabel(a: AxesLabel | null, el: HTMLCanvasElement, hPx: number, row: number): boolean {
  const s = _axesLabelScreen(a, el);
  if (!s || !camera) return false;
  const { label, frame } = a!;
  const wpp = worldPerPixel(camera, frame, hPx);
  _axW.set(0, 0, 0).applyMatrix4(frame.matrixWorld)
    .addScaledVector(_markerUp, (s.lift + AXES_LABEL_GAP_PX + LABEL_PLATE.heightPx / 2 + row * LABEL_ROW_PX) * wpp);
  const parent = label.parent!;
  parent.updateWorldMatrix(true, false);
  label.position.copy(parent.worldToLocal(_axW));
  parent.getWorldScale(_axS);
  label.scale.setScalar(wpp / (_axS.x || 1));
  return true;
}
const _billboardLabels: Text[] = [];
const _bbQ = new THREE.Quaternion();  // reused for billboard parent compensation
const _markerUp = new THREE.Vector3();   // the camera's up in world, per frame (posePointMarker)
/** Every label's FIXED slot in the placement, in draw rank (LABEL_RANK):
 *  labelRows' hysteresis stays each label's own while others come and go. */
const LABEL_SLOTS = (Object.keys(LABEL_RANK) as LabelKind[]).sort((a, b) => LABEL_RANK[a] - LABEL_RANK[b]);
/** The labels' rows last frame (labelRows' hysteresis and the diag), per slot. */
let _labelRows: number[] = LABEL_SLOTS.map(() => 0);
const _labelRow = (k: LabelKind) => _labelRows[LABEL_SLOTS.indexOf(k)] ?? 0;
const _pinPos = new THREE.Vector3();
/** A shown pin's label centre where row 0 puts it and its plate's width, CSS px (null: not shown, behind the eye). */
function _pinLabelBox(m: PointMarker | null, el: HTMLCanvasElement): LabelBox | null {
  if (!m || !camera) return null;
  for (let p: THREE.Object3D | null = m; p; p = p.parent) if (!p.visible) return null;
  m.getWorldPosition(_pinPos).project(camera);
  if (_pinPos.z > 1) return null;
  const label = m.children.find(c => c instanceof Text) as Text | undefined;
  const w = label ? labelSlotWidthPx(label) : 0;
  if (w === 0) return null;
  return { x: (_pinPos.x + 1) / 2 * el.clientWidth, y: (1 - _pinPos.y) / 2 * el.clientHeight - LABEL_LIFT_PX, w };
}
/** The machine box's type-label corner (its (max, max, max) one) while it shows. */
function _machineTypeAnchor(): THREE.Vector3 | null {
  if (!machineBoundsMesh?.geo) return null;
  let shown = machineBoundsMesh.visible;
  for (let p = machineBoundsMesh.parent; p && shown; p = p.parent) shown = p.visible;
  if (!shown) return null;
  const P = machineBoundsMesh.geo.positions;
  let x = -Infinity, y = -Infinity, z = -Infinity;
  for (let i = 0; i < P.length; i += 3) { x = Math.max(x, P[i]!); y = Math.max(y, P[i + 1]!); z = Math.max(z, P[i + 2]!); }
  machineBoundsMesh.updateWorldMatrix(true, false);
  return machineBoundsMesh.localToWorld(_machineCorner.set(x, y, z));
}
/** Place and pose every 3D label (the frame preparation, after the camera's
 *  matrices): each label's centre where row 0 puts it, then the rows for
 *  all of them (labelRows — no two plates overlap), then each label posed
 *  in its row. `fresh` = false: a diagnostic outside the frame poses with
 *  the last frame's rows and spends no hysteresis. */
function _placeLabels(el: HTMLCanvasElement, fresh: boolean) {
  if (!camera) return;
  const hPx = el.clientHeight;
  _markerUp.set(0, 1, 0).applyQuaternion(camera.quaternion);
  const machineAt = _machineTypeAnchor();
  const programAt = toolpath.boxLabelAnchor(_programCorner);
  // the program's size in its type label (operator 2026-12-12, variant b)
  const prog = _programTypeLabel?.children[0] as Text | undefined;
  if (prog) {
    const dims = toolpath.boundsText();
    const want = dims ? `Program bounds · ${dims}` : "Program bounds";
    if (prog.text !== want) { prog.text = want; prog.sync(requestRender); }
  }
  const pins: Partial<Record<LabelKind, PointMarker | null>> = {
    toolsetter: toolsetterMarker, toolChange: toolChangeMarker, controlPoint: controlPointMarker };
  const axes: Partial<Record<LabelKind, AxesLabel | null>> = {
    programZeroGhost: _ghostAxesLabel, workZero: _workZeroAxes, workPlane: _planeAxesLabel };
  // a label shows only its CURRENT layout (LP-I01) — the one writer of a
  // label's own visibility (its layer and marker switch its parents)
  for (const t of _billboardLabels) { ensurePlate(t); t.visible = labelCurrent(t); }
  if (fresh) {
    _labelRows = labelRows(LABEL_SLOTS.map(k =>
      k === "machineBounds" ? _typeLabelBox(_machineTypeLabel, machineAt, el)
      : k === "programBounds" ? _typeLabelBox(_programTypeLabel, programAt, el)
      : k in axes ? _axesLabelBox(axes[k] ?? null, el)
      : _pinLabelBox(pins[k] ?? null, el)), _labelRows);
  }
  _poseTypeLabel(_machineTypeLabel, machineAt, hPx, _labelRow("machineBounds"));
  _poseTypeLabel(_programTypeLabel, programAt, hPx, _labelRow("programBounds"));
  for (const [k, a] of Object.entries(axes) as [LabelKind, AxesLabel | null][])
    if (a && !_poseAxesLabel(a, el, hPx, _labelRow(k))) a.label.visible = false;
  for (const [k, m] of Object.entries(pins) as [LabelKind, PointMarker | null][])
    if (m?.visible) posePointMarker(m, worldPerPixel(camera, m, hPx), _markerUp, _labelRow(k));
}
const boundsClipPlanes: THREE.Plane[] = [];
const insideBoundsClipPlanes: THREE.Plane[] = [];
const _localBoundsPlanes: THREE.Plane[] = [];
let machineMeshes: THREE.Mesh[] = [];

// Toolpath preview controller. Stable deps (clip-plane arrays mutated in place,
// disposeObject, the live colour getter,
// the HUD overflow ref) are bound once; apply() takes a fresh ToolpathCtx
// with the reassigned scene-graph pointers (never cached). The overflow ref
// is set from the per-line VALIDATOR at apply time — one source of truth
// with the marked lines (the old per-tick geometric box is gone).
const toolpath = createToolpathController({
  requestRender,
  boundsClipPlanes,
  insideBoundsClipPlanes,
  disposeObject,
  colors: () => palette,
  overflow: toolpathOverflow,
  overflowCount: toolpathOverflowCount,
  // Stale-path opacity from the design token (never a bare number here).
  staleOpacity: () => {
    const v = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--opacity-disabled"));
    return Number.isFinite(v) ? v : 0.4;
  },
  // The stale grey = background lifted toward the foreground by the token,
  // OPAQUE — see ToolpathDeps.staleOpacity.
  sceneBackground: () => (scene?.background instanceof THREE.Color ? scene.background : sceneBgFromTheme()),
  sceneForeground: () => cssColor("--fg", "#e6edf3"),
});
// A stale drawn path is muted (2026-09-05): while the gateway re-parses,
// or while the payload's fixture offsets / tool length are known to
// differ from the live ones, the operator sees "not current" on the
// geometry itself, not only in a chip.
// The DRAWN path's own state (VP188-02 E2, plan basiswechsel-last 3b, Codex
// VP193-01): the key of the bake whose geometry is on screen (set only when
// a path is APPLIED) against the key of the adopted preview at the live
// values (null where the path does not follow the offsets). A preview whose
// parse basis matches proves nothing about the geometry: an offset change
// held while the gateway re-parsed, or an adopted payload whose part-frame
// reply is still out, leave the drawn path behind — muted until it is not.
const drawnKey = ref<string | null>(null);
const wantKey = ref<string | null>(null);
// M1 (Codex R585/R586 MT-I95): the publication on screen is not current for
// the active load (previewValidity.ts) — drawn muted, its check not current
const previewFailedHere = shownPreviewInvalid;
const pathStaleNow = computed(() => !!previewRefresh.value || previewFailedHere.value || previewWcsStale.value || !!previewTloStale.value
  || !!previewTableStale.value || pathBehind(drawnKey.value, wantKey.value));
watch(pathStaleNow, (stale) => { toolpath.setStale(stale); requestRender(); }, { immediate: true });
// Machine bounds from the LIVE joint limits (status `joint_limits`, joint
// order → letters via viewer_init.axes), else the INI-derived viewer_init
// box. Memoized by value so the watcher fires only on a real change.
let _lastLiveBounds: MachineBox | null = null;
const liveMachineBounds = computed<MachineBox | null>(() => {
  const b = boundsFromJointLimits(vst.value?.joint_limits as JointLimits | null | undefined, viewerInit.value?.axes ?? []);
  if (sameBox(b, _lastLiveBounds)) return _lastLiveBounds;
  _lastLiveBounds = b;
  return b;
});
const effectiveBounds = computed<{ origin: Vec3; size: Vec3 } | undefined>(() => {
  const live = liveMachineBounds.value;
  if (live) return { origin: live.origin as Vec3, size: live.size as Vec3 };
  const mb = viewerInit.value?.machine_bounds;
  return (mb?.origin && mb?.size) ? { origin: mb.origin as Vec3, size: mb.size as Vec3 } : undefined;
});
watch(effectiveBounds, (mb) => {
  if (!machineBoundsMesh) return;   // buildFromInit applies the first box itself
  applyMachineBounds(mb);
  requestRender();
});
// Reused ctx object: a fresh object per call is avoidable gen-0 churn (GC
// pauses here are object-count driven). Safe to mutate in place —
// controllers read ctx fields synchronously and never retain it (contract in
// viewerContext.ts).
const _toolpathCtx: ToolpathCtx = {
  scene: null, workOrigin: null, workRotGroup: null, pathAnchor: null, pathRot: null,
  roomOrigin: null, roomRotGroup: null, roomAnchor: null, roomRot: null,
  units: undefined,
};
function toolpathCtx(): ToolpathCtx {
  _toolpathCtx.scene = scene;
  _toolpathCtx.workOrigin = workOrigin;
  _toolpathCtx.workRotGroup = workRotGroup;
  _toolpathCtx.pathAnchor = pathAnchor;
  _toolpathCtx.pathRot = pathRot;
  _toolpathCtx.roomOrigin = roomOrigin;
  _toolpathCtx.roomRotGroup = roomRotGroup;
  _toolpathCtx.roomAnchor = roomAnchor;
  _toolpathCtx.roomRot = roomRot;
  _toolpathCtx.units = viewerInit.value?.units;
  return _toolpathCtx;
}
let _machineEdgeLines: THREE.LineSegments[] = [];
let machineEdges = false;
let groundGrid: THREE.GridHelper | null = null;
let themeMedia: MediaQueryList | null = null;
let _groupDirMap: Record<string, string | null> = {};  // group → direction (x/y/z/null)
let _partGroupMap: Record<string, string | null> = {};  // partId → group

function resetBackplot() {
  backplot.reset();
}

// ── Default framing (WP5, review C) ──
// The radius of the machine MODEL (every non-stock mesh's world AABB
// corners) about a point — measured after scene.updateMatrixWorld(true),
// at the pose the scene is in. The travel box alone framed the XYZAC sim's
// 0.4 m envelope 0.94 m away while its 2.2 m base lay under the eye.
const _corner = new THREE.Vector3();
function _modelRadiusAbout(center: THREE.Vector3): number {
  if (!scene) return 0;
  scene.updateMatrixWorld(true);
  let r = 0;
  for (const mesh of machineMeshes) {
    if (mesh.userData.stock) continue;
    const geom = mesh.geometry;
    if (!geom.boundingBox) geom.computeBoundingBox();
    const bb = geom.boundingBox!;
    for (let i = 0; i < 8; i++) {
      _corner.set(i & 1 ? bb.max.x : bb.min.x, i & 2 ? bb.max.y : bb.min.y, i & 4 ? bb.max.z : bb.min.z);
      _corner.applyMatrix4(mesh.matrixWorld);
      r = Math.max(r, _corner.distanceTo(center));
    }
  }
  return r;
}

/** A point marker as drawn (the tool setter's, the tool change's): shown,
 *  its point (machine frame), where it lands on screen, drawn over the
 *  machine (depth test off). */
/** The bounds' geometry-anchored pattern for this view (package 4): each
 *  unit's cell count re-chosen with hysteresis (GeoDashState); only a change
 *  uploads its cells. Shown objects only. */
/** True when a box's dash cells were re-chosen (the pose decision draws then). */
function _updateBoundsPattern(): boolean {
  if (!camera || !renderer) return false;
  camera.updateMatrixWorld();   // a diagnostic calls this outside the frame loop too
  const w = renderer.domElement.clientWidth, h = renderer.domElement.clientHeight;
  if (!(w > 0 && h > 0)) return false;
  let changed = false;
  for (const g of [machineBoundsMesh, reachRoomMesh, reachPartMesh]) {
    if (!g?.geo) continue;
    let shown = g.visible;
    for (let p = g.parent; p && shown; p = p.parent) shown = p.visible;
    if (!shown) continue;
    g.updateWorldMatrix(true, false);
    if (g.geo.update(g, camera, w, h)) changed = true;
  }
  if (toolpath.updateBoxPattern(camera, w, h)) changed = true;
  return changed;
}

/** The frame probe (Codex R67): after a render, what was DRAWN — the end
 *  marks' screen lengths and each CSS-px object's scale against the scale
 *  the drawn camera implies. A diagnostic that re-poses before it reads
 *  (getBoxTicks) would hide a pose computed from a stale camera. */
let _frameProbe: { bars: number[]; scales: { name: string; factor: number }[] }[] | null = null;
function _probeFrame() {
  const cam = camera!, el = renderer!.domElement, w = el.clientWidth, h = el.clientHeight;
  const v = new THREE.Vector3();
  const px = (q: number[]) => { v.set(q[0]!, q[1]!, q[2]!).project(cam); return [(v.x + 1) * w / 2, (1 - v.y) * h / 2, v.z]; };
  const bars: number[] = [];
  for (const b of toolpath.boxTicks() ?? []) {
    const a = px(b.slice(0, 3)), c = px(b.slice(3));
    if (![a, c].every(q => q[0]! >= 0 && q[0]! <= w && q[1]! >= 0 && q[1]! <= h && Math.abs(q[2]!) < 1)) continue;
    const l = Math.hypot(c[0]! - a[0]!, c[1]! - a[1]!);
    if (l > 0.1) bars.push(l);
  }
  const scales: { name: string; factor: number }[] = [];
  for (const o of [toolsetterMarker, toolChangeMarker, controlPointMarker, _machineTypeLabel, _programTypeLabel] as (THREE.Object3D | null)[]) {
    if (o?.visible) scales.push({ name: o.name || "pin", factor: o.scale.x / worldPerPixel(cam, o, h) });
  }
  // the axes labels sit in scaled, rotated groups: their WORLD scale
  for (const a of [_workZeroAxes, _ghostAxesLabel, _planeAxesLabel]) {
    if (!a || !_axesLabelScreen(a, el)) continue;
    a.label.getWorldScale(_axS);
    scales.push({ name: `${labelKindOf(a.label)}Label`, factor: _axS.x / worldPerPixel(cam, a.frame, h) });
  }
  return { bars, scales };
}

function _markerDiag(m: PointMarker | null) {
  if (!m) return null;
  let shown = m.visible;
  for (let p = m.parent; p; p = p.parent) shown &&= p.visible;
  let screen: { x: number; y: number } | null = null;
  if (camera && renderer) {
    const rect = renderer.domElement.getBoundingClientRect();
    const w = m.getWorldPosition(new THREE.Vector3()).project(camera);
    screen = { x: rect.left + (w.x + 1) / 2 * rect.width, y: rect.top + (1 - w.y) / 2 * rect.height };
  }
  let onTop = true;
  m.traverse(o => { const mat = (o as THREE.Mesh).material as THREE.Material | undefined; if (mat && !Array.isArray(mat)) onTop &&= !mat.depthTest; });
  const label = m.children.find(c => c instanceof Text);
  const kind = label ? labelKindOf(label) : null;
  let labelScreen: { x: number; y: number } | null = null;
  if (label && camera && renderer) {
    const rect = renderer.domElement.getBoundingClientRect();
    const w = label.getWorldPosition(new THREE.Vector3()).project(camera);
    labelScreen = { x: rect.left + (w.x + 1) / 2 * rect.width, y: rect.top + (1 - w.y) / 2 * rect.height };
  }
  return { visible: shown, top: m.position.toArray(), screen, onTop, row: kind ? _labelRow(kind) : 0,
           renderOrder: label?.renderOrder ?? null, labelScreen };
}

/** World AABB per non-stock part — the e2e camera gate's "outside every
 *  part" oracle (window.__viewerDiag.getPartBounds). */
function _partWorldBounds(): { id: string; min: number[]; max: number[] }[] {
  if (!scene) return [];
  scene.updateMatrixWorld(true);
  const out: { id: string; min: number[]; max: number[] }[] = [];
  const box = new THREE.Box3();
  for (const mesh of machineMeshes) {
    if (mesh.userData.stock) continue;
    box.setFromObject(mesh);
    out.push({ id: String(mesh.userData.partId), min: box.min.toArray(), max: box.max.toArray() });
  }
  return out;
}

/** The ONE default pose for a travel box: target = its centre, eye along
 *  the default direction at max(travel rule, model sphere + near), near/far
 *  and the orbit floor from cameraFraming.ts — for both projections. */
function _framePose(box: THREE.Box3) {
  const size = new THREE.Vector3(); box.getSize(size);
  const center = new THREE.Vector3(); box.getCenter(center);
  const maxDim = Math.max(size.x, size.y, size.z);
  const radius = _modelRadiusAbout(center);
  const pose = defaultFramePose([center.x, center.y, center.z], maxDim, radius);
  return { center, maxDim, radius, pose, position: new THREE.Vector3(...pose.position) };
}

// The parallel eye stays OUTSIDE the whole scene — the ground grid, the
// machine, the drawn path (cameraFraming.orthoEyeDistance; operator
// 2026-09-30: the grid was cut off while orbiting — its far half passed
// behind the eye, which sat just outside the MODEL sphere). Pushed back
// along its own line of sight, never forward: the image does not change.
// Run for every rendered frame, so every way the eye moves (orbit, pan,
// view presets, Reset, a projection switch, tracking) is covered.
const _sceneBox = new THREE.Box3();
const _sceneSph = new THREE.Sphere();
const _eyeOff = new THREE.Vector3();
function _orthoEyeOutsideScene() {
  if (!(camera instanceof THREE.OrthographicCamera) || !controls) return;
  _sceneBox.makeEmpty();
  if (groundGrid) _sceneBox.expandByObject(groundGrid);
  for (const m of machineMeshes) _sceneBox.expandByObject(m);
  const pb = toolpath.pathWorldBox();
  if (pb) _sceneBox.union(pb);
  if (_sceneBox.isEmpty()) return;
  _sceneBox.getBoundingSphere(_sceneSph);
  const toCenter = controls.target.distanceTo(_sceneSph.center);
  const need = orthoEyeDistance(toCenter, _sceneSph.radius, camera.near);
  _eyeOff.subVectors(camera.position, controls.target);
  const d = _eyeOff.length();
  if (d > 0 && d < need) camera.position.copy(controls.target).addScaledVector(_eyeOff, need / d);
  const reach = Math.max(d, need) + toCenter + _sceneSph.radius;
  if (camera.far < reach) { camera.far = 2 * reach; camera.updateProjectionMatrix(); }
}

function _applyFrameLimits(near: number, far: number, minDistance: number) {
  if (!camera || !controls) return;
  camera.near = near;
  camera.far = far;
  controls.minDistance = minDistance;
}

// Frame camera to show the given bounding box.
// Handles both PerspectiveCamera (moves camera) and OrthographicCamera (sets frustum).
function frameToBounds(box: THREE.Box3) {
  if (!camera || !controls || box.isEmpty()) return;
  const { center, maxDim, pose, position } = _framePose(box);

  controls.target.copy(center);
  camera.up.set(0, 0, 1);
  _applyFrameLimits(pose.near, pose.far, pose.minDistance);

  if (camera instanceof THREE.OrthographicCamera) {
    const aspect = host.value ? (host.value.clientWidth / host.value.clientHeight) || 1 : 1;
    const halfH  = maxDim * 1.2;
    camera.top    =  halfH;  camera.bottom = -halfH;
    camera.right  =  halfH * aspect; camera.left = -halfH * aspect;
    camera.zoom   = 1;
  }
  camera.position.copy(position);

  camera.updateProjectionMatrix();
  controls.update();
}

// Generic view-direction setter — places the camera along `dir` from the orbit
// target at the current distance, with the given `up` vector. Used by both the
// named-preset setView() wrapper and the ViewCube overlay, which passes
// arbitrary directions for edges and corners.
//
// Pole nudge: when `dir` is parallel to `up` (e.g. top/bottom view with up=+Z),
// camera.lookAt() inside controls.update() is degenerate — and OrbitControls
// also can't compute azimuth, so subsequent dragging snaps. Tilting the
// position by ~0.06° off-pole sidesteps both issues without visible offset.
const TWEEN_MS = 300;
const _qStart = new THREE.Quaternion();
const _qEnd = new THREE.Quaternion();
const _qNow = new THREE.Quaternion();
const _backUnit = new THREE.Vector3(0, 0, 1); // camera local +Z (back direction)
let _tweenRaf = 0;
let _tweenStart = 0;
let _tweenDist = 0;

function easeInOutCubic(t: number): number {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}

function applyViewDirection(dir: THREE.Vector3, up: THREE.Vector3, animate = true) {
  if (!camera || !controls) return;
  const target = controls.target;
  const dist = camera.position.distanceTo(target);
  const dirN = dir.clone().normalize();
  const upN = up.clone().normalize();
  if (Math.abs(dirN.dot(upN)) > 0.9999) {
    const perpSeed = Math.abs(upN.x) < 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
    const perp = perpSeed.cross(upN).normalize();
    dirN.addScaledVector(perp, 0.001).normalize();
  }
  if (!animate) {
    camera.position.copy(target).addScaledVector(dirN, dist);
    camera.up.copy(upN);
    camera.updateProjectionMatrix();
    controls.update();
    return;
  }
  // Snap up immediately so OrbitControls' polar axis is consistent during the
  // tween. Capturing _qStart from the live camera quaternion lets a new tween
  // pick up smoothly from wherever the in-flight tween currently sits.
  camera.up.copy(upN);
  _qStart.copy(camera.quaternion);
  const endPos = target.clone().addScaledVector(dirN, dist);
  _qEnd.setFromRotationMatrix(new THREE.Matrix4().lookAt(endPos, target, upN));
  _tweenStart = performance.now();
  _tweenDist = dist;
  controls.enabled = false;
  if (_tweenRaf) cancelAnimationFrame(_tweenRaf);
  _tweenRaf = requestAnimationFrame(_tweenStep);
}

function _tweenStep() {
  if (!camera || !controls) {
    _tweenRaf = 0;
    return;
  }
  const t = Math.min(1, (performance.now() - _tweenStart) / TWEEN_MS);
  _qNow.copy(_qStart).slerp(_qEnd, easeInOutCubic(t));
  // Position derived from orientation around the orbit target: camera local +Z
  // (rotated by qNow) is the world-space "back" direction; the camera sits one
  // distance back from the target.
  const back = _backUnit.clone().applyQuaternion(_qNow);
  camera.position.copy(controls.target).addScaledVector(back, _tweenDist);
  camera.quaternion.copy(_qNow);
  if (t < 1) {
    _tweenRaf = requestAnimationFrame(_tweenStep);
  } else {
    _tweenRaf = 0;
    controls.enabled = true;
    controls.update();
  }
}

// Frame-fit tween: lerps camera position, orbit target, up vector, and (for
// ortho) frustum bounds + zoom over TWEEN_MS. Used by setView('reset') so the
// viewer eases back to the auto-frame instead of snapping. Shares _tweenRaf
// with the orientation tween so a new view request cancels any in-flight one.
type FrameTween = {
  posStart: THREE.Vector3; posEnd: THREE.Vector3;
  tgtStart: THREE.Vector3; tgtEnd: THREE.Vector3;
  upStart: THREE.Vector3;  upEnd: THREE.Vector3;
  ortho: null | {
    topStart: number;    topEnd: number;
    bottomStart: number; bottomEnd: number;
    leftStart: number;   leftEnd: number;
    rightStart: number;  rightEnd: number;
    zoomStart: number;   zoomEnd: number;
  };
};
let _frameTween: FrameTween | null = null;

function tweenFrameToBounds(box: THREE.Box3) {
  if (!camera || !controls || box.isEmpty()) return;
  const { center, maxDim, pose, position } = _framePose(box);

  // near/far don't need lerping — they only affect culling planes. Set immediately.
  // The ENDPOINT is the default pose (outside the model); the linear path
  // between the current eye and it is not certified — see cameraFraming.ts.
  _applyFrameLimits(pose.near, pose.far, pose.minDistance);

  const tgtEnd = center.clone();
  const upEnd = new THREE.Vector3(0, 0, 1);
  const posEnd: THREE.Vector3 = position;
  let ortho: FrameTween["ortho"] = null;

  if (camera instanceof THREE.OrthographicCamera) {
    const aspect = host.value ? (host.value.clientWidth / host.value.clientHeight) || 1 : 1;
    const halfH = maxDim * 1.2;
    ortho = {
      topStart: camera.top, topEnd: halfH,
      bottomStart: camera.bottom, bottomEnd: -halfH,
      rightStart: camera.right, rightEnd: halfH * aspect,
      leftStart: camera.left, leftEnd: -halfH * aspect,
      zoomStart: camera.zoom, zoomEnd: 1,
    };
  }

  _frameTween = {
    posStart: camera.position.clone(), posEnd,
    tgtStart: controls.target.clone(), tgtEnd,
    upStart: camera.up.clone(), upEnd,
    ortho,
  };
  _tweenStart = performance.now();
  controls.enabled = false;
  if (_tweenRaf) cancelAnimationFrame(_tweenRaf);
  _tweenRaf = requestAnimationFrame(_frameTweenStep);
}

function _frameTweenStep() {
  if (!camera || !controls || !_frameTween) {
    _tweenRaf = 0;
    return;
  }
  const f = _frameTween;
  const t = Math.min(1, (performance.now() - _tweenStart) / TWEEN_MS);
  const e = easeInOutCubic(t);
  camera.position.lerpVectors(f.posStart, f.posEnd, e);
  controls.target.lerpVectors(f.tgtStart, f.tgtEnd, e);
  camera.up.lerpVectors(f.upStart, f.upEnd, e).normalize();
  camera.lookAt(controls.target);
  if (f.ortho && camera instanceof THREE.OrthographicCamera) {
    camera.top    = f.ortho.topStart    + (f.ortho.topEnd    - f.ortho.topStart)    * e;
    camera.bottom = f.ortho.bottomStart + (f.ortho.bottomEnd - f.ortho.bottomStart) * e;
    camera.right  = f.ortho.rightStart  + (f.ortho.rightEnd  - f.ortho.rightStart)  * e;
    camera.left   = f.ortho.leftStart   + (f.ortho.leftEnd   - f.ortho.leftStart)   * e;
    camera.zoom   = f.ortho.zoomStart   + (f.ortho.zoomEnd   - f.ortho.zoomStart)   * e;
  }
  camera.updateProjectionMatrix();
  if (t < 1) {
    _tweenRaf = requestAnimationFrame(_frameTweenStep);
  } else {
    _tweenRaf = 0;
    _frameTween = null;
    controls.enabled = true;
    controls.update();
  }
}

function setView(p: ViewPreset) {
  if (!camera || !controls) return;

  if (p === "reset") {
    const b = _boundsWorldBox();
    if (!b) return;
    tweenFrameToBounds(b);
    return;
  }

  const dir = new THREE.Vector3();
  const up = new THREE.Vector3(0, 0, 1);

  switch (p) {
    case "z+":       dir.set(0, 0, 1);      break;
    case "z-":       dir.set(0, 0, -1);     break;
    case "x+":       dir.set(1, 0, 0);      break;
    case "x-":       dir.set(-1, 0, 0);     break;
    case "y-":       dir.set(0, -1, 0);     break;
    case "y+":       dir.set(0, 1, 0);      break;
    case "iso":      dir.set(1, -1, 0.8);   break;
    case "dimetric": dir.set(0.7, -0.7, 1); break;
  }

  applyViewDirection(dir, up);
}

const PERSP_FOV = 45;

function switchProjection() {
  if (!camera || !controls || !perspCam || !orthoCam) return;

  const target = controls.target.clone();
  const dist = camera.position.distanceTo(target);
  const aspect = host.value ? (host.value.clientWidth / host.value.clientHeight) || 1 : 1;

  if (!isOrtho.value) {
    // Perspective → Orthographic
    const halfH = dist * Math.tan(THREE.MathUtils.degToRad(PERSP_FOV / 2));
    orthoCam.top = halfH;
    orthoCam.bottom = -halfH;
    orthoCam.right = halfH * aspect;
    orthoCam.left = -halfH * aspect;
    orthoCam.near = perspCam.near;
    orthoCam.far = perspCam.far;
    orthoCam.position.copy(camera.position);
    orthoCam.up.copy(camera.up);
    orthoCam.zoom = 1;
    orthoCam.updateProjectionMatrix();
    camera = orthoCam;
  } else {
    // Orthographic → Perspective
    const effectiveHalfH = orthoCam.top / orthoCam.zoom;
    const newDist = effectiveHalfH / Math.tan(THREE.MathUtils.degToRad(PERSP_FOV / 2));
    const dir = camera.position.clone().sub(target).normalize();
    perspCam.position.copy(target).addScaledVector(dir, newDist);
    perspCam.up.copy(camera.up);
    perspCam.near = orthoCam.near;
    perspCam.far = orthoCam.far;
    perspCam.updateProjectionMatrix();
    camera = perspCam;
  }

  isOrtho.value = !isOrtho.value;
  controls.object = camera;
  controls.update();
}

// TWP plane pose/tint update (P3.4). Signature-gated: the status watcher
// calls this every tick, but pose math + re-render run only when the plane
// values, kins type, or layer toggle actually changed.
let _twpSig = "";
const _fixM = new THREE.Matrix4(), _fixX = new THREE.Vector3(), _fixY = new THREE.Vector3(), _fixZ = new THREE.Vector3();
const _twpZ = new THREE.Vector3();
const _twpX = new THREE.Vector3();
const _twpY = new THREE.Vector3();
const _twpM = new THREE.Matrix4();

// The PROGRAM's plane while simulating (from ScrubBar), null otherwise.
let _scrubPlane: number[] | null = null;

// A test seam (__viewerDiag.simulatePlane): the plane a simulation would draw,
// without the scrub chain that derives it from the program (kins spec,
// frames, WCS epochs) — undefined = no such override.
let _diagSimulatedPlane: number[] | null | undefined = undefined;
function _twpRefresh() {
  const d: any = status.value?.data;
  if (simMode.value || _scrubJoints || _diagSimulatedPlane !== undefined) {
    // Simulating: the model shows the PROGRAM, so the overlay must too.
    // No plane data for this point means the program has not established
    // one there — HIDE it. Falling through to live status would put a
    // machine fact on screen beside a simulated machine, which is the
    // incoherence this exists to remove. Staleness is a claim about the
    // live setup and is meaningless here, so it is never applied in sim.
    const plane = _diagSimulatedPlane !== undefined ? _diagSimulatedPlane : _scrubPlane;
    updateTwpPlane(plane, plane != null, planeView({ simulated: true, active: true, headMoved: false, datumMoved: false }));
    return;
  }
  const k = d?.kins_type == null ? -1 : Math.round(Number(d.kins_type));
  updateTwpPlane(d?.twp_plane, !!d?.twp_defined, planeView({
    simulated: false,
    // In effect = the helper's is-active AND the plane kinematics (the two
    // agree in operation; either missing is "defined", the cautious word).
    active: !!d?.twp_active && k === 2,
    headMoved: twpPoseStale(poseAbcOf(d), d?.rotary_abc, d?.twp_defined),
    datumMoved: twpDatumStale(d?.wcs_table?.[0], d?.twp_datum, d?.twp_defined, stampAForFixture(d?.wcs_prov_a, d?.wcs_prov_open, 1)),
  }));
}

function updateTwpPlane(plane: unknown, defined: boolean, view: PlaneView) {
  const shown = defined ? view : null;
  if (planeViewState.value?.hudWord !== shown?.hudWord) planeViewState.value = shown;
  if (!twpPlaneGroup) return;
  const ok = defined && Array.isArray(plane) && plane.length === 9 &&
    (plane as unknown[]).every((v) => Number.isFinite(Number(v)));
  // The state joins the signature or the tint would never repaint — a few
  // words, so live A jitter under the eps costs nothing.
  const sig = ok
    ? `${(plane as number[]).map((v) => Number(v).toFixed(4)).join(",")}|${view.role}|${view.label}|${view.arrowStale}|${_twpLayerOn}|${simMode.value}`
    : `off|${simMode.value}`;
  if (sig === _twpSig) return;
  _twpSig = sig;
  if (!ok || !_twpLayerOn) {
    if (twpPlaneGroup.visible) { twpPlaneGroup.visible = false; requestRender(); }
    return;
  }
  const p = (plane as number[]).map(Number);
  _twpZ.set(p[3]!, p[4]!, p[5]!);
  if (_twpZ.lengthSq() < 1e-9) {
    // A defined plane with a zero normal is not drawable — hide, honestly.
    if (twpPlaneGroup.visible) { twpPlaneGroup.visible = false; requestRender(); }
    return;
  }
  _twpZ.normalize();
  _twpX.set(p[6]!, p[7]!, p[8]!);
  _twpX.addScaledVector(_twpZ, -_twpX.dot(_twpZ));
  if (_twpX.lengthSq() < 1e-9) {
    // Degenerate X (parallel to the normal): any in-plane X will do for
    // drawing — derive one from the least-aligned world axis.
    _twpX.set(1, 0, 0);
    if (Math.abs(_twpZ.x) > 0.9) _twpX.set(0, 1, 0);
    _twpX.addScaledVector(_twpZ, -_twpX.dot(_twpZ));
  }
  _twpX.normalize();
  _twpY.crossVectors(_twpZ, _twpX);
  _twpM.makeBasis(_twpX, _twpY, _twpZ);
  twpPlaneGroup.quaternion.setFromRotationMatrix(_twpM);
  twpPlaneGroup.position.set(p[0]!, p[1]!, p[2]!);   // machine units = world units
  // The tint is an ATTENTION signal, not a claim: the plane itself still
  // rides the workpiece when the head solve goes stale, and the CHIP title
  // says which claim it is (head off-normal vs. a datum G54 has since
  // left). 2026-08-31 moved head-stale onto the 48 mm +Z arrow alone on the
  // "plane is not the stale thing" argument — semantically right, visually
  // invisible beside a 300 mm quad (operator: "why does a stale plane not
  // become red anymore?"). Either claim paints quad + grid; the arrow keeps
  // the head-stale tint as the pointer to WHAT is off.
  // Colour, label, edge pattern and arrow from ONE decision (planeView):
  // the label names the state at the object, a stale plane's edge is dashed,
  // and the arrow — the tool-normal claim — turns only for the head.
  const color = palette[view.role];
  if (twpNormalArrow) {
    (twpNormalArrow.line.material as THREE.LineBasicMaterial).color
      .set(view.arrowStale ? palette.planeStale : AXIS_HEX.z);
    (twpNormalArrow.cone.material as THREE.MeshBasicMaterial).color
      .set(view.arrowStale ? palette.planeStale : AXIS_HEX.z);
  }
  if (twpPlaneMat) twpPlaneMat.color.set(color);
  if (twpGridMat) twpGridMat.color.set(color);
  if (twpEdgeMat) {
    twpEdgeMat.color.set(color);
    twpEdgeMat.userData.role = view.role;
    twpEdgeMat.gapSize = view.dashed ? twpEdgeMat.dashSize * 0.6 : 0;
  }
  // the label names the state in words; its text is the label pair's
  // (a line colour as text held no 4.5 : 1 on the plate — 2026-12-13)
  if (twpPlaneLabel && twpPlaneLabel.text !== view.label) {
    twpPlaneLabel.text = view.label;
    twpPlaneLabel.sync(requestRender);
  }
  twpPlaneGroup.visible = true;
  requestRender();
}

// The stored toolpath and Rapids layers, and the SECTION of a finding
// navigated to on a hidden one (fixed palette P3, viewer/pathReveal.ts;
// Codex R31 VP-I03: the finding's move, never the whole hidden layer) —
// the stored choice is never rewritten.
const _pathLayers = { toolpath: true, rapids: true };
function applyPathLayers() {
  toolpath.setVisible(_pathLayers.toolpath);
  toolpath.setRapidsVisible(_pathLayers.rapids);
  toolpath.setReveal(sectionOf(pathReveal.value));
  requestRender();
}
watch(pathReveal, applyPathLayers);
// A finding's temporary view ends with the simulation and with the program.
watch(simMode, (on) => { if (!on) pathReveal.value = null; });
watch(viewerGcode, () => { pathReveal.value = null; });
function onFinding(onRapid: boolean, run: [number, number] | null) {
  pathReveal.value = revealFor(onRapid, _pathLayers, run);
}
function endPathReveal() { pathReveal.value = null; }
const pathRevealText = computed(() => revealText(pathReveal.value));

function setLayerVisible(layer: Layer, on: boolean) {
  if (pendingLayers) {
    pendingLayers.set(layer, on);
  }
  switch (layer) {
    case "backplot":
      backplot.setVisible(on);
      break;
    case "toolpath":
    case "rapids":
      // A CHANGED choice of either layer — here or from another client —
      // ends a finding's temporary view: the layer is the operator's. Every
      // settings refresh re-applies every layer (applyViewerDefaults), so an
      // unchanged value — a theme switch, another section saved — keeps it
      // (Codex R31 VP-I01).
      if (_pathLayers[layer] !== on) pathReveal.value = null;
      _pathLayers[layer] = on;
      applyPathLayers();
      break;
    case "machine":
      for (const m of machineMeshes) m.visible = on;
      for (const e of _machineEdgeLines) e.visible = on && machineEdges;
      break;
    case "groundGrid":
      if (groundGrid) groundGrid.visible = on;
      break;
    case "bounds":
      if (machineBoundsMesh) machineBoundsMesh.visible = on;
      break;
    case "toolsetter":
      _toolsetterLayerOn = on;
      applyToolsetterMarker();
      break;
    case "toolChange":
      _toolChangeLayerOn = on;
      applyToolChangeMarker();
      break;
    case "toolpathBounds":
      toolpath.setBoundsVisible(on);
      break;
    case "reachRoom":
      on &&= layerAvailable(layer, machineCapsOf(viewerInit.value));   // no rotary axis: not offered, so never drawn
      _reachRoomOn = on;
      if (reachRoomMesh) reachRoomMesh.visible = on;
      if (on) _reachRequest();
      break;
    case "reachPart":
      on &&= layerAvailable(layer, machineCapsOf(viewerInit.value));
      _reachPartOn = on;
      if (reachPartMesh) reachPartMesh.visible = on;
      if (on) _reachRequest();
      break;
    case "tool":
      if (toolMarker) toolMarker.visible = on;
      // The control-point pin follows the Tool layer AT ONCE (Codex R61
      // VP-I26: it waited for the next status): applyState decides it, live
      // or scrub — re-apply the last state, as a scrub pose does.
      if (_lastState && !pendingState) pendingState = _lastState;
      requestRender();
      break;
    case "workzero":
      // One layer for both "where is zero" markers: the active triad and
      // the muted "program zero (machine)" ghost (a tenth toggle for a
      // second marker of the same question would be toggle sprawl).
      if (workAxes) workAxes.visible = on;
      if (ghostAxes) ghostAxes.visible = on;
      break;
    case "workplane":
      _twpLayerOn = on;
      _twpSig = "";   // force the next refresh to re-evaluate visibility
      _twpRefresh();
      break;
    case "hud":
      hudVisible.value = on;
      break;
    case "surface":
      surface.setVisible(on);
      break;
  }
  requestRender();
}

/** "On top" per layer (Settings → Layers' column, operator 2026-09-30): the
 *  ONE mapping from a layer to what it draws. Depth test off AND a draw
 *  after the machine (viewer/onTop.ts); re-applied after every build that
 *  makes new objects — buildFromInit, the reach outlines, the markers (the
 *  toolpath controller keeps its own across programs). */
function setLayerOnTop(layer: OnTopLayer, on: boolean) {
  _onTop[layer] = on;
  switch (layer) {
    case "toolpath": toolpath.setOnTop("feed", on); break;
    case "rapids": toolpath.setOnTop("rapid", on); break;
    case "backplot": backplot.setDepthTest(!on); break;
    case "toolpathBounds":
      toolpath.setBoxOnTop(on);
      applyOnTop(_programTypeLabel, on, ON_TOP_ORDER.marker);   // a box's label follows its box
      break;
    case "bounds":
      applyOnTop(machineBoundsMesh, on, ON_TOP_ORDER.box);
      applyOnTop(_machineTypeLabel, on, ON_TOP_ORDER.marker);
      break;
    case "reachRoom": applyOnTop(reachRoomMesh, on, ON_TOP_ORDER.reach); break;
    case "reachPart": applyOnTop(reachPartMesh, on, ON_TOP_ORDER.reach); break;
    case "workzero":
      applyOnTop(workAxesGroup, on, ON_TOP_ORDER.marker);
      applyOnTop(ghostGroup, on, ON_TOP_ORDER.marker);
      break;
    case "workplane": applyOnTop(twpPlaneGroup, on, ON_TOP_ORDER.workplane); break;
    case "toolsetter": applyOnTop(toolsetterMarker, on, ON_TOP_ORDER.marker); break;
    case "toolChange": applyOnTop(toolChangeMarker, on, ON_TOP_ORDER.marker); break;
  }
  requestRender();
}
function applyAllOnTop() {
  for (const l of ON_TOP_LAYERS) setLayerOnTop(l, _onTop[l]);
}

function setTrackingMode(mode: "none" | "tool" | "wcs") {
  trackingMode = mode;
  requestRender();
}

// Used to ignore late async loads after rebuild
let buildToken = 0;

// ---------- Materials (muted colors requested) ----------
const MAT = {
  tool: new THREE.MeshStandardMaterial({ metalness: 0.2, roughness: 0.4 }),
  cutter: new THREE.MeshStandardMaterial({ metalness: 0.2, roughness: 0.4 }),
  frame: new THREE.MeshStandardMaterial(MACHINE_SURFACE),
  axisX: new THREE.MeshStandardMaterial(MACHINE_SURFACE),
  axisY: new THREE.MeshStandardMaterial(MACHINE_SURFACE),
  axisZ: new THREE.MeshStandardMaterial(MACHINE_SURFACE),
};

// Machine-part defaults come from viewer/palette.ts (one table for the
// scene build, the live recolor and the settings pickers).
MAT.frame.color.setHex(MACHINE_PALETTE.frame);
MAT.axisX.color.setHex(MACHINE_PALETTE.x);
MAT.axisY.color.setHex(MACHINE_PALETTE.y);
MAT.axisZ.color.setHex(MACHINE_PALETTE.z);
MAT.tool.color.set(palette.tool);      // shaft
MAT.cutter.color.set(palette.cutter);  // cutter

// Mark every shared MAT.* instance so disposeObject (viewer/disposal.ts) never
// frees them: one instance is reused across every rebuild and across machine
// part groups (groupMat/dirMat reference these), so disposing one on scene
// teardown would black out the next scene. Private clones (per-part color
// overrides, settings clones) are NOT marked and ARE disposed.
for (const m of Object.values(MAT)) m.userData._shared = true;

// ---------- helpers ----------
// disposeObject lives in viewer/disposal.ts (A2): it disposes private geometry
// AND private materials, skipping anything marked userData._shared (the STL
// cache geometries + the MAT.* materials, both reused across rebuilds). The
// old in-file version never disposed materials, so per-program/per-part
// materials leaked on every reconnect rebuild.

function clearScene() {
  groundGrid = null;
  if (!scene) return;
  while (scene.children.length) {
    const c = scene.children.pop()!;
    disposeObject(c);
  }
}

/** The box the viewer currently draws and clips against (live joint limits
 *  or the INI fallback) — what toolpathCtx hands the overlay gate. */
let _effectiveBounds: { origin: Vec3; size: Vec3 } | undefined;

/** Apply a machine-bounds box: the wireframe mesh, the six outward clip
 *  planes (rebuilt IN PLACE — the toolpath materials hold these arrays by
 *  reference), the camera's reframe box and the overlay gate's box. All in
 *  machine coordinates under machineFrameGrp. */
function applyMachineBounds(mb: { origin: Vec3; size: Vec3 } | undefined) {
  _effectiveBounds = mb;
  if (!machineBoundsMesh || !mb?.size || !mb?.origin) {
    if (!mb) console.warn("No machine bounds (live joint limits or viewer_init); bounds box will remain default");
    return;
  }
  const [sx, sy, sz] = mb.size, [ox, oy, oz] = mb.origin;
  machineBoundsMesh.setSize(sx, sy, sz);
  machineBoundsMesh.position.set(ox + sx / 2, oy + sy / 2, oz + sz / 2);
  // Clipping planes for the outside-bounds overlay (normals point outward),
  // stored in MACHINE-frame local space and transformed to world space each
  // rendered frame in animate().
  const [bx, by, bz] = mb.origin;
  const [bsx, bsy, bsz] = mb.size;
  if (bsx > 0 && bsy > 0 && bsz > 0) {
    _localBoundsPlanes.length = 0;
    _localBoundsPlanes.push(
      new THREE.Plane(new THREE.Vector3(-1, 0, 0),  bx),
      new THREE.Plane(new THREE.Vector3( 1, 0, 0), -(bx + bsx)),
      new THREE.Plane(new THREE.Vector3(0, -1, 0),  by),
      new THREE.Plane(new THREE.Vector3(0,  1, 0), -(by + bsy)),
      new THREE.Plane(new THREE.Vector3(0, 0, -1),  bz),
      new THREE.Plane(new THREE.Vector3(0, 0,  1), -(bz + bsz)),
    );
    boundsClipPlanes.length = 0;
    insideBoundsClipPlanes.length = 0;
    for (const p of _localBoundsPlanes) {
      boundsClipPlanes.push(p.clone());
      insideBoundsClipPlanes.push(p.clone().negate());
    }
  }
  if (_iniBox) {
    _iniBox.set(new THREE.Vector3(bx, by, bz), new THREE.Vector3(bx + bsx, by + bsy, bz + bsz));
  }
}

function ensureCoreGroups(init: ViewerInit) {
  if (!scene) return;

  // reset pointers
  for (const lbl of _billboardLabels) disposeSceneLabel(lbl);
  _billboardLabels.length = 0;
  workOrigin = null;
  workRotGroup = null;
  workAxes = null;
  workAxesGroup = null;
  ghostAxes = null;
  ghostGroup = null;
  machineBoundsMesh = null;
  _machineTypeLabel = _programTypeLabel = null;   // disposed with the scene
  _workZeroAxes = _ghostAxesLabel = _planeAxesLabel = null;   // their labels freed above
  reachRoomMesh = reachPartMesh = null;   // disposed with the scene; rebuilt from _reachData
  twpNormalArrow = null;
  twpEdgeMat = null;
  machineMeshes = [];
  _machineEdgeLines = [];
  _edgesBuilt = false;
  _edgeBuildToken++;
  // clearScene (run by buildFromInit before this) already disposed the old
  // tool marker and surface group via the scene graph; drop the dangling refs
  // so replaceToolMarker / surface.build don't operate on freed objects
  // (H3/H6 — a stale group would otherwise be double-disposed and a stale
  // toolMarker removed from the wrong parent).
  toolMarker = null;
  // Also drop the tool change-detection anchors: with them kept, needsRebuild
  // never fires for an unchanged tool, so after a mid-session rebuild the
  // (freed) marker was never recreated — invisible tool + dead backplot gate
  // until a real tool change. Nulling _currentToolNum builds the default
  // marker below; the next applyState tick rebuilds the real one from
  // status + the ToolMeta cache.
  _currentToolNum = null;
  _lastToolMeta = null;
  surface.forgetAfterSceneClear();
  toolpath.forgetAfterSceneClear();
  drawnKey.value = null;   // the geometry is gone — no key may vouch for it (Codex R194)

  // Clear old group references
  for (const key of Object.keys(groups)) delete groups[key];

  groups.root = new THREE.Group();
  scene.add(groups.root);

  // Build groups from config (or legacy hardcoded fallback)
  const grpDefs = init.groups ?? [
    { id: "x", parent: "root" },
    { id: "y", parent: "root" },
    { id: "z", parent: "y" },
    { id: "tool", parent: "z" },
  ];
  for (const g of grpDefs) {
    groups[g.id] = new THREE.Group();
    // Static pivot offset (e.g. rotary axis center not at parent origin)
    if (g.translate) {
      const [x, y, z] = g.translate;
      groups[g.id]!.position.set(x * _unitScale, y * _unitScale, z * _unitScale);
    }
  }
  for (const g of grpDefs) {
    const parent = g.parent === "root" ? groups.root : groups[g.parent];
    (parent ?? groups.root).add(groups[g.id]!);
  }

  // Capture each group's static base position (unit-scaled translate).
  // applyState resets kinematics-driven groups to these and composes DOFs on
  // top — static pivots survive translate DOFs on the same axis.
  _groupBase = {};
  for (const [id, g] of Object.entries(groups)) _groupBase[id] = g.position.clone();

  // Resolve work/tool group references
  _workGrp = groups[init.workGroup ?? grpDefs[0]?.id ?? "root"] ?? groups.root;
  _toolGrp = groups[init.toolGroup ?? "tool"] ?? groups.root;
  _toolBase.copy(_toolGrp.position);

  // Machine frame (see the declaration comment): parent = the parent of the
  // topmost rotary node on the work chain; static offset = the base
  // translates from the work group up to that rotary node (rotations are
  // zero there, so the composition is a plain sum). Linear DOFs BELOW the
  // topmost rotary (a slide riding a rotary table) are not tracked — none
  // of the shipped models has one.
  {
    const workId = init.workGroup ?? grpDefs[0]?.id ?? "root";
    const parentOf: Record<string, string> = {};
    for (const g of grpDefs) parentOf[g.id] = g.parent;
    const rotGroups = new Set(normalizeKinematicsCached(init.kinematics).filter(k => k.rotate).map(k => k.group));
    let topRot: string | null = null;
    for (let id: string | undefined = workId; id && id !== "root" && groups[id]; id = parentOf[id]) {
      if (rotGroups.has(id)) topRot = id;
    }
    _clipChainJoints = [];
    if (topRot) {
      const linId = parentOf[topRot];
      const linGrp = (linId && linId !== "root" && groups[linId]) ? groups[linId]! : groups.root!;
      machineFrameGrp = new THREE.Group();
      const chainGroups = new Set<string>();
      for (let id: string | undefined = workId; id && id !== "root" && groups[id]; id = parentOf[id]) {
        machineFrameGrp.position.add(_groupBase[id] ?? groups[id]!.position);
        chainGroups.add(id);
        if (id === topRot) break;
      }
      linGrp.add(machineFrameGrp);
      // every DOF between the planes' frame and the work (rotary or linear):
      // the clip edge on the work moves with exactly these (the pose decision)
      _clipChainJoints = normalizeKinematicsCached(init.kinematics)
        .filter(k => chainGroups.has(k.group)).map(k => k.joint);
    } else {
      machineFrameGrp = _workGrp;
    }
  }
  _drawn.invalidate();   // a new scene: nothing drawn to compare with
  roomOrigin = roomRotGroup = roomAnchor = roomRot = null;
  if (machineFrameGrp && machineFrameGrp !== _workGrp) {
    roomOrigin = new THREE.Group();
    machineFrameGrp.add(roomOrigin);
    roomRotGroup = new THREE.Group();
    roomOrigin.add(roomRotGroup);
    roomAnchor = new THREE.Group();
    machineFrameGrp.add(roomAnchor);
    roomRot = new THREE.Group();
    roomAnchor.add(roomRot);
  }

  // Work origin (DRO zero frame) — attached to the work/table group
  workOrigin = new THREE.Group();
  _workGrp.add(workOrigin);

  // Rotated sub-group: stock, axes, overflow, surface, toolpath all rotate
  // with the live WCS R value. Worker un-rotates vertices at parse time so
  // the toolpath is in raw program coords — rotation is applied here.
  workRotGroup = new THREE.Group();
  workOrigin.add(workRotGroup);

  // Baked-toolpath anchor (see the declaration comment): same parent as
  // workOrigin, posed by toolpath.apply only.
  pathAnchor = new THREE.Group();
  _workGrp.add(pathAnchor);
  pathRot = new THREE.Group();
  pathAnchor.add(pathRot);

  // Work zero XYZ arrows (color identifies axis — no text labels)
  workAxes = new THREE.Group();
  const _al = 60 * _unitScale;
  const _ah = _al * 0.15, _aw = _al * 0.08;
  workAxes.add(new THREE.ArrowHelper(new THREE.Vector3(1,0,0), new THREE.Vector3(), _al, AXIS_HEX.x, _ah, _aw));
  workAxes.add(new THREE.ArrowHelper(new THREE.Vector3(0,1,0), new THREE.Vector3(), _al, AXIS_HEX.y, _ah, _aw));
  workAxes.add(new THREE.ArrowHelper(new THREE.Vector3(0,0,1), new THREE.Vector3(), _al, AXIS_HEX.z, _ah, _aw));

  // Posed by placeWorkMarkers (NOT under workOrigin — see the declaration
  // comment).
  workAxesGroup = new THREE.Group();
  workAxesGroup.add(workAxes);
  workAxesLabel = mkSceneLabel("", "workZero");
  // under the triad, as the ghost's: the Work Zero layer hides both (Codex
  // R657 LP-I02 — a sibling stayed shown and kept a row)
  workAxes.add(workAxesLabel);
  _workZeroAxes = { label: workAxesLabel, frame: workAxes, len: _al };
  _workGrp.add(workAxesGroup);

  // The muted "program zero (machine)" marker — the same arrows at 0.6× and
  // half opacity, its own posed group; viewer/programZero.ts decides when.
  ghostAxes = new THREE.Group();
  const _dl = _al * 0.6;
  for (const [dir, hex] of [[[1, 0, 0], AXIS_HEX.x], [[0, 1, 0], AXIS_HEX.y], [[0, 0, 1], AXIS_HEX.z]] as const) {
    const ah = new THREE.ArrowHelper(new THREE.Vector3(...dir), new THREE.Vector3(), _dl, hex, _dl * 0.15, _dl * 0.08);
    (ah.line.material as THREE.LineBasicMaterial).transparent = true;
    (ah.line.material as THREE.LineBasicMaterial).opacity = 0.5;
    (ah.cone.material as THREE.MeshBasicMaterial).transparent = true;
    (ah.cone.material as THREE.MeshBasicMaterial).opacity = 0.5;
    ghostAxes.add(ah);
  }
  ghostLabel = mkSceneLabel("program zero (machine)", "programZeroGhost", true);   // muted: a colour, never an opacity
  ghostAxes.add(ghostLabel);
  _ghostAxesLabel = { label: ghostLabel, frame: ghostAxes, len: _dl };
  ghostGroup = new THREE.Group();
  ghostGroup.name = "programZeroGhost";   // the F16 ghost guard reads it by name
  ghostGroup.add(ghostAxes);
  ghostGroup.visible = false;
  _workGrp.add(ghostGroup);

  // ---- TWP plane (P3.4) — machine frame, hidden until a plane is defined ----
  {
    twpPlaneGroup = new THREE.Group();
    twpPlaneGroup.visible = false;
    const _ps = 300 * _unitScale;   // 300 mm-equivalent square
    twpPlaneMat = new THREE.MeshBasicMaterial({
      color: palette.planeActive, transparent: true, opacity: 0.12,
      side: THREE.DoubleSide, depthWrite: false,
    });
    twpPlaneGroup.add(new THREE.Mesh(new THREE.PlaneGeometry(_ps, _ps), twpPlaneMat));
    // Grid: hand-built LineSegments (GridHelper bakes vertex colors, which
    // would defeat the active/inactive tint swap).
    {
      const div = 10, half = _ps / 2, pos: number[] = [];
      for (let i = 0; i <= div; i++) {
        const c = -half + (i * _ps) / div;
        pos.push(c, -half, 0, c, half, 0, -half, c, 0, half, c, 0);
      }
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      twpGridMat = new THREE.LineBasicMaterial({
        color: palette.planeActive, transparent: true, opacity: 0.35, depthWrite: false,
      });
      twpPlaneGroup.add(new THREE.LineSegments(g, twpGridMat));
      // The opaque outline (VK-03): four edges, dashed while stale.
      const e = [[-half, -half], [half, -half], [half, half], [-half, half]];
      const ep: number[] = [];
      for (let i = 0; i < 4; i++) ep.push(e[i]![0]!, e[i]![1]!, 0, e[(i + 1) % 4]![0]!, e[(i + 1) % 4]![1]!, 0);
      const eg = new THREE.BufferGeometry();
      eg.setAttribute("position", new THREE.Float32BufferAttribute(ep, 3));
      twpEdgeMat = new THREE.LineDashedMaterial({ color: palette.planeActive, dashSize: 12 * _unitScale, gapSize: 0, depthWrite: false });
      twpEdgeMat.userData.role = "planeActive";
      const edge = new THREE.LineSegments(eg, twpEdgeMat);
      edge.computeLineDistances();
      twpPlaneGroup.add(edge);
    }
    // Origin triad in the PLANE's frame — Z is the plane normal (= tool
    // axis when TOOL kins is active).
    // 48 (was 80): the ACTIVE triad (60) is the DRO's truth and must
    // dominate — the plane's dominant cue is the 300 mm quad, not its triad.
    const _tl = 48 * _unitScale, _th = _tl * 0.15, _tw = _tl * 0.08;
    twpPlaneGroup.add(new THREE.ArrowHelper(new THREE.Vector3(1, 0, 0), new THREE.Vector3(), _tl, AXIS_HEX.x, _th, _tw));
    twpPlaneGroup.add(new THREE.ArrowHelper(new THREE.Vector3(0, 1, 0), new THREE.Vector3(), _tl, AXIS_HEX.y, _th, _tw));
    // +Z is the TOOL-NORMAL claim, so it is the element that carries the
    // stale warning (see updateTwpPlane) — keep a handle on it.
    twpNormalArrow = new THREE.ArrowHelper(new THREE.Vector3(0, 0, 1), new THREE.Vector3(), _tl, AXIS_HEX.z, _th, _tw);
    twpPlaneGroup.add(twpNormalArrow);
    twpPlaneLabel = mkSceneLabel("Plane", "workPlane");
    twpPlaneGroup.add(twpPlaneLabel);
    _planeAxesLabel = { label: twpPlaneLabel, frame: twpPlaneGroup, len: _tl };
    // _workGrp local frame = machine coordinates (see header comment) — and
    // the fresh group starts hidden, so the stale signature must be cleared
    // or an unchanged status would skip re-showing it after a rebuild.
    _workGrp!.add(twpPlaneGroup);
    _twpSig = "";
    _twpRefresh();
  }

  // ---- Backplot line (tool history in WORK coordinates) ----
  // Rebuild under the fresh _workGrp (reassigned each rebuild); the controller
  // replaces its prior line (clearScene already disposed the old one).
  backplot.build(_workGrp!, palette.backplot, !_onTop.backplot);

  // Default tool until the next viewer_state tick rebuilds the real one
  // (_currentToolNum was reset above, so a loaded tool re-triggers needsRebuild).
  if (_currentToolNum == null) {
    replaceToolMarker(buildToolGroup(6 * _unitScale, 60 * _unitScale, null));
  }



  // --- Machine bounds box — wireframe edges only, two-tone (a dark line
  // with light dashes, long ones — operator 2026-09-29): it reads on every
  // background and on every grey of the model. Built at its real size by
  // applyMachineBounds, never scaled (a scale would stretch the dashes) ---
  {
    machineBoundsMesh = makeBoxEdges([1, 1, 1], { color: palette.bounds, alt: palette.boundsAlt,
      width: MACHINE_BOX_PX, role: "bounds" });
    // MACHINE frame, never the rotating work group: the clip planes that
    // decide the yellow outside-bounds overlay live there (7a04909), and the
    // box that stayed under _workGrp swung with A while the clipping did not
    // — "yellow while inside the box" (operator, 2026-09-12). On rotary-free
    // work chains machineFrameGrp IS _workGrp.
    (machineFrameGrp ?? _workGrp)!.add(machineBoundsMesh);
  }
  // The tool setter and the tool-change position (operator 2026-09-29/30):
  // pins with a label in the MACHINE frame.
  toolsetterMarker = buildPointMarker({ color: palette.bounds, alt: palette.pin,
    label: mkSceneLabel("tool setter", "toolsetter"), name: "toolsetter" });
  (machineFrameGrp ?? _workGrp)!.add(toolsetterMarker);
  applyToolsetterMarker();
  toolChangeMarker = buildPointMarker({ color: palette.bounds, alt: palette.pin,
    label: mkSceneLabel("tool change (G30)", "toolChange"), name: "toolChange" });
  (machineFrameGrp ?? _workGrp)!.add(toolChangeMarker);
  applyToolChangeMarker();
  // the control point hangs where the tool group's position is expressed
  // (its parent): the tip and the pin are one offset apart in that frame
  _controlPointLabel = mkSceneLabel("control point · G49", "controlPoint");
  controlPointMarker = buildPointMarker({ color: palette.bounds, alt: palette.pin,
    label: _controlPointLabel, name: "controlPoint" });
  controlPointMarker.visible = false;
  (_toolGrp?.parent ?? _toolGrp ?? _workGrp)!.add(controlPointMarker);
  applyOnTop(controlPointMarker, true, ON_TOP_ORDER.marker);
  _machineTypeLabel = _mkTypeLabel("Machine bounds", "machineTypeLabel", "machineBounds");
  _programTypeLabel = _mkTypeLabel("Program bounds", "programTypeLabel", "programBounds");
  scene!.add(_machineTypeLabel, _programTypeLabel);
  refreshG30();
  // Reach envelope layer (2026-09-12): the cached solids re-hang under the
  // rebuilt frame groups; a new machine model recomputes (inputs key).
  if (_reachRoomOn || _reachPartOn) _reachRequest();

  // Apply tool colors
  MAT.tool.color.set(palette.tool);
  MAT.cutter.color.set(palette.cutter);
}

/**
 * Single owner of the tool marker (H3). Both the default-marker site
 * (ensureCoreGroups) and the live tool-change site (applyState) route through
 * here, so _toolGrp can never accumulate two markers: any prior one is removed
 * from its actual parent and disposed before the new one is added. Without this,
 * a tool-change landing during buildFromInit's async loadMachineAssets gap could
 * add a second marker, orphaning the first (its buildToolGeometry leaked).
 * disposeObject skips the shared MAT.tool/cutter; only the per-marker
 * geometry is freed.
 */
function replaceToolMarker(newGroup: THREE.Group) {
  if (toolMarker) {
    toolMarker.parent?.remove(toolMarker);
    disposeObject(toolMarker);
  }
  toolMarker = newGroup;
  _toolGrp?.add(toolMarker);
}

/** Build the physical tool. Imported holders are nominal library assemblies;
 * live placement requires an independently calibrated spindle gauge reference.
 * The tool group continues to use the signed active LinuxCNC tool offset. */
function buildToolGroup(diam: number, len: number, meta: ToolMeta | null): THREE.Group {
  const grp = new THREE.Group();
  const { cutter, shaft, why } = drawableToolGeometries(diam, len, meta, _unitScale);
  if (why) {
    console.error("[viewer] tool shape not drawn:", why);
    emitTelemetry("viewer.tool_shape_unusable", { tool: _currentToolNum, why });
  }

  toolCutterMesh = null;
  if (cutter) {
    toolCutterMesh = new THREE.Mesh(cutter, MAT.cutter);
    grp.add(toolCutterMesh);
  }
  toolBodyMesh = null;
  if (shaft) {
    toolBodyMesh = new THREE.Mesh(shaft, MAT.tool);
    grp.add(toolBodyMesh);
  }

  return grp;
}

/** A theme colour token (`--bg`, `--fg`, `--danger`, …) as a THREE colour.
 *  The tokens are plain hex per theme — THREE cannot parse color-mix(). */
function cssColor(name: string, fallback: string): THREE.Color {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return new THREE.Color(v || fallback);
}
function sceneBgFromTheme(): THREE.Color { return cssColor("--bg", "#0b0f14"); }

async function buildFromInit(init: ViewerInit) {
  if (!scene) return;

  buildToken++;
  const myToken = buildToken;

  clearScene();
  window.__viewerDiag = { ready: false };

  try {
    _unitScale = toolUnitsPerMillimeter(init.units);

    scene.background = sceneBgFromTheme();

    scene.add(createMachineLighting());

    ensureCoreGroups(init);
    // Capture the static assembly before the async load: live status can move
    // groups during that await. Grid placement must not depend on axis pose.
    scene.updateMatrixWorld(true);
    const baseFrames = new Map(Object.entries(groups).map(([id, group]) => [id, group.matrixWorld.clone()]));
    const modelBounds = new THREE.Box3();
    // Program-zero markers evaluate the same chain the part-frame worker
    // gets; one instance per build so the memoized chain stays warm.
    _markerMachine = _pfMachine(init);
    _markerDirty = true;
    // Machine bounds: the LIVE joint limits when the status carries them
    // (the TWP sim's Z window follows the kins mode through a HAL mux), else
    // the INI-derived viewer_init box. Re-applied by the watcher on change.
    applyMachineBounds(effectiveBounds.value);

    // Load all STL assets via the central cache (first caller fetches, others await same Promise)
    await loadMachineAssets(init);
    if (myToken !== buildToken) return;

    // Build group → material map from kinematics direction. Axis colors mark
    // LINEAR axes; rotary groups keep the frame material (machine.json part
    // colors are the intended way to distinguish rotary assemblies).
    const kinEntries = normalizeKinematicsCached(init.kinematics);
    const dirMat: Record<string, THREE.MeshStandardMaterial> = { x: MAT.axisX, y: MAT.axisY, z: MAT.axisZ };
    const groupMat: Record<string, THREE.MeshStandardMaterial> = {};
    _groupDirMap = {};
    _partGroupMap = {};
    for (const k of kinEntries) {
      const lindir = !k.rotate ? k.direction : null;
      groupMat[k.group] = (lindir ? dirMat[lindir] : null) ?? MAT.frame;
      _groupDirMap[k.group] = lindir;
    }

    const parts = init.parts ?? [];
    for (const p of parts) {
      const geom = getCachedGeometry(p.id);
      if (!geom) { console.warn(`No cached geometry for ${p.id}`); continue; }

      const grp = p.group ?? p.parent ?? null;  // support both new and legacy field names
      _partGroupMap[p.id] = grp;
      let mat: THREE.MeshStandardMaterial = (grp ? groupMat[grp] : null) ?? MAT.frame;

      // Per-part color override from settings; falls back to the optional
      // machine.json default color ([r,g,b] 0–1) when no override is set.
      const customColor = viewerDefaults.machineColors[p.id];
      if (customColor || p.color) {
        mat = mat.clone();
        // clone() deep-copies userData, so this inherited the shared MAT.*'s
        // _shared=true — clear it: this is a PRIVATE per-part clone that
        // disposeObject must free on teardown (else it leaks per rebuild).
        mat.userData._shared = false;
        // Tag like setMachinePartColor's clones so its revert/reuse paths
        // treat this clone identically (null → revert to default colour).
        mat.userData._clonedFor = p.id;
        if (customColor) mat.color.set(customColor);
        else mat.color.setRGB(p.color![0], p.color![1], p.color![2], THREE.SRGBColorSpace);
      }

      const mesh = new THREE.Mesh(geom, mat);
      mesh.userData.partId = p.id;  // tag for live color updates
      mesh.userData.stock = !!p.stock;  // excluded from the default-framing model sphere
      const t = p.translate ?? p.t;
      if (t) mesh.position.set(t[0] * _unitScale, t[1] * _unitScale, t[2] * _unitScale);
      const r = p.rotate ?? p.r;
      if (r) mesh.rotation.set(r[0], r[1], r[2]);
      mesh.scale.setScalar(_unitScale);  // convert mm STL geometry → machine-unit world

      const parent = (grp ? groups[grp] : groups.root) ?? groups.root!;
      parent.add(mesh);
      machineMeshes.push(mesh);
      if (!p.stock) {
        mesh.updateMatrix();
        if (!geom.boundingBox) geom.computeBoundingBox();
        const base = baseFrames.get(grp ?? "root") ?? baseFrames.get("root")!;
        const assembled = base.clone().multiply(mesh.matrix);
        modelBounds.union(geom.boundingBox!.clone().applyMatrix4(assembled));
      }
    }

    // Auto-frame to machine work envelope — use raw INI data (not setFromObject) so
    // the frame is immune to axis movement that may have shifted axis groups above.
    // Falls back to STL mesh world bounds if no bounds data present.
    {
      let autoBox = new THREE.Box3();
      const mb = _effectiveBounds ?? init.machine_bounds;
      if (mb?.size && mb?.origin) {
        const [ox, oy, oz] = mb.origin as [number, number, number];
        const [sx, sy, sz] = mb.size as [number, number, number];
        autoBox.set(new THREE.Vector3(ox, oy, oz),
                    new THREE.Vector3(ox + sx, oy + sy, oz + sz));
      } else if (machineMeshes.length > 0) {
        for (const m of machineMeshes) autoBox.expandByObject(m);
      }
      groundGrid = createGroundGrid(modelBounds.isEmpty() ? autoBox : modelBounds, _unitScale);
      if (groundGrid) scene.add(groundGrid);
      updateSceneTheme();
      _iniBox = autoBox.clone();
      frameToBounds(autoBox);
      _needsReframe = true;

      window.__viewerDiag = {
        ready: true,
        meshCount: machineMeshes.length,
        boundsValid: !autoBox.isEmpty(),
        timestamp: Date.now(),
        // Camera gate (WP5): where the eye is, where the parts are, and the
        // same view entry points the ViewCube / presets use.
        getCamera: () => camera && controls ? {
          position: camera.position.toArray(), target: controls.target.toArray(),
          near: camera.near, far: camera.far, ortho: camera instanceof THREE.OrthographicCamera,
          minDistance: controls.minDistance,
        } : null,
        getPartBounds: _partWorldBounds,
        /** The ground grid's nearest and farthest point along the line of
         *  sight (view-space depth) against the camera's near and far. */
        getGroundGridDepth: () => {
          if (!camera || !groundGrid) return null;
          camera.updateMatrixWorld();
          groundGrid.updateMatrixWorld();
          const pos = groundGrid.geometry.getAttribute("position");
          const v = new THREE.Vector3();
          let min = Infinity, max = -Infinity;
          for (let i = 0; i < pos.count; i++) {
            v.fromBufferAttribute(pos, i).applyMatrix4(groundGrid.matrixWorld).applyMatrix4(camera.matrixWorldInverse);
            min = Math.min(min, -v.z); max = Math.max(max, -v.z);
          }
          return { min, max, near: camera.near, far: camera.far };
        },
        getFrameBox: () => { const b = _boundsWorldBox(); return b ? { min: b.min.toArray(), max: b.max.toArray() } : null; },
        setView: (p: string) => setView(p as ViewPreset),
        // The ViewCube's faces and straight-view arrows (ViewCube diag()).
        getViewCube: () => viewCubeRef.value?.diag() ?? null,
        getDrawStats: () => ({ draws: _drawStats.draws, poseSkip: _drawStats.poseSkip, staleLabels: _drawStats.staleLabels,
          poseDraw: { ..._drawStats.poseDraw }, cubeDraws: viewCubeRef.value?.drawCount() ?? 0,
          decideN: _drawStats.decideN, decideMsSum: _drawStats.decideMsSum, decideMsMax: _drawStats.decideMsMax,
          boundMsSum: _drawStats.boundMsSum, boundMsMax: _drawStats.boundMsMax }),
        getPoseLag: _poseLagPx,
        watchPoseLag: (on: boolean) => { _lagProbe = on ? new Map() : null; requestRender(); },
        drewObject: (name: string) => {
          const o = scene?.getObjectByName(name);
          if (!o) return null;
          let drew = false;
          o.traverse(c => { if (_drawn.drew(c)) drew = true; });
          return drew;
        },
        // The frames as drawn from now on (Codex R67) — read without re-posing.
        startFrameProbe: () => { _frameProbe = []; },
        takeFrameProbe: () => { const f = _frameProbe ?? []; _frameProbe = null; return f; },
        // Test seam: hang `room` (a segment soup, machine frame) as the
        // Machine Reach outline — the plan's NAMED geometries (a chain with
        // two visible pieces); the worker's real envelope has no fixed shape.
        // Keyed to the current inputs, so a scheduled request keeps it.
        setReachSoup: (room: number[]) => {
          // The injected soup OWNS the reach outline from now on: neither a
          // worker reply in flight nor a later request (a limits or tool
          // change, a rebuild) replaces it — one did, under gate load
          // (2026-10-05). Never set outside this seam.
          _reachInjected = true;
          _reachReqId++;
          _reachData = { roomLines: Float32Array.from(room), partLines: null,
            info: { samples: 0, corners: 0, hullFaces: 0, notes: ["test seam"], ms: 0 } };
          _reachKey = _reachInputsKey() ?? "";
          _reachBuildMeshes();
        },
        // Zoom by `factor` about the orbit target (> 1 = closer): the
        // parallel camera's zoom, the perspective eye's distance.
        zoomBy: (factor: number) => {
          if (!camera || !controls || !(factor > 0)) return;
          if ((camera as THREE.OrthographicCamera).isOrthographicCamera) {
            const o = camera as THREE.OrthographicCamera;
            o.zoom *= factor;
            o.updateProjectionMatrix();
          } else {
            camera.position.sub(controls.target).multiplyScalar(1 / factor).add(controls.target);
          }
          controls.update();
          requestRender();
        },
        setViewDirection: (dir: number[], distance?: number) => {
          if (!camera || !controls) return;
          if (distance != null) {
            const d = new THREE.Vector3(dir[0]!, dir[1]!, dir[2]!).normalize();
            camera.position.copy(controls.target).addScaledVector(d, distance);
            controls.update();
            requestRender();
            return;
          }
          applyViewDirection(new THREE.Vector3(dir[0]!, dir[1]!, dir[2]!), new THREE.Vector3(0, 0, 1), false);
        },
        switchProjection,
        defaultFrameDir: [...DEFAULT_FRAME_DIR],
        // The palette as resolved and as DRAWN (design wave D8c): per role
        // the colour of the first material carrying that role in the scene
        // (materials are tagged userData.role), the tool's shared MATs and
        // the emissive of a tinted (collision) mesh.
        getPalette: () => {
          const drawn: Record<string, string> = {};
          scene?.traverse(o => {
            const m = (o as THREE.Mesh).material as (THREE.Material & { color?: THREE.Color }) | undefined;
            const role = m?.userData?.role as string | undefined;
            if (role && m?.color && !(role in drawn)) drawn[role] = "#" + m.color.getHexString();
          });
          drawn.tool = "#" + MAT.tool.color.getHexString();
          drawn.cutter = "#" + MAT.cutter.color.getHexString();
          const tinted = [...machineMeshes, toolCutterMesh, toolBodyMesh].find(mm => mm?.userData._clashOn);
          if (tinted) drawn.collision = "#" + (tinted.material as THREE.MeshStandardMaterial).emissive.getHexString();
          return { resolved: { ...palette }, drawn, mode: viewerDefaults.paletteMode };
        },
        // Put a part under the collision tint (or take it off) without a
        // sweep — the palette spec checks the tint follows a theme switch.
        // Every troika label in the scenes and how many have laid out (a
        // glyph layout exists) — the offline spec asks this directly; a
        // texture count compared with a moment before raced the first
        // labels, which build the shared glyph atlas.
        // Every role-tagged material as DRAWN (viewer contrast plan, R1/R2):
        // its kind — `fat` a screen-space line with its CSS-px width (every
        // path line's 2, part B), `dashed` / `basic` a GL line of one device
        // pixel — `dashed` the pair table's form cue on either, and its
        // opacity whether the colour needs compositing.
        // The part-B memory ledger (Codex R39 VP39-01): bytes by owner, CPU
        // per unique ArrayBuffer, GPU per buffer actually uploaded.
        getPathMemory: () => toolpath.pathMemory(),
        // VP188-02 E2: the drawn path's key against the wanted one, the hold
        getPathBasis: () => ({ drawn: drawnKey.value, want: wantKey.value,
          behind: pathBehind(drawnKey.value, wantKey.value), stale: pathStaleNow.value,
          hold: _hold.state, held: _hold.held, checkHeld: _hold.checkHeld, mode: _pfAppliedMode, wantMode: _wantMode,
          admission: _holdAdmission() }),
        // test seam: part-frame replies queued until released (a reply "still out")
        holdPartFrameReplies: (on: boolean) => { _pfHoldReplies = on; },
        setBakeDebounceMs: (ms: number) => { _pfWcsDebounceMs = ms; },
        failNextPartFrameReply: () => { _pfFailNext = true; },
        heldPartFrameReplies: () => _pfHeldReplies.length,
        getDebounceFired: () => ({ ..._debounceFired }),
        checkTimerPending: () => _colAutoPending,
        releasePartFrameReplies: () => {
          const q = _pfHeldReplies.splice(0);
          for (const ev of q) _pfOnReply(ev);
          return q.length;
        },
        // The drawn path's world box, and an explicit camera pose (Codex R39:
        // a segment through the near plane, e2e/fatpaths.viewer.spec.ts).
        getPathBox: () => { const b = toolpath.pathWorldBox(); return b ? { min: b.min.toArray(), max: b.max.toArray() } : null; },
        setCameraPose: (position: number[], target: number[]) => {
          if (!camera || !controls) return;
          camera.up.set(0, 0, 1);
          camera.position.set(position[0]!, position[1]!, position[2]!);
          controls.target.set(target[0]!, target[1]!, target[2]!);
          controls.update();
          requestRender();
        },
        getRoleMaterials: () => {
          const out: { role: string; kind: string; widthPx: number | null; dashed: boolean; opacity: number; transparent: boolean }[] = [];
          const seen = new Set<string>();
          scene?.traverse(o => {
            const m = (o as THREE.Mesh).material as (THREE.Material & { linewidth?: number }) | undefined;
            const role = m && !Array.isArray(m) ? m.userData?.role as string | undefined : undefined;
            if (!role) return;
            const kind = (m as any).isLineMaterial ? "fat" : (m as any).isLineDashedMaterial ? "dashed"
              : (m as any).isLineBasicMaterial ? "basic" : "other";
            if (seen.has(`${role}|${kind}`)) return;
            seen.add(`${role}|${kind}`);
            out.push({ role, kind, widthPx: kind === "fat" ? m!.linewidth ?? null : kind === "other" ? null : 1,
              dashed: kind === "dashed" || (kind === "fat" && !!(m as { dashed?: boolean }).dashed),
              opacity: m!.opacity, transparent: m!.transparent });
          });
          return out;
        },
        // The longest visible segment of a role on screen (CSS px, page
        // coordinates): its midpoint and unit direction — the viewer specs
        // sample the rendered pixels across it to measure the drawn width.
        projectRole: (role: string) => {
          let best: { x: number; y: number; dx: number; dy: number; length: number } | null = null;
          _projectRoleSegments(role, s => { if (s.length > (best?.length ?? 0)) best = s; });
          return best;
        },
        // Every visible segment of a role on screen (Codex R44 VP-I10: the
        // box dashes measured along each edge, not only the longest).
        projectRoleSegments: (role: string) => {
          const out: { x: number; y: number; dx: number; dy: number; length: number }[] = [];
          _projectRoleSegments(role, s => out.push(s));
          return out;
        },
        // The tool setter puck (operator 2026-09-29): shown (incl. every
        // parent), its top centre in the machine frame, and its screen point.
        // The drawn tool tip in the machine frame (the puck's frame) and the
        // backplot's size (Codex R44 ST-I03: G49 never moves the drawn tool).
        getToolTip: () => {
          if (!toolMarker) return null;
          const w = toolMarker.getWorldPosition(new THREE.Vector3());
          const frame = machineFrameGrp ?? _workGrp;
          if (frame) { frame.updateWorldMatrix(true, false); frame.worldToLocal(w); }
          return w.toArray();
        },
        getBackplot: () => ({ points: backplot.count, segments: backplot.segments }),
        getToolsetter: () => _markerDiag(toolsetterMarker),
        getToolChange: () => _markerDiag(toolChangeMarker),
        // The bounds' geometry-anchored pattern (package 4): per unit its
        // cell count, per segment its world ends and unit parameter — after
        // this frame's choice, so a test reads what is drawn.
        getBoundsPattern: (role: "bounds" | "toolpathBounds" | "reachRoom" | "reachPart") => {
          _updateBoundsPattern();
          if (role === "toolpathBounds") return toolpath.boxPattern();
          const g = role === "bounds" ? machineBoundsMesh : role === "reachRoom" ? reachRoomMesh : reachPartMesh;
          return g?.geo ? patternDiag(g) : null;
        },
        // The viewer canvas on the page (CSS px).
        canvasRect: () => {
          const r = renderer?.domElement.getBoundingClientRect();
          return r ? { left: r.left, top: r.top, right: r.right, bottom: r.bottom } : null;
        },
        // The toolpath box's dimension end marks (world, 6 floats each).
        getBoxTicks: () => { _updateBoundsPattern(); return toolpath.boxTicks(); },
        // The bounds' type labels: shown and where on the page.
        getBoxTypeLabels: () => {
          _updateBoundsPattern();
          if (renderer) _placeLabels(renderer.domElement, false);   // the last frame's rows
          const at = (g: THREE.Group | null) => {
            if (!g || !camera || !renderer) return null;
            const rect = renderer.domElement.getBoundingClientRect();
            const v = g.getWorldPosition(new THREE.Vector3()).project(camera);
            // the text and its plate: on top = both without a depth test
            let onTop = true;
            g.traverse(o => {
              const m = (o as THREE.Mesh).material as THREE.Material | THREE.Material[] | undefined;
              for (const x of m ? (Array.isArray(m) ? m : [m]) : []) onTop &&= !x.depthTest;
            });
            return { visible: g.visible, onTop, text: String((g.children[0] as Text).text),
              screen: { x: rect.left + (v.x + 1) / 2 * rect.width, y: rect.top + (1 - v.y) / 2 * rect.height } };
          };
          // one of each in the scene — a rebuild must not leave an old one
          let count = 0;
          scene?.traverse(o => { if (o.name === "machineTypeLabel" || o.name === "programTypeLabel") count++; });
          return { machine: at(_machineTypeLabel), program: at(_programTypeLabel), count };
        },
        setBoxTypeLabelsShown: (on: boolean) => { _boxTypeLabelsOn = on; requestRender(); },
        // World points on the page (CSS px), null for a point behind the camera.
        projectPoints: (points: number[][]) => {
          if (!camera || !renderer) return [];
          const rect = renderer.domElement.getBoundingClientRect();
          return points.map(p => {
            const v = new THREE.Vector3(p[0]!, p[1]!, p[2]!).applyMatrix4(camera!.matrixWorldInverse);
            if (v.z > -(camera as THREE.PerspectiveCamera).near) return null;
            v.applyMatrix4(camera!.projectionMatrix);
            const x = rect.left + (v.x + 1) / 2 * rect.width, y = rect.top + (1 - v.y) / 2 * rect.height;
            // on the viewer's canvas with a 10 px margin (the page is larger)
            const inside = x > rect.left + 10 && x < rect.right - 10 && y > rect.top + 10 && y < rect.bottom - 10;
            return { x, y, inside };
          });
        },
        // the control-point pin in the machine frame (getToolTip's frame)
        getControlPoint: () => {
          if (!controlPointMarker) return null;
          const w = controlPointMarker.getWorldPosition(new THREE.Vector3());
          const frame = machineFrameGrp ?? _workGrp;
          if (frame) { frame.updateWorldMatrix(true, false); frame.worldToLocal(w); }
          return { ...(_markerDiag(controlPointMarker) ?? {}), visible: controlPointMarker.visible, world: w.toArray(),
                   label: _controlPointLabel?.text ?? null };
        },
        // The tilted work plane as drawn (viewer contrast plan, V4): the label
        // on the object, the edge's role, pattern and opacity, the arrow's
        // claim and the HUD's word — one decision behind all of them.
        getPlane: () => {
          if (!twpPlaneGroup) return null;
          let shown = twpPlaneGroup.visible;
          for (let p = twpPlaneGroup.parent; p; p = p.parent) shown &&= p.visible;
          const arrow = twpNormalArrow ? "#" + (twpNormalArrow.line.material as THREE.LineBasicMaterial).color.getHexString() : null;
          return {
            visible: shown, label: twpPlaneLabel ? String(twpPlaneLabel.text) : null,
            role: (twpEdgeMat?.userData.role as string | undefined) ?? null, dashed: (twpEdgeMat?.gapSize ?? 0) > 0,
            edge: twpEdgeMat ? { color: "#" + twpEdgeMat.color.getHexString(), opacity: twpEdgeMat.opacity, transparent: twpEdgeMat.transparent } : null,
            arrowStale: arrow === palette.planeStale, hudWord: planeViewState.value?.hudWord ?? null,
          };
        },
        // Draw a plane as a simulation would (null = sim with no plane there,
        // undefined = back to live) — the seam past the scrub chain.
        simulatePlane: (plane: number[] | null | undefined) => { _diagSimulatedPlane = plane; _twpSig = ""; _twpRefresh(); },
        getLabels: () => {
          let total = 0, laidOut = 0;
          const labels: { text: string; kind: string; color: string; outline: number | string; plate: string | null;
            alpha: number | null; plateShown: boolean; depthTest: boolean | null }[] = [];
          scene?.traverse(o => {
            if (!(o instanceof Text)) return;
            const kind = labelKindOf(o), plate = labelPlateOf(o);
            // laid out = the layout of the text it carries now (LP-I01)
            total++; if (kind ? labelCurrent(o) : (o as any).textRenderInfo) laidOut++;
            if (!kind) return;
            const m = plate?.material as THREE.MeshBasicMaterial | undefined;
            labels.push({ text: String(o.text), kind, color: String(o.color), outline: o.outlineWidth as number | string,
              plate: m ? "#" + m.color.getHexString() : null, alpha: m?.opacity ?? null,
              plateShown: !!plate?.visible, depthTest: m ? m.depthTest : null });
          });
          return { total, laidOut, labels };
        },
        // Every shown label's plate: its screen rectangle (page CSS px) from
        // the plate mesh's OWN vertices (Codex R657 LP-I05: a rectangle
        // rebuilt from the layout hid a wrong geometry) under its current
        // matrices — the last PREPARED pose; `shown` says what the screen
        // shows of it with nothing pending: "drawn" (exactly), "skipped" (a
        // pose decision left it undrawn: within half a drawing-buffer px — F16,
        // Fable LP-B06, Codex R658 LP-I08) or "pending". An axes label adds its triad origin and each arrow tip's
        // height over it (px, up positive).
        getLabelBoxes: () => {
          type B = { kind: string; text: string; x0: number; y0: number; x1: number; y1: number;
            origin: { x: number; y: number } | null; tips: number[] | null };
          const boxes: B[] = [];
          if (!camera || !renderer) return { shown: "pending" as const, boxes };
          // a lost context shows nothing: "pending" until the restore's draw
          // (Codex R660 LP-I11)
          const lost = renderer.getContext().isContextLost();
          const rect = renderer.domElement.getBoundingClientRect();
          const v = new THREE.Vector3();
          const axes = [_workZeroAxes, _ghostAxesLabel, _planeAxesLabel];
          for (const t of _billboardLabels) {
            let shown = true;
            for (let p: THREE.Object3D | null = t; p && shown; p = p.parent) shown = p.visible;
            const plate = labelPlateOf(t), kind = labelKindOf(t);
            const pos = plate?.geometry.getAttribute("position");
            if (!shown || !plate?.visible || !kind || !pos || pos.count === 0) continue;
            let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
            for (let i = 0; i < pos.count; i++) {
              v.fromBufferAttribute(pos, i).applyMatrix4(plate.matrixWorld).project(camera);
              const sx = rect.left + (v.x + 1) / 2 * rect.width, sy = rect.top + (1 - v.y) / 2 * rect.height;
              x0 = Math.min(x0, sx); x1 = Math.max(x1, sx); y0 = Math.min(y0, sy); y1 = Math.max(y1, sy);
            }
            const tips: number[] = [];
            const s = _axesLabelScreen(axes.find(a => a?.label === t) ?? null, renderer.domElement, tips);
            boxes.push({ kind, text: String(t.text), x0, y0, x1, y1,
              origin: s ? { x: rect.left + s.x, y: rect.top + s.y } : null, tips: s ? tips : null });
          }
          // nothing may wait for a frame — a status applied before its frame
          // moved origin and tips already (Fable LP-C04)
          const idle = !lost && !_needsRender && !_poseDirty;
          const shown = !idle ? "pending" as const : _drawnPrepSerial === _prepSerial ? "drawn" as const
            : _skippedPrepSerial === _prepSerial ? "skipped" as const : "pending" as const;
          return { shown, boxes };
        },
        // Hide or show every label's PLATE (its text stays): the pixel probe
        // reads the scene behind a plate at the very pixel (LP-I06).
        setLabelPlatesShown: (on: boolean) => {
          for (const t of _billboardLabels) { const m = labelPlateOf(t)?.material; if (m) (m as THREE.Material).visible = on; }
          requestRender();
        },
        tintPart: (id: string, on: boolean) => { for (const m of _clashMeshes(id)) _tintMesh(m, on); requestRender(); },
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
        collisionTick: () => issueWitnessTick(),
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
        // The bodies the clash tint lights now (round B3: from the contact view).
        getClashTint: () => [..._clashOnIds].sort(),
        // The pose the simulation shows (null = live): joints, the sample's
        // tool offset and tool, its place and raw line — what the tint read.
        getScrubPose: () => (_scrubJoints ? { joints: [..._scrubJoints], tlo: _scrubTlo ? [..._scrubTlo] : null, tool: _scrubTool,
                                              cum: _scrubCum, line: _scrubLineNo } : null),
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
        getShownVersion: () => viewerGcode.value?.publishedVersion ?? null,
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
        getAppearance: () => ({
          grid: groundGrid ? {
            visible: groundGrid.visible,
            position: groundGrid.position.toArray(),
            color: Array.from(groundGrid.geometry.getAttribute("color").array).slice(0, 3),
          } : null,
          outlinedParts: _machineEdgeLines.filter(e => e.visible).length,
          parts: machineMeshes.map(mesh => ({
            id: mesh.userData.partId as string,
            normalsVersion: mesh.geometry.userData.machineNormalsVersion as number,
            position: mesh.getWorldPosition(new THREE.Vector3()).toArray(),
            color: (mesh.material as THREE.MeshStandardMaterial).color.getHexString(),
          })),
        }),
        getRenderInfo: () => {
          if (!renderer) return null;
          const m = renderer.info.memory;
          const r = renderer.info.render;
          return {
            geometries: m.geometries,
            textures: m.textures,
            programs: renderer.info.programs?.length ?? 0,
            calls: r.calls,
            triangles: r.triangles,
          };
        },
      };
    }

    // the witness ticks go to a check computing with the witness (Codex R186;
    // plan checks v3 §3: idle checks under the seam too)
    setWitnessTickSink(_colTick);
    // Per-emit context for the frame-timing probe (viewerPerf). Closes over
    // module-level state so it always reads live values; invoked once per
    // summary window, not per frame. Lets the trace correlate hiccups with
    // toolpath size and the backplot-ring-full memmove regime.
    setViewerPerfContext(() => ({
      feed_segs: toolpath.feedSegs,
      rapid_segs: toolpath.rapidSegs,
      backplot_pts: backplot.count,
      backplot_full: backplot.isFull,
      // What else was running when the window closed — a busy worker is
      // off the main thread but not off the machine (2026-09-09: the GPU
      // trailed 3–4 frames after every publish with the sweep re-running).
      sweep_busy: collisionBusy.value,
      sweep_pct: collisionBusy.value ? Math.round(collisionProgress.value * 100) : null,
      pf_pending: _pfPending,
      path_stale: pathStaleNow.value,
      // Chunked draw (2026-09-11): what the GPU was actually handed —
      // segments at the current draw ranges, chunk count, chunks inside the
      // frustum and outside-bounds overlays drawn (both from the last
      // updateCulling), draw calls / line primitives of the last main
      // render, and which display path built the lines.
      draw_segs: toolpath.drawSegs,
      room_segs: toolpath.roomSegs,
      lod_min: toolpath.lodMin,
      lod_max: toolpath.lodMax,
      lod_ms: toolpath.lodMs,
      chunks: toolpath.chunks,
      chunks_visible: toolpath.chunksVisible,
      overlay_chunks: toolpath.overlayChunks,
      frame_mixed: toolpath.frameMixed,
      gl_calls: _glCalls,
      gl_lines: _glLines,
      display_mode: _pfAppliedMode,
      // Three.js resource counts — monotonic growth over a long run is a
      // geometry/texture leak (the "~1 hr in" stutter suspect). Ride the 3 s
      // probe so leak detection shares one event line with heap + gap.
      geometries: renderer?.info.memory.geometries ?? 0,
      textures: renderer?.info.memory.textures ?? 0,
      ..._perfMemory(),
    }));

    // Apply any layer visibility that was requested before objects existed
    if (pendingLayers) {
      for (const [layer, on] of pendingLayers) {
        setLayerVisible(layer, on);
      }
      pendingLayers = null;
    }

    // If edge mode is active, lazily build edges now that meshes exist
    if (machineEdges) buildEdgesLazy();

    // Re-apply saved layer visibility (objects just created default to visible)
    const _freshVd = loadViewerDefaults();
    for (const layer of ALL_LAYERS) setLayerVisible(layer, _freshVd.layers[layer]);
    Object.assign(_onTop, _freshVd.onTop);
    applyAllOnTop();   // the objects just built start as built

    // Re-attach surface mesh: ensureCoreGroups() orphans the old surface group
    // (it lived under the previous workRotGroup), and the prop watcher only
    // fires on prop change — not on viewer rebuilds. Also covers the race
    // where surface_points arrived before scene/workOrigin existed.
    if (props.surfacePoints?.length) surface.build(viewerCtx(), props.surfacePoints, props.compGrid);

    // Re-apply the current program for the same reason: ensureCoreGroups reset
    // the toolpath controller (its lines lived under the previous workRotGroup)
    // and the viewerGcode watcher only fires on ref change — bulkData version-
    // dedupes, so a reconnect with an unchanged program never reassigns the ref.
    if (viewerGcode.value) applyGcode(viewerGcode.value);

    // Pre-compile every material's shader now that all geometry is in the
    // scene. Without this, the FIRST interactive frame does the compilation
    // for each material lazily — visible as a hitch right when the user
    // starts dragging the camera. Sync, runs inside the existing buildFromInit
    // loading window so users don't notice it.
    if (renderer && camera) renderer.compile(scene, camera);

  } catch (err) {
    console.error("buildFromInit failed:", err);
    emitTelemetry("viewer.build_failed", { error: String(err) });
    window.__viewerDiag = { ready: false, error: (err as Error).message };
  }
}

/** What the page itself holds, for the 3 s perf row (Firefox has no heap
 *  number): the drawn path's ledger (CPU bytes held, GPU bytes uploaded) and
 *  the collision contact tables with their views — a level that grows over
 *  repeated replacements is a leak (Codex R181 VP181-01). */
function _perfMemory(): Record<string, number> {
  const pm = toolpath.pathMemory();
  const cs = _contacts.stats();
  return {
    mem_path_cpu: pm.cpu.total,
    mem_path_gpu: pm.gpu.total,
    mem_contacts: cs.allocated,
    mem_contact_views: cs.views.published + cs.views.building,
  };
}

function applyState(init: ViewerInit, st: ViewerState) {
  // Drive machine axes from JOINT positions (spindle nose / carriage reference)
  const jp = st.joint_pos;
  if (!jp) return;

  if (!_workGrp || !_toolGrp) return;
  _lastState = st;

  const kinEntries = normalizeKinematicsCached(init.kinematics);
  // Scrub pose override: a non-null scrub value substitutes for the live
  // joint; null entries (UVW) and out-of-range indices fall back to live.
  const sj = _scrubJoints;
  const ax = (idx: number) => {
    if (sj && idx >= 0 && idx < sj.length) {
      const v = sj[idx];
      if (v != null) return v;
    }
    return idx >= 0 && idx < jp.length ? jp[idx]! : 0;
  };

  // Apply kinematics in three phases so transforms COMPOSE instead of
  // overwrite — a group may carry a static pivot translate plus any number of
  // translate/rotate DOFs (compound slides, trunnions), in any machine layout.
  //
  // Phase 1 — reset every driven group (and the tool group, which phase 3
  // composes onto) to its static base from machine.json.
  _toolGrp.position.copy(_toolBase);
  for (const k of kinEntries) {
    const g = groups[k.group];
    if (!g) continue;
    const base = _groupBase[k.group];
    if (base) g.position.copy(base);
    else g.position.set(0, 0, 0);
    g.quaternion.identity();
  }

  // Phase 2 — compose DOFs in machine.json order: translations accumulate
  // along their (precomputed unit) axes, rotations right-multiply, so multiple
  // entries per group are well-defined.
  for (const k of kinEntries) {
    const g = groups[k.group];
    if (!g) continue;
    const val = ax(k.joint) * k.sign;
    if (k.rotate) {
      _kinQuat.setFromAxisAngle(k.axisVec, THREE.MathUtils.degToRad(val));
      g.quaternion.multiply(_kinQuat);
    } else {
      g.position.addScaledVector(k.axisVec, val);
    }
  }
  // The clip chain as posed (a scrub pose included): the pose decision draws
  // on ANY change of these (an exact compare — no tolerance, R633).
  _clipChainNow.length = 0;
  for (const j of _clipChainJoints) _clipChainNow.push(ax(j));

  // Phase 3 — the tool TIP: shift the tool group by the tool's offset
  // relative to its (base or DOF-composed) position. Under a scrub pose the
  // SAMPLE's offset is what its joints were lifted with (schema 8) — live
  // tool_offset would put the tip a tool-length delta off the path after an
  // in-program G43 (the fresh-boot 22.000 class); a G49 segment of the
  // program still poses its tip at the control point (named limit, R45).
  // LIVE the drawn tool is the PHYSICAL one (Codex R44 ST-I03): its Z is the
  // spindle tool's TABLE offset WITH ITS SIGN (status tool_table_z — never
  // tool_length, a magnitude: a negative table offset drawn from it put the
  // tip 2 × L off, R45 ST-I04). G49 during a tool measurement zeroes the
  // active offset, and the drawn tip used to jump a tool length up while the
  // tool stayed where it was; under G43 with the spindle tool's own offset
  // both are the same. Without a table row no physical length is known: the
  // active (signed) offset, as before. X/Y stay the active offset's.
  let tipOk = false;
  if (_scrubJoints && _scrubTlo) {
    if (_scrubTlo.length >= 3) { _tofsVec.set(_scrubTlo[0] ?? 0, _scrubTlo[1] ?? 0, _scrubTlo[2] ?? 0); tipOk = true; }
  } else {
    const t = st.tool_offset;
    const len = st.tool_table_z ?? (t && t.length >= 3 ? t[2] : null);
    if (len != null) { _tofsVec.set(t?.[0] ?? 0, t?.[1] ?? 0, len); tipOk = true; }
  }
  if (tipOk) _toolGrp.position.sub(_tofsVec);
  // The control point (operator 2026-10-01): the tip + (physical − applied)
  // in the same frame — under G49 the spindle nose. Live only, Tool layer on.
  if (controlPointMarker) {
    const ost = _scrubJoints ? null : toolOffsetState(st);
    const show = !!ost && (ost.kind === "off" || ost.kind === "other") && tipOk && !!toolMarker?.visible;
    if (show) {
      const t = st.tool_offset;
      _cpDelta.set(_tofsVec.x - (t?.[0] ?? 0), _tofsVec.y - (t?.[1] ?? 0), _tofsVec.z - (t?.[2] ?? 0));
      controlPointMarker.position.copy(_toolGrp.position).add(_cpDelta);
      const word = `control point · ${ost!.kind === "off" ? (ost!.g49 ? "G49" : "no offset") : "other offset"}`;
      if (_controlPointLabel && _controlPointLabel.text !== word) { _controlPointLabel.text = word; _controlPointLabel.sync(requestRender); }
    }
    controlPointMarker.visible = show;
  }
  // The trail follows the machine, never a length: a changed physical offset
  // moves the drawn tip with no motion — lift the pen (no stroke to it).
  if (!_scrubJoints) {
    const lx = tipOk ? _tofsVec.x : 0, ly = tipOk ? _tofsVec.y : 0, lz = tipOk ? _tofsVec.z : 0;
    if (_bpTipOfs && (Math.abs(_bpTipOfs[0] - lx) > 1e-6 || Math.abs(_bpTipOfs[1] - ly) > 1e-6 || Math.abs(_bpTipOfs[2] - lz) > 1e-6)) backplot.lift();
    _bpTipOfs = [lx, ly, lz];
  }

  // Work origin offset: place DRO/work zero in machine space. RS274 order
  // (rotate_and_translate): machine = g5x + Rz(θ)·(program + g92), so the
  // effective origin is g5x + Rz(θ)·g92 — workRotGroup (child) applies the
  // rotation to program coords AND the g92 vector's share lives here. A
  // plain g5x+g92 sum deviates whenever G92 and G10 R are both active.
  // ONE formula with the baked-toolpath anchor (anchorTerms) so the live
  // origin and a baked path's anchor can never disagree; scratch objects
  // keep the per-frame loop allocation-free.
  _liveWcs.g5x = st.g5x_offset ?? _EMPTY_NUMS;
  _liveWcs.g92 = st.g92_offset ?? _EMPTY_NUMS;
  _liveWcs.rotationDeg = st.rotation_xy ?? 0;
  anchorTerms(_liveWcs, _liveAnchor);
  if (workOrigin) {
    workOrigin.position.set(_liveAnchor.ox, _liveAnchor.oy, _liveAnchor.oz);
    surface.place(surfaceMap.value !== null, _liveAnchor.oz);
    if (roomOrigin) roomOrigin.position.set(_liveAnchor.ox, _liveAnchor.oy, _liveAnchor.oz);
  }
  if (workRotGroup) {
    workRotGroup.rotation.z = _liveAnchor.thetaDeg * Math.PI / 180;
    if (roomRotGroup) roomRotGroup.rotation.z = _liveAnchor.thetaDeg * Math.PI / 180;
  }
  // The active-fixture triad and the machine ghost are posed by
  // placeWorkMarkers at the tail of this function (after the render diff).

  // ---- Tool visual: parametric profile (TIP stays at local z=0) ----
  {
    const liveToolNum = st.tool_number ?? null;
    // While scrubbing, the marker wears the SAMPLE's tool (schema 8): dims
    // from the parse-time table row, meta only if that tool was ever loaded
    // this session (getToolMeta) — never the loaded tool's meta on another
    // tool's dims. Leaving sim restores the loaded tool.
    const scrubTool = (_scrubJoints && _scrubTool != null && _scrubTool > 0 && _scrubTool !== liveToolNum)
      ? _scrubTool : null;
    const toolNum = scrubTool ?? liveToolNum;
    const meta: ToolMeta | null = scrubTool != null
      ? (getToolMeta(scrubTool) ?? null) : (st.tool_meta ?? null);
    let diamRaw: number | null | undefined = st.tool_diameter;
    let lenRaw: number | null | undefined = st.tool_length;
    if (scrubTool != null) {
      const d = toolDimsFor(scrubTool, viewerGcode.value?.parse_tlos, _unitScale, { diam: null, len: null });
      diamRaw = d.diam; lenRaw = d.len;
    }
    const { diam, len: visLen } = _toolVisual(diamRaw, lenRaw);

    // Determine if we need a rebuild
    const needsRebuild = (toolNum !== _currentToolNum && _toolGrp)
      // Reference compare, not JSON.stringify×2 per status (P4.3): lcncWs carries
      // over the SAME meta object while unchanged and produces a NEW one on an
      // actual tool/library change, so identity is the exact change signal.
      || (meta != null && meta !== _lastToolMeta)
      || (() => {
        // Same tool, same meta — check if diam/length changed
        const visMesh = toolBodyMesh ?? toolCutterMesh;
        if (!visMesh) return false;
        const r = diam * 0.5;
        const prev = (visMesh.userData.toolVis as any) || {};
        return Math.abs((prev.r ?? 0) - r) > 0.01 * _unitScale
            || Math.abs((prev.L ?? 0) - visLen) > 0.5 * _unitScale;
      })();

    if (needsRebuild) {
      if (toolNum !== _currentToolNum) {
        _currentToolNum = toolNum;
      }
      if (meta) {
        _lastToolMeta = meta;
        if (toolNum != null && scrubTool == null) setToolMeta(toolNum, meta);
      } else if (toolNum != null) {
        _lastToolMeta = getToolMeta(toolNum) ?? null;
      }

      // buildToolGroup sets the toolCutterMesh/toolBodyMesh module refs as a
      // side effect, so build BEFORE swapping in (replaceToolMarker disposes
      // the prior marker — never the shared MAT.*).
      replaceToolMarker(buildToolGroup(diam, visLen, _lastToolMeta));
      const visMesh = toolBodyMesh ?? toolCutterMesh;
      if (visMesh) visMesh.userData.toolVis = { r: diam * 0.5, L: visLen };
    }
  }


  
  // ---- Backplot update (use WORK tool-tip position directly) ----

  // Append the actual rendered tool tip position, expressed in work group local space.
  // This guarantees the backplot starts exactly at the tooltip (independent of joint_pos vs machine_pos nuances).
  // Never while scrubbing — the scrub pose is display-only and must not
  // fabricate machine motion history in the backplot.
  if (toolMarker && _workGrp && !_scrubJoints) {
    toolMarker.getWorldPosition(_bpWorld);
    // worldToLocal mutates its argument in place, so convert a copy. Refresh
    // the work group's world matrix through its ANCESTORS first: the tool
    // chain was just walked by getWorldPosition, but the table chain was
    // not, and a stale a_table rotation put backplot points one frame off.
    _workGrp.updateWorldMatrix(true, false);
    _bpLocal.copy(_bpWorld);
    _workGrp.worldToLocal(_bpLocal);
    backplot.push(_bpLocal.x, _bpLocal.y, _bpLocal.z);
  }

  // Render-on-demand: detect whether anything visually changed since the last
  // applied state. Status broadcasts arrive at ~30 Hz; without this diff we'd
  // render every status arrival even when joints are still. motion_line is not
  // a visual input: the current line is not drawn in 3D (operator 2026-09-28). Fields checked cover everything applyState mutates visually.
  // Cheap field-wise compare (no per-tick allocation) replaces JSON.stringify.
  const toolNum = st.tool_number ?? null;
  const toolDiam = st.tool_diameter ?? null;
  const toolLen = st.tool_length ?? null;
  const rotationXy = st.rotation_xy ?? null;
  const toolMeta = st.tool_meta ?? null;
  let changed = false;
  // The POSE inputs (the joints' feedback, F16): a change of these alone is
  // drawn only when it moved visibly — decided in animate() (_poseDirty).
  let poseChanged = false;
  if (_numArrChanged(_pv.jointPos, st.joint_pos)) { _pv.jointPos = st.joint_pos ? [...st.joint_pos] : null; poseChanged = true; }
  if (_numArrChanged(_pv.machinePos, st.machine_pos)) { _pv.machinePos = st.machine_pos ? [...st.machine_pos] : null; poseChanged = true; }
  if (_numArrChanged(_pv.g5x, st.g5x_offset)) { _pv.g5x = st.g5x_offset ? [...st.g5x_offset] : null; changed = true; _markerDirty = true; _pfScheduleWcsRefresh(); _colOnInputChange(st); }
  if (_numArrChanged(_pv.g92, st.g92_offset)) { _pv.g92 = st.g92_offset ? [...st.g92_offset] : null; changed = true; _markerDirty = true; _pfScheduleWcsRefresh(); _colOnInputChange(st); }
  // tool_offset is a transform input (joint-space math is G43-inclusive) only
  // for a payload without a known start: a seeded one resolves to its tool
  // basis, which moves with a re-decode at the verified basis (VP-I20) —
  // the live offset then only moves the markers (the machine's own state).
  if (_numArrChanged(_pv.toolOffset, st.tool_offset)) {
    _pv.toolOffset = st.tool_offset ? [...st.tool_offset] : null; changed = true; _markerDirty = true;
    if (!viewerGcode.value?.toolBasis) { _pfScheduleWcsRefresh(); _colOnInputChange(st); }
  }
  if (toolNum !== _pv.toolNum) { _pv.toolNum = toolNum; changed = true; }
  if (toolDiam !== _pv.toolDiam) { _pv.toolDiam = toolDiam; changed = true; _colOnInputChange(st); }
  if (toolLen !== _pv.toolLen) { _pv.toolLen = toolLen; changed = true; _colOnInputChange(st); }
  if ((st.tool_table_z ?? null) !== _pv.toolTableZ) { _pv.toolTableZ = st.tool_table_z ?? null; changed = true; }
  if (rotationXy !== _pv.rotationXy) { _pv.rotationXy = rotationXy; changed = true; _markerDirty = true; _pfScheduleWcsRefresh(); _colOnInputChange(st); }
  // recorded for the next check's basis only — no re-check (a compensation
  // moves it continuously during a run)
  _pv.eoffsetZ = typeof st.eoffset_z === "number" && Number.isFinite(st.eoffset_z) ? st.eoffset_z : null;
  _pv.eoffsetEnabled = typeof st.eoffset_enabled === "boolean" ? st.eoffset_enabled : null;
  // Fixture-table edits (review P2): only the rows the payload's
  // non-rewritten epochs actually RE-ADD participate in the change key
  // (W2 P5 — wcs_frames ships on every modern payload, so keying on the
  // whole stringified table made every idle table publish a change).
  if (viewerGcode.value?.wcsEvents?.length) {
    const tk = usedWcsRowsKey(viewerGcode.value.wcsEvents,
                              st.wcs_table as WcsTableRow[] | undefined);
    if (tk !== _pv.wcsTableKey) {
      _pv.wcsTableKey = tk;
      _pv.wcsTable = (st.wcs_table as WcsTableRow[] | undefined) ?? null;
      changed = true;
      _pfScheduleWcsRefresh(); _colOnInputChange(st);
    }
  }
  // The active fixture decides whether a programmed path follows the offsets.
  if ((st.g5x_index ?? 0) !== _wantIdx) { _wantIdx = st.g5x_index ?? 0; _wantDirty = true; }
  if (_wantDirty) { _wantDirty = false; _refreshWantKey(); }
  // tool_meta is null on the vast majority of ticks; the gateway sends a fresh
  // object only on a real change, so a reference compare is sufficient + cheap.
  if (toolMeta !== _pv.toolMeta) { _pv.toolMeta = toolMeta; changed = true; }
  // Program-zero markers: their inputs (kins type, fixture index, plane
  // pins, table pose, stamps, scrub) were never in this diff, so an M428
  // re-posed the triad without a repaint until the next jog (operator-
  // caught). Placed AFTER the diff so _pfWcs() reads the refreshed terms.
  // The table pose (rotary_abc) alone is a POSE input too: the markers are
  // re-posed, the decision draws them when they moved or were shown / hidden
  // (a ghost appears or goes at the stamp's 0.01° — MT632-01).
  const markerChange = markerInputsChange(_pvMarker, st, !!_scrubJoints);
  if (markerChange === "other") _markerDirty = true;
  if (_markerDirty) { _markerDirty = false; placeWorkMarkers(st); changed = true; }
  else if (markerChange === "pose") { placeWorkMarkers(st); poseChanged = true; }
  if (changed) _needsRender = true;
  else if (poseChanged) _poseDirty = true;
}

/** Pose the active-fixture triad and the machine ghost from the rule table
 *  in viewer/programZero.ts (pure — the scene only draws its answer). The
 *  groups hang under _workGrp, so a part-riding pose rides the table and
 *  the ghost's table-local coordinates hold it still in the room. */
function placeWorkMarkers(st: ViewerState) {
  if (!_markerMachine || !workAxesGroup || !ghostGroup) return;
  const trio = (typeof st.kins_pre_rot === "number" && typeof st.kins_primary_angle === "number"
    && typeof st.kins_secondary_angle === "number")
    ? [st.kins_pre_rot, st.kins_primary_angle, st.kins_secondary_angle] : null;
  const m = workMarkers({
    machine: _markerMachine, wcs: _pfWcs(), kinsType: st.kins_type, g5xIndex: st.g5x_index,
    frame: trio, rotaryAbc: st.rotary_abc, provA: st.wcs_prov_a, provOpen: st.wcs_prov_open, scrub: !!_scrubJoints,
  }, _markerScratch);
  _poseMarker(workAxesGroup, m.primary?.pose ?? null);
  if (m.primary && workAxesLabel && workAxesLabel.text !== m.primary.label) {
    workAxesLabel.text = m.primary.label;
    workAxesLabel.sync(requestRender);
  }
  _poseMarker(ghostGroup, m.ghost);
}
function _poseMarker(g: THREE.Group, p: ProgramZeroPose | null) {
  if (!p) { g.visible = false; return; }
  g.position.set(p.pos[0], p.pos[1], p.pos[2]);
  _fixM.makeBasis(_fixX.set(...p.x), _fixY.set(...p.y), _fixZ.set(...p.z));
  g.quaternion.setFromRotationMatrix(_fixM);
  g.visible = true;
}

// ---- Part-frame ("path on part") preview — rotary-aware toolpath ----
// When the program sweeps a rotary axis (viewerGcode carries feedAbc/rapidAbc)
// and the machine's work/tool chain has a rotary DOF, the programmed XYZ
// polyline is not the tool-versus-workpiece path. partFrameWorker resamples
// and transforms it through the machine.json chain (same kinematic truth as
// the live scene) so the preview overlays the backplot. The controller is
// mode-blind: it just receives a derived ViewerGcode. Bounds/overflow stay in
// programmed (machine) space — that is the correct space for machine limits.
let _pfWorker: Worker | null = null;
let _pfReqId = 0;
let _pfPending = false;   // a part-frame transform is in flight (perf-probe context)
// Resident-payload bookkeeping (item 7, 2026-09-05): which ViewerGcode the
// worker currently holds, and its id on the wire. A transform request
// carries only the terms; the streams cross once per program.
let _pfLoadedFor: ViewerGcode | null = null;
let _pfPayloadId = 0;
let _pfAppliedMode: "part" | "programmed" | null = null;
// The key of the part-frame request in flight: the reply that applies sets it
// as drawn (VP188-02 E2 3b) — request, anchor and key from one snapshot.
let _pfKeyFor: { id: number; key: string } | null = null;
// Test seam (__viewerDiag.holdPartFrameReplies): replies queued until released.
let _pfHoldReplies = false;
// wantKey is renewed once per status frame, after ALL its fields (Codex R194).
let _wantDirty = false;
// The re-bake's debounce (300 ms); a test seam stretches it to make a pending
// timer observable (__viewerDiag.setBakeDebounceMs).
let _pfWcsDebounceMs = 300;
// The display the preview mode asks for (part or programmed), decided at every
// applyGcode — never changed by a fallback: a programmed path drawn because the
// part frame failed is no current path on the part (VP193-01, Codex R194).
let _wantMode: BakeMode | null = null;
// Test seam (__viewerDiag.failNextPartFrameReply): the next reply is a failure.
let _pfFailNext = false;
let _wantIdx = -1;
const _pfHeldReplies: MessageEvent[] = [];
// The anchor the in-flight part-frame request was baked against — applied
// together with its reply (never from live status).
let _pfAnchorFor: { id: number; anchor: AnchorTerms } | null = null;
const _EMPTY_NUMS: number[] = [];
const _liveWcs: PartFrameWcs = { g5x: _EMPTY_NUMS, g92: _EMPTY_NUMS, rotationDeg: 0 };
const _liveAnchor: AnchorTerms = { ox: 0, oy: 0, oz: 0, thetaDeg: 0 };
let _pfWcsTimer: ReturnType<typeof setTimeout> | undefined;

function _pfGetWorker(): Worker {
  if (!_pfWorker) {
    if (_unmounted) console.error("[partFrame] a worker asked for after the viewer's teardown (VP-I133)");
    _pfWorker = new Worker(new URL("./viewer/partFrameWorker.ts", import.meta.url), { type: "module" });
    _pfWorker.onmessage = (ev: MessageEvent) => {
      if (_pfHoldReplies) { _pfHeldReplies.push(ev); return; }
      if (_pfFailNext) {
        _pfFailNext = false;
        _pfOnReply({ data: { id: (ev.data as { id: number }).id, error: "test seam: transform failed" } } as MessageEvent);
        return;
      }
      _pfOnReply(ev);
    };
    _pfWorker.onerror = (ev) => {
      console.error("[partFrame] worker error — programmed preview used:", ev.message);
      if (viewerGcode.value) _applyProgrammed(viewerGcode.value);
    };
  }
  return _pfWorker;
}
/** The part-frame worker's reply: the baked streams applied under THEIR
 *  request's anchor, and that request's key set as drawn (VP188-02 E2 3b). */
function _pfOnReply(ev: MessageEvent) {
  timeSpan("path_reply", () => {
    const m = ev.data as { id: number; error?: string; needPayload?: number; feedPos?: Float32Array; feedLines?: Uint32Array; feedLineIndex?: LineIndex; rapidPos?: Float32Array; rapidDist?: Float32Array; feedBreaks?: Uint32Array; rapidBreaks?: Uint32Array; feedSrc?: Uint32Array; rapidSrc?: Uint32Array; feedRoom?: Uint8Array; rapidRoom?: Uint8Array; frameFlips?: number; feedOutside?: Uint8Array; rapidOutside?: Uint8Array; feedLod?: Uint32Array[]; rapidLod?: Uint32Array[]; lodTols?: number[]; lodMs?: number };
    if (m.id !== _pfReqId) return;  // superseded
    _pfPending = false;
    const g = viewerGcode.value;
    if (!g) return;
    if (m.needPayload != null) {
      // The worker does not hold this program (recreated, or a transform
      // that raced a program change): re-send the streams and retry once.
      _pfLoadedFor = null;
      applyGcode(g);
      return;
    }
    if (m.error) {
      console.error("[partFrame] transform failed — programmed preview used:", m.error);
      _applyProgrammed(g);
      requestRender();
      return;
    }
    const out: ViewerGcode = {
      ...g,
      feedPos: m.feedPos, feed_lines: m.feedLines, feedLineIndex: m.feedLineIndex,
      rapidPos: m.rapidPos, rapidDist: m.rapidDist,
      feedBreaks: m.feedBreaks, rapidBreaks: m.rapidBreaks,
      // Source track index per baked vertex (subdivided samples share
      // their segment's): the finding's section addresses both streams.
      feedSrc: m.feedSrc, rapidSrc: m.rapidSrc,
      // Room split (2026-09-11): per drawn vertex, baked room-fixed or on
      // the part; absent when the transform had no boundary to apply.
      feedRoom: m.feedRoom, rapidRoom: m.rapidRoom,
      // The validator's outside-limits flag carried per baked sample (2026-09-12).
      feedOutside: m.feedOutside, rapidOutside: m.rapidOutside,
      // Display LOD levels cut over the BAKED vertices (the payload's own
      // levels address the programmed vertices, a different space).
      feedLod: m.feedLod, rapidLod: m.rapidLod, lodTols: m.lodTols, lodMs: m.lodMs,
    };
    if ((g.wcsEvents?.length ?? 0) > 1) {
      // Multi-epoch payload: the shipped bounds boxes mix frames. The
      // part-frame output is already in the live active frame (per-epoch
      // terms on the input side, single peel on the output) — recompute
      // the boxes from it so the overflow tint tests real geometry.
      const fb = m.feedPos ? boundsOf(m.feedPos) : null;
      const rb = m.rapidPos ? boundsOf(m.rapidPos) : null;
      out.motion_bounds = fb && rb
        ? { min: fb.min.map((v, i) => Math.min(v, rb.min[i]!)),
            max: fb.max.map((v, i) => Math.max(v, rb.max[i]!)) }
        : (fb ?? rb);
      out.bounds = fb
        ? (rb
          ? { min: [Math.min(fb.min[0]!, rb.min[0]!), Math.min(fb.min[1]!, rb.min[1]!), fb.min[2]!],
              max: [Math.max(fb.max[0]!, rb.max[0]!), Math.max(fb.max[1]!, rb.max[1]!), fb.max[2]!] }
          : fb)
        : null;
    }
    if (!_pfAnchorFor || _pfAnchorFor.id !== m.id) {
      // Cannot happen (the anchor is stored with the request id) — but a
      // baked path under the live origin is the exact bug this guards.
      console.error("[partFrame] reply without its anchor — programmed preview used");
      _applyProgrammed(g);
      requestRender();
      return;
    }
    if (toolpath.apply(toolpathCtx(), out, _pfAnchorFor.anchor) && _pfKeyFor?.id === m.id) {
      drawnKey.value = _pfKeyFor.key;   // what this request baked with — never the live values
    }
    requestRender();
  });
}

function _pfMachine(init: ViewerInit): PartFrameMachine {
  // JSON round-trip: viewerInit is a deep-reactive Vue ref, and structured
  // clone REFUSES Proxy objects (postMessage throws DataCloneError → no
  // toolpath at all). The ctx is tiny; a plain deep copy is the robust fix.
  return JSON.parse(JSON.stringify({
    groups: init.groups ?? [],
    kinematics: init.kinematics,
    workGroup: init.workGroup ?? "",
    toolGroup: init.toolGroup ?? "",
    unitScale: _unitScale,
    axes: init.axes ?? [],
    // World-kins declaration (phase 2): consumers apply it ONLY to
    // segments the track/stream mode flags mark as world.
    kins: specFromWire(init.kins),
  }));
}

/** The DISPLAYED tool dims — ONE formula for the marker and the collision
 *  body (they must agree: the body used to be shorter than the drawn tool).
 *  Design default: absent dims draw a generic 6×60 placeholder — a position
 *  cue, not a claim about the real tool. `||`, not `??`: a 0 length means
 *  "unknown", and a 0-length marker collapses to the 40 mm minimum — 15 mm
 *  short of the raised spindle nose, leaving the tool floating detached.
 *  Visual length = raw + the shank's sink into the holder, floored. */
function _toolVisual(diamRaw: number | null | undefined, lenRaw: number | null | undefined): { diam: number; len: number } {
  const diam = diamRaw || 6.0 * _unitScale;
  const rawLen = lenRaw || 60.0 * _unitScale;
  return { diam, len: Math.max(40 * _unitScale, rawLen + 20 * _unitScale) };
}

/** Per-program-tool dims for the sweep (schema 8): every tool a tlo_events
 *  row names that has a parse-time table row. Absent channel → undefined
 *  (the sweep keeps the loaded tool / stub body throughout, and the bar
 *  says so). */
function _programToolDims(): Record<number, { diam: number; len: number }> | undefined {
  const g = viewerGcode.value;
  if (!g?.tloEvents?.length || !g.parse_tlos?.length) return undefined;
  const out: Record<number, { diam: number; len: number }> = {};
  const unknown = _unknownProgramTools();
  for (const ev of g.tloEvents) {
    if (ev.tool == null || ev.tool <= 0 || out[ev.tool] || unknown.includes(ev.tool)) continue;
    const d = toolDimsFor(ev.tool, g.parse_tlos, _unitScale, { diam: null, len: null });
    if (d.known) out[ev.tool] = _toolVisual(d.diam, d.len);
  }
  return Object.keys(out).length ? out : undefined;
}
/** Program tools without a length in the table: their body is unknown, the
 *  sweep does not check their own pairs (M600 plan, row 3). */
function _unknownProgramTools(): number[] {
  const g = viewerGcode.value;
  return unknownProgramTools(g?.tloEvents, g?.parse_tlos);
}
const programTools = computed<Array<{ num: number; diam: number }> | null>(() => {
  const dims = _programToolDims();
  if (!dims) return null;
  return Object.entries(dims).map(([n, d]) => ({ num: Number(n), diam: d.diam }))
    .sort((a, b) => a.num - b.num);
});

/** The tool offset of the points before the program's first TLO row in
 *  every program transform (VP-I20): the payload's TOOL BASIS — previewWorker
 *  normalised those points to it (its own start, or the start the gateway
 *  verified since) — else, for a payload without a known start, the live
 *  applied offset as before. */
function _programTool(): number[] {
  return viewerGcode.value?.toolBasis ?? _pv.toolOffset ?? [];
}

function _pfWcs(): PartFrameWcs {
  // tool: the pre-first-row offset (_programTool) — makes the transform
  // joint-space-exact (G43). The part-frame tip peel and the collision
  // worker's tool-body shift both subtract it back, so the drawn curve is
  // unchanged; the posed BODIES (spindle housing at joint height) are what
  // it corrects.
  return {
    g5x: _pv.g5x ?? [], g92: _pv.g92 ?? [],
    rotationDeg: _pv.rotationXy ?? 0, tool: _programTool(),
  };
}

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
    const w = new Worker(new URL("./viewer/collisionWorker.ts", import.meta.url), { type: "module" });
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
      console.error("[collision] worker error:", ev.message);
      emitTelemetry("collision.sweep_failed", { msg: `worker error: ${ev.message}` });
      _colFail();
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
  _updateClashTint(_scrubLineNo, _scrubCum);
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
  return collisionModelKey(_pfMachine(init), parts, _unitScale);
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
      margin: COLLISION_MARGIN_MM * _unitScale,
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
// How often the re-bake and the re-check timers fired (__viewerDiag.getDebounceFired):
// a spec waits on the count, never on the timer's length — the rotary
// settle timer (a parked sweep's continue) too.
const _debounceFired = { bake: 0, check: 0, settle: 0 };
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

function _partFrameEligible(g: ViewerGcode): boolean {
  const init = viewerInit.value;
  if (!init) return false;
  // Pure decision in viewer/displayPipeline.ts (W2 P8.4 — headless
  // display-oracle tests assert it directly; this wrapper only feeds it
  // the live refs). "part" = non-identity switchkins segments exist (the
  // kins routing is what poses them — belt), or the abc pose channel
  // shipped and the machine has a rotary DOF to pose it through.
  return displayDecision(
    g, _pfMachine(init), init.kins,
    viewerDefaults.previewMode === "programmed" ? "programmed" : "part",
  ) === "part";
}

/** Programmed-path apply, epoch-aware (review P2): a multi-epoch payload's
 *  sections each carry their own frame, but the rendered polyline hangs
 *  under the single workOrigin group (the live ACTIVE fixture) — so vertices
 *  are re-based per epoch into the display frame first, and the bounds boxes
 *  (frame-mixed as shipped) are recomputed from the re-based vertices — this
 *  is also what retires the false "outside travel" tint on TWP programs.
 *  Single-epoch payloads take the zero-copy fast path inside
 *  rebasePositions. */
/** Leading track points that draw ROOM-FIXED (scrubTrack.roomEndOf): the
 *  inherited prefix over the WORK chain's rotary letters and `unknown`.
 *  0 without a boundary, a track, or a work-chain rotary. */
function _roomEnd(g: ViewerGcode): number {
  const m = _markerMachine;
  if (!m || !g.scrubTrack) return 0;
  return roomEndOf(g.scrubTrack, chainRotaryLetters(m).work);
}

/** Programmed-path room masks (2026-09-11): the drawn vertex order is the
 *  track's, so `src < roomEnd` and an identity-kins segment ⇒ room. In
 *  programmed mode a world-labelled segment only exists when the operator
 *  forced "Programmed XYZ" on a TCP program (already not path-on-part);
 *  it rides, as before. */
function _programmedRoomMask(src: Uint32Array | undefined, mode: Uint8Array | undefined, roomEnd: number): Uint8Array | undefined {
  if (roomEnd <= 0 || !src) return undefined;
  const spec = specFromWire(viewerInit.value?.kins);
  const out = new Uint8Array(src.length);
  for (let i = 0; i < src.length; i++) {
    out[i] = (src[i]! < roomEnd && !worldModeForSpec(mode?.[i], spec)) ? 1 : 0;
  }
  return out;
}

function _applyProgrammed(g: ViewerGcode) {
  timeSpan("path_programmed", () => _applyProgrammedNow(g));
}
function _applyProgrammedNow(g: ViewerGcode) {
  const roomEnd = _roomEnd(g);
  const feedRoom = _programmedRoomMask(g.feedSrc, g.feedMode, roomEnd);
  const rapidRoom = _programmedRoomMask(g.rapidSrc, g.rapidMode, roomEnd);
  let out: ViewerGcode = (feedRoom || rapidRoom) ? { ...g, feedRoom, rapidRoom } : g;
  let anchor: AnchorTerms | null = null;
  if (g.wcsEvents?.length && (g.feedWcs || g.rapidWcs) && (g.feedPos || g.rapidPos)) {
    const live = _pfWcs();
    const terms = epochTermsFor(g.wcsEvents, live, _pv.wcsTable ?? undefined);
    const active = wcsTerms(tipWcs(live));   // tip-space like the epoch terms (schema 8)
    const fp = g.feedPos ? rebasePositions(g.feedPos, g.feedWcs, terms, active) : g.feedPos;
    const rp = g.rapidPos ? rebasePositions(g.rapidPos, g.rapidWcs, terms, active) : g.rapidPos;
    if (fp !== g.feedPos || rp !== g.rapidPos) {
      const fb = fp ? boundsOf(fp) : null;
      const rb = rp ? boundsOf(rp) : null;
      // Same shapes the worker ships: bounds = cut envelope (X/Y over
      // feed+rapid, Z over feed only), motion_bounds = full envelope.
      const motion = fb && rb
        ? { min: fb.min.map((v, i) => Math.min(v, rb.min[i]!)),
            max: fb.max.map((v, i) => Math.max(v, rb.max[i]!)) }
        : (fb ?? rb);
      const bounds = fb
        ? (rb
          ? { min: [Math.min(fb.min[0]!, rb.min[0]!), Math.min(fb.min[1]!, rb.min[1]!), fb.min[2]!],
              max: [Math.max(fb.max[0]!, rb.max[0]!), Math.max(fb.max[1]!, rb.max[1]!), fb.max[2]!] }
          : fb)
        : null;
      out = { ...g, feedPos: fp, rapidPos: rp,
              rapidDist: rp ? lineDistances(rp) : g.rapidDist,
              bounds, motion_bounds: motion, feedRoom, rapidRoom };
      // Rebased against `live` — anchor the lines to those terms, not to
      // the live origin (same invariant as the part-frame reply).
      anchor = anchorTerms(live);
    }
  }
  // drawn: the programmed path at the values it was rebased with (a fallback
  // from a failed part-frame transform names THIS display, not the part's)
  if (toolpath.apply(toolpathCtx(), out, anchor)) drawnKey.value = _bakeKeyOf(g, "programmed", _pfWcs());
}

function applyGcode(g: ViewerGcode) {
  // Any bake uses the live values now: a debounced re-bake still pending
  // would only repeat it (VP188-02 E2 3a — the adoption and a catch-up
  // consume it).
  clearTimeout(_pfWcsTimer);
  _applyGcodeNow(g);
  _refreshWantKey();
}
function _applyGcodeNow(g: ViewerGcode) {
  _wantMode = _partFrameEligible(g) ? "part" : "programmed";
  if (_wantMode === "part") {
    _pfAppliedMode = "part";
    const id = ++_pfReqId;
    _pfPending = true;
    // The terms the worker peels against — the reply hangs under THIS
    // anchor, not under whatever the live origin is by then. Request, anchor
    // and key from ONE snapshot (Codex R194).
    const wcs = _pfWcs();
    _pfAnchorFor = { id, anchor: anchorTerms(wcs) };
    _pfKeyFor = { id, key: _bakeKeyOf(g, "part", wcs) };
    try {
      const w = _pfGetWorker();
      _pfEnsureLoaded(w, g);
      w.postMessage({
        op: "transform", id, payloadId: _pfPayloadId,
        machine: _pfMachine(viewerInit.value!), wcs,
        // Epochs (review P2): events + the live table let the worker build
        // per-epoch re-add terms next to the per-vertex `wcs` indices.
        wcsEvents: g.wcsEvents,
        wcsTable: _pv.wcsTable ?? undefined,
        // Per-segment TLO/tool events (schema 8) for the `tlo` indices.
        tloEvents: g.tloEvents,
        // Room split (2026-09-11): how many leading track points inherit
        // every work-chain rotary — those identity vertices bake room-fixed.
        roomEnd: _roomEnd(g),
      });
    } catch (err) {
      // A failed post must NEVER leave the viewer with no toolpath — fall
      // back to the programmed preview and say so.
      console.error("[partFrame] postMessage failed — programmed preview used:", err);
      _pfAppliedMode = "programmed";
      _applyProgrammed(g);
    }
    return;
  }
  _pfAppliedMode = "programmed";
  ++_pfReqId;  // invalidate any in-flight part-frame reply
  _pfPending = false;
  // Owned by toolpathController; pass a fresh ctx with the reassigned
  // scene-graph pointers + per-program units.
  _applyProgrammed(g);
}

/** Ship the streams to the worker ONCE per program (or per recreated
 *  worker). Copies: the transfer must not detach viewerGcode's raw buffers —
 *  they are still read by the programmed-mode path and the sweep. */
function _pfEnsureLoaded(w: Worker, g: ViewerGcode) {
  timeSpan("pf_load", () => _pfEnsureLoadedNow(w, g));
}
function _pfEnsureLoadedNow(w: Worker, g: ViewerGcode) {
  if (_pfLoadedFor === g) return;
  const fp = g.feedPos ?? new Float32Array(0);
  const fa = g.feedAbc && g.feedAbc.length === fp.length ? g.feedAbc : new Float32Array(fp.length);
  const fl = g.feed_lines instanceof Uint32Array ? g.feed_lines : undefined;
  const rp = g.rapidPos ?? new Float32Array(0);
  const ra = g.rapidAbc && g.rapidAbc.length === rp.length ? g.rapidAbc : new Float32Array(rp.length);
  const feed = { pos: fp.slice(), abc: fa.slice(), lines: fl?.slice(), breaks: g.feedBreaks?.slice(),
                 mode: g.feedMode?.slice(), frame: g.feedFrame?.slice(), frames: g.kinsFrames,
                 wcs: g.feedWcs?.slice(), src: g.feedSrc?.slice(), tlo: g.feedTlo?.slice(),
                 outside: g.feedOutside?.slice() };
  const rapid = { pos: rp.slice(), abc: ra.slice(), breaks: g.rapidBreaks?.slice(),
                  mode: g.rapidMode?.slice(), frame: g.rapidFrame?.slice(), frames: g.kinsFrames,
                  wcs: g.rapidWcs?.slice(), src: g.rapidSrc?.slice(), tlo: g.rapidTlo?.slice(),
                  outside: g.rapidOutside?.slice() };
  const transfer: ArrayBuffer[] = [
    feed.pos.buffer as ArrayBuffer, feed.abc.buffer as ArrayBuffer,
    rapid.pos.buffer as ArrayBuffer, rapid.abc.buffer as ArrayBuffer,
  ];
  for (const a of [feed.lines, feed.breaks, rapid.breaks, feed.mode, rapid.mode, feed.frame, rapid.frame,
                   feed.wcs, rapid.wcs, feed.src, rapid.src, feed.tlo, rapid.tlo, feed.outside, rapid.outside]) {
    if (a) transfer.push(a.buffer as ArrayBuffer);
  }
  _pfPayloadId++;
  w.postMessage({ op: "load", payloadId: _pfPayloadId, streams: { feed, rapid } }, transfer);
  _pfLoadedFor = g;
}

/** The live per-joint limits as plain arrays (structured clone refuses Vue
 *  proxies); null when the status carries none — the worker then emits no
 *  verdict and the overlay stays empty (unchecked ≠ clean). */
function _jointLimitsPlain(): (number[] | null)[] | null {
  const jl = vst.value?.joint_limits as unknown;
  if (!Array.isArray(jl)) return null;
  return jl.map(p => (Array.isArray(p) && p.length === 2 && typeof p[0] === "number" && typeof p[1] === "number")
    ? [p[0], p[1]] : null);
}


// Part-frame vertices depend on the pivot position relative to the live work
// origin, so a WCS change (touch-off, G10, G92, rotation) re-transforms —
// debounced, these change rarely and never mid-cut at speed.
function _pfScheduleWcsRefresh() {
  _wantDirty = true;   // a bake input changed: wantKey after this frame's fields
  _reachSchedule();   // the envelope follows the tool length (and the limits, below)
  // Epoch-aware programmed payloads (review P2) also re-apply on WCS/table
  // changes — but ONLY when the display rebase can differ from identity:
  // more than one epoch, a program-rewritten epoch 0, or an epoch-0
  // fixture other than the ACTIVE one (workOrigin carries the active
  // fixture live, so an identity rebase needs no geometry rebuild). W2 P5
  // gate fix: wcs_frames ships ≥1 row on every modern payload, so the old
  // bare length check re-ran a full rebuild of a 99k-point program on
  // every G43 the toolchange sub issued.
  if (_pfAppliedMode !== "part" && !_bakeFollowsOffsetsNow(viewerGcode.value)) return;
  clearTimeout(_pfWcsTimer);
  _pfWcsTimer = setTimeout(() => {
    _debounceFired.bake++;
    // VP188-02 E2 (plan basiswechsel-last 3a): while the gateway re-parses
    // the program, the bake is held — its publication replaces the path
    // anyway; the drawn path stays muted meanwhile (pathBehind)
    const g = viewerGcode.value;
    if (g && _holdApply({ kind: "bake" }).bake) applyGcode(g);
  }, _pfWcsDebounceMs);
}

// ---- VP188-02 E2: the bake hold and the drawn path's key (plan
// basiswechsel-last 3a/3b, Codex R193/R194) ----
/** The key of a bake: what it bakes with, as a VALUE (pathBasis.ts). */
function _bakeKeyOf(g: ViewerGcode, mode: BakeMode, wcs: PartFrameWcs): string {
  return bakeKey({ file: g.file ?? null, version: g.publishedVersion ?? null, mode,
                   g5x: wcs.g5x, g92: wcs.g92, rotationDeg: wcs.rotationDeg, tool: wcs.tool,
                   table: g.wcsEvents?.length ? _pv.wcsTableKey : null });
}
/** _pfScheduleWcsRefresh's own criterion: the drawn path is baked from the
 *  offsets (the part frame; a programmed rebase that can differ). */
function _bakeFollowsOffsetsNow(g: ViewerGcode | null | undefined): boolean {
  return !!g && bakeFollowsOffsets(_pfAppliedMode, g.wcsEvents, vst.value?.g5x_index ?? 0);
}
/** What should be drawn: the adopted preview at the live values, in the
 *  display decided for it — null where the path follows the live origin. */
function _refreshWantKey() {
  const g = viewerGcode.value;
  wantKey.value = g && _wantMode && bakeFollowsOffsets(_wantMode, g.wcsEvents, vst.value?.g5x_index ?? 0)
    ? _bakeKeyOf(g, _wantMode, _pfWcs()) : null;
}
/** One step of the hold; a new window arms its timer (named by its number —
 *  an old timer does nothing). A check already running is never paused by
 *  it (operator 2026-11-26, plan checks v2 §1): the hold only defers a NEW
 *  check's start (`checkHeld`) and the path's re-bake. */
function _holdApply(e: HoldEvent): HoldStep {
  const before = _hold.n;
  const r = holdStep(_hold, e);
  _hold = r.hold;
  if (_hold.n !== before) {
    clearTimeout(_holdTimer);
    if (_hold.deadline != null) {
      const n = _hold.n;
      _holdTimer = setTimeout(() => _holdEvent({ kind: "deadline", n }),
                              Math.max(0, _hold.deadline - performance.now()));
    }
  }
  return r;
}
/** An event from outside the bake timer: a catch-up bake runs at once; a
 *  catch-up check goes through the auto check (its own conditions decide). */
function _holdEvent(e: HoldEvent) {
  const g = viewerGcode.value;
  const r = _holdApply(e);
  if (r.bake && g) applyGcode(g);
  if (r.check) _colScheduleAuto();
}
/** A parse of the program in the status — admitted at EVERY refresh, never
 *  only at an edge: connected, the interpreter KNOWN idle, no simulation, the
 *  displayed program. No path scope (E1): the check follows the offsets for
 *  every program, and a path outside the scope never asks to bake. */
function _holdRefresh() {
  const pr = previewRefresh.value;
  if (!pr) return;
  const g = viewerGcode.value;
  _holdEvent({ kind: "refresh", admitted: _holdAdmission() === null, file: g?.file ?? "",
               version: g?.publishedVersion ?? -1, epoch: _connEpoch });
}
/** Why a parse in the status holds nothing now — null: admitted. */
function _holdAdmission(): string | null {
  const pr = previewRefresh.value;
  const g = viewerGcode.value;
  const file = g?.file ?? null;
  if (!pr) return "no parse";
  if (!g || file == null) return "no program";
  if (!connected.value) return "not connected";
  if (_runInProgress(status.value?.data)) return "a run";
  // idle from the controller itself, whatever run basis there is: an AUTO run
  // without one, an MDI executing, an unknown state hold nothing (Codex R195
  // VP-I132 — the run-basis helper answers another question)
  const interp = status.value?.data?.interp_state;
  if (interp == null) return "interpreter state unknown";
  if (interp !== INTERP_IDLE) return "the interpreter is busy";
  if (simMode.value) return "the simulation";
  if (file.slice(file.lastIndexOf("/") + 1) !== pr.file) return "another program's parse";
  return null;
}
watch(previewRefresh, (pr, old) => {
  if (pr) _holdRefresh();
  else if (old) _holdEvent({ kind: "refreshGone", now: performance.now() });
});
// ...and whenever the admission itself changes under a parse already in the
// status (a run that ended a frame after the parse signal was taken, the
// program displayed): the status and the parse signal need not land together
watch(_holdAdmission, () => _holdRefresh());
// the publication's ARRIVAL (viewer_gcode_ready), before fetch and decode
watch(gcodeRevision, (rev) => {
  const i = rev.lastIndexOf("#");
  if (i > 0) _holdEvent({ kind: "arrival", file: rev.slice(0, i), version: Number(rev.slice(i + 1)), now: performance.now() });
});
// THIS decode's failure only (never previewLoadError — Codex R191 rest B)
watch(previewDecodeFailure, (f) => {
  if (f) _holdEvent({ kind: "decodeFailure", file: f.file, version: f.version });
});
// the connection, the interpreter leaving idle (a run, an MDI — with a run
// basis or none, VP-I132), the simulation end a hold with its catch-up — in
// the gap and the loading too, where no parse in the status asks again
watch(connected, (on) => {
  if (on) return;
  _connEpoch++;
  _holdEvent({ kind: "end", catchUp: true });
});
watch(() => status.value?.data?.interp_state === INTERP_IDLE, (idle) => { if (!idle) _holdEvent({ kind: "end", catchUp: true }); });
watch(simMode, (on) => { if (on) _holdEvent({ kind: "end", catchUp: true }); });
// Joint limits arriving or changing (rare: connect, a runtime window change)
// resize the reach envelope; the outside-limits flags follow through the
// gateway's own limits drift edge (a reparse), never a client re-derivation.
watch(() => JSON.stringify(_jointLimitsPlain()), (cur, prev) => {
  if (prev === undefined || cur === prev) return;
  _reachSchedule();
});

// ---- Reach envelope (2026-09-12) ----
// Two OUTLINES from the live joint limits, the machine.json chain and the
// live tool length (viewer/reachEnvelope.ts, computed in reachWorker.ts):
// where the tool tip can be in the machine frame (layer "reachRoom", under
// machineFrameGrp like the bounds box) and where it can be relative to
// the part — the room solid swept through every work-chain rotary (layer
// "reachPart", rides _workGrp). Lines only (operator, 2026-09-12: no fills);
// never a certificate; both off by default; computed once for both and
// recomputed only when the inputs change while either is on.
let _reachWorker: Worker | null = null;
let _reachReqId = 0;
let _reachInjected = false;               // __viewerDiag.setReachSoup took over (tests only)
let _reachRoomOn = false;
let _reachPartOn = false;
let _reachKey = "";                       // inputs the cached data was computed from
let _reachPendingKey = "";
let _reachData: { roomLines: Float32Array; partLines: Float32Array | null; info: ReachInfo } | null = null;
let reachRoomMesh: GeoTwoTone | null = null;
let reachPartMesh: GeoTwoTone | null = null;
let _reachTimer: ReturnType<typeof setTimeout> | undefined;

function _reachInputsKey(): string | null {
  const init = viewerInit.value;
  const lim = _jointLimitsPlain();
  if (!init || !lim) return null;
  return JSON.stringify({ l: lim, t: _pv.toolOffset ?? [], m: _pfMachine(init) });
}

function _reachGetWorker(): Worker {
  if (!_reachWorker) {
    _reachWorker = new Worker(new URL("./viewer/reachWorker.ts", import.meta.url), { type: "module" });
    _reachWorker.onmessage = (ev: MessageEvent) => {
      const m = ev.data as { id: number; error?: string; roomLines?: Float32Array; partLines?: Float32Array | null; info?: ReachInfo };
      if (m.id !== _reachReqId || _reachInjected) return;   // superseded
      if (m.error || !m.roomLines || !m.info) {
        console.error("[reach] envelope not computed:", m.error ?? "empty reply");
        _reachData = null; _reachKey = "";
        _reachBuildMeshes();
        return;
      }
      _reachData = { roomLines: m.roomLines, partLines: m.partLines ?? null, info: m.info };
      _reachKey = _reachPendingKey;
      console.info(`[reach] envelope: ${m.info.samples} tilt samples × ${m.info.corners} corners, ${m.info.hullFaces} hull faces, part sweep ${m.partLines ? "yes" : "no"}, ${m.info.ms} ms`
        + (m.info.notes.length ? ` — notes: ${m.info.notes.join("; ")}` : ""));
      _reachBuildMeshes();
      requestRender();
    };
    _reachWorker.onerror = (ev) => { console.error("[reach] worker error:", ev.message); };
  }
  return _reachWorker;
}

function _reachSchedule() {
  if (!_reachRoomOn && !_reachPartOn) return;
  clearTimeout(_reachTimer);
  _reachTimer = setTimeout(_reachRequest, 500);
}

/** Compute (or re-hang the cached) envelope for the current inputs. */
function _reachRequest() {
  if (!_reachRoomOn && !_reachPartOn) return;
  if (_reachInjected) { _reachBuildMeshes(); return; }
  const key = _reachInputsKey();
  if (!key) {
    // No limits yet (or no model): nothing honest to draw. Says so once per
    // distinct situation through the empty scene, not a stale shape.
    if (_reachData) { _reachData = null; _reachKey = ""; _reachBuildMeshes(); }
    return;
  }
  if (key === _reachKey && _reachData) { _reachBuildMeshes(); return; }
  if (key === _reachPendingKey && _reachReqId > 0 && !_reachData) return;   // already in flight
  const init = viewerInit.value!;
  const id = ++_reachReqId;
  _reachPendingKey = key;
  try {
    _reachGetWorker().postMessage({ id, machine: _pfMachine(init), jointLimits: _jointLimitsPlain(), tlo: [...(_pv.toolOffset ?? [])] });
  } catch (err) {
    console.error("[reach] request failed:", err);
  }
}

function _reachDispose(g: THREE.Group | null) {
  if (!g) return;
  g.parent?.remove(g);
  g.traverse(o => {
    const mesh = o as THREE.Mesh;
    mesh.geometry?.dispose?.();
    (mesh.material as THREE.Material | undefined)?.dispose?.();
  });
}

/** One outline as a line-segment soup the worker built (hull creases or
 *  the swept solid's cage): TWO-TONE like the boxes (operator 2026-09-29 —
 *  a mid grey vanished on the grey-ladder model), 1 px, in the one
 *  geometry-anchored pattern of every bound (package 4) — its units are the
 *  soup's CHAINS with a stable identity (viewer/geoDash.ts buildChains:
 *  storage order and stored direction change nothing); opaque like every
 *  role line. */
function _reachSolidGroup(lines: Float32Array): GeoTwoTone {
  const ch = buildChains(lines);
  const state = new GeoDashState(lines, Uint32Array.from(ch.chainOf), ch.t, Uint32Array.from(ch.starts), Uint32Array.from(ch.order));
  return makeGeoTwoTone(state, { color: palette.reach, alt: palette.boundsAlt,
    width: REACH_PX, role: "reach", renderOrder: 3 });
}

/** (Re)build the scene objects from the cached solids under the current
 *  frame groups; clears them when there is nothing to show. */
function _reachBuildMeshes() {
  _reachDispose(reachRoomMesh); _reachDispose(reachPartMesh);
  reachRoomMesh = reachPartMesh = null;
  const d = _reachData;
  const roomParent = machineFrameGrp ?? _workGrp;
  if (!d || !roomParent) { requestRender(); return; }
  reachRoomMesh = _reachSolidGroup(d.roomLines);
  reachRoomMesh.visible = _reachRoomOn;
  roomParent.add(reachRoomMesh);
  if (d.partLines && _workGrp && _workGrp !== roomParent) {
    reachPartMesh = _reachSolidGroup(d.partLines);
    reachPartMesh.visible = _reachPartOn;
    _workGrp.add(reachPartMesh);
  }
  setLayerOnTop("reachRoom", _onTop.reachRoom);
  setLayerOnTop("reachPart", _onTop.reachPart);
  requestRender();
}

// ---------- lifecycle ----------
let resizeObs: ResizeObserver | null = null;

// Pause RAF while the document is hidden; resume on focus. Independent of
// props.active (Vue tab). Cancel inside the handler so we don't leak frames
// while the OS deprioritizes the tab.
function _onVisibilityChange() {
  if (document.hidden) {
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
  } else if (props.active !== false && raf === 0) {
    requestRender();
    animate();
  }
}

function resize() {
  if (!renderer || !camera || !host.value) return;
  const w = host.value.clientWidth;
  const h = host.value.clientHeight;
  if (w === 0 || h === 0) return; // hidden (v-show)
  if (camera instanceof THREE.PerspectiveCamera) {
    camera.aspect = w / h;
  } else if (camera instanceof THREE.OrthographicCamera) {
    const aspect = w / h;
    const halfH = camera.top; // frustum half-height stays fixed
    camera.left = -halfH * aspect;
    camera.right = halfH * aspect;
  }
  camera.updateProjectionMatrix();
  renderer.setSize(w, h);
  requestRender();
}

let pendingState: any = null;

// ---- Program scrub (offline dry run, stage 2) ----
// ScrubBar (hosted in this component's overlay) emits per-JOINT machine
// values; applyState substitutes them for live joint_pos so the pose runs
// through the exact same compose path as live motion — no second kinematics
// implementation. null entries (UVW/unknown letters) keep the live joint.
let _scrubJoints: (number | null)[] | null = null;
// The scrub sample's tool offset + tool number (schema 8): applyState phase
// 3 subtracts THIS offset while a scrub pose is shown (the sample's joints
// were lifted with it), and the marker wears the sample's tool. null = live.
let _scrubTlo: number[] | null = null;
let _scrubTool: number | null = null;
let _scrubLineNo: number | null = null;
// Last full status applied — requeued when the scrub pose changes so the
// model re-poses immediately instead of waiting for the next status tick.
let _lastState: ViewerState | null = null;

function onScrubPose(joints: (number | null)[] | null, line: number | null, cum: number | null, trk: ScrubTrack | null, displayLine: number | null = null, plane: number[] | null = null, tlo: number[] | null = null, tool: number | null = null, start: number | null = null, back: number | null = null) {
  _scrubJoints = joints;
  _scrubTlo = joints ? tlo : null;
  _scrubTool = joints ? tool : null;
  _scrubPlane = plane;
  _twpRefresh();
  // RAW sample line: keys the clash tint and the 3D path highlight, whose
  // data (collision hits, drawn feed_lines) carries the same sub-relative
  // numbering — self-consistent. The TEXT panel gets only the per-point-
  // trust-GATED displayLine (W3 P4): raw numbers lit blank main-file
  // lines and scrolled to remap linenos past the end of the file.
  _scrubLineNo = joints ? line : null;
  _scrubTrackRef = joints ? trk : null;
  emit("scrub-line", joints ? displayLine : null);
  emit("scrub-start", joints ? start : null);
  emit("scrub-back", joints ? back : null);
  _scrubCum = joints ? cum : null;
  _updateClashTint(_scrubLineNo, _scrubCum);
  if (_lastState && !pendingState) pendingState = _lastState;
  requestRender();
}
let _scrubTrackRef: ScrubTrack | null = null;
let _scrubCum: number | null = null;

// ---- Clash-pair tint: while the scrub sits on a line with a reported
// collision, the involved bodies glow in the collision role (emissive add —
// works on any base/vertex color). Shared materials (MAT.*, auto part
// materials) are clone-swapped per mesh and restored on clear, so nothing
// leaks into other parts and user color overrides stay untouched. The tint
// is the palette's, re-read on a theme switch (it used to be cached once:
// the first theme's --danger for the rest of the session). ----
const _clashOnIds = new Set<string>();

function _clashMeshes(id: string): THREE.Mesh[] {
  if (id === "tool") {
    return [toolCutterMesh, toolBodyMesh].filter((m): m is THREE.Mesh => !!m);
  }
  return machineMeshes.filter(m => m.userData.partId === id);
}

function _tintMesh(mesh: THREE.Mesh, on: boolean) {
  let mat = mesh.material as THREE.MeshStandardMaterial;
  if (on) {
    if (mesh.userData._clashOn) return;
    if (mat.userData._shared) {
      const clone = mat.clone();
      clone.userData._shared = false;
      clone.userData._clashClone = true;
      mesh.userData._preClashMat = mat;
      mesh.material = mat = clone;
    } else {
      mesh.userData._preClashEmissive = mat.emissive.getHex();
    }
    mat.emissive.set(palette.collision);
    mesh.userData._clashOn = true;
  } else {
    if (!mesh.userData._clashOn) return;
    if (mesh.userData._preClashMat) {
      const clone = mesh.material as THREE.MeshStandardMaterial;
      mesh.material = mesh.userData._preClashMat;
      if (clone.userData._clashClone) clone.dispose();
      delete mesh.userData._preClashMat;
    } else {
      (mesh.material as THREE.MeshStandardMaterial).emissive.setHex(mesh.userData._preClashEmissive ?? 0);
      delete mesh.userData._preClashEmissive;
    }
    mesh.userData._clashOn = false;
  }
}

// Contact-gated: the pair glows only from FIRST TOUCH (the refined contact
// cum) onward on the flagged line, and only for genuinely penetrating hits
// (dist ≈ 0 — near-misses never touch, so they never glow). The glow is the
// visual proof the detection fired where the metal meets. Hit cums are only
// meaningful on the track they were swept on — stale results never tint.
function _updateClashTint(line: number | null, cum: number | null) {
  const sv = line != null && cum != null ? contactViewFor(_scrubTrackRef) : null;
  const want = sv && cum != null ? tintAt(sv.view, cum) : new Set<string>();
  let changed = false;
  for (const id of _clashOnIds) {
    if (!want.has(id)) {
      for (const m of _clashMeshes(id)) _tintMesh(m, false);
      _clashOnIds.delete(id);
      changed = true;
    }
  }
  for (const id of want) {
    if (!_clashOnIds.has(id)) {
      for (const m of _clashMeshes(id)) _tintMesh(m, true);
      _clashOnIds.add(id);
      changed = true;
    }
  }
  if (changed) requestRender();
}
let _needsReframe = false;
let _iniBox: THREE.Box3 | null = null;
/** The machine-bounds box in WORLD space: `_iniBox` is machine coordinates,
 *  which live in machineFrameGrp's frame (the table's travel node with the
 *  work-chain rotaries zeroed) — the node the box mesh and the clip planes
 *  hang under. `_workGrp.position` was that group's LOCAL offset: 1700 mm
 *  off in +X on the TWP machine and turning with A (2026-09-12). */
function _boundsWorldBox(): THREE.Box3 | null {
  const g = machineFrameGrp ?? _workGrp;
  if (!_iniBox || !g) return null;
  g.updateWorldMatrix(true, false);
  return _iniBox.clone().applyMatrix4(g.matrixWorld);
}

/** Each visible segment of a palette role, projected to the page (CSS px):
 *  centre, unit direction, length. The diagnostics' scene reader. */
function _projectRoleSegments(role: string, each: (s: { x: number; y: number; dx: number; dy: number; length: number }) => void) {
  if (!camera || !renderer) return;
  const rect = renderer.domElement.getBoundingClientRect();
  const a = new THREE.Vector3(), b = new THREE.Vector3();
  const consider = (o: THREE.Object3D) => {
    a.applyMatrix4(o.matrixWorld).project(camera!);
    b.applyMatrix4(o.matrixWorld).project(camera!);
    const ax = rect.left + (a.x + 1) / 2 * rect.width, ay = rect.top + (1 - a.y) / 2 * rect.height;
    const bx = rect.left + (b.x + 1) / 2 * rect.width, by = rect.top + (1 - b.y) / 2 * rect.height;
    const length = Math.hypot(bx - ax, by - ay);
    if (length > 0) each({ x: (ax + bx) / 2, y: (ay + by) / 2, dx: (bx - ax) / length, dy: (by - ay) / length, length });
  };
  scene?.traverse(o => {
    const m = (o as THREE.Mesh).material as THREE.Material | undefined;
    if (!m || Array.isArray(m) || m.userData?.role !== role) return;
    for (let p: THREE.Object3D | null = o; p; p = p.parent) if (!p.visible) return;
    const g = (o as THREE.Mesh).geometry as THREE.BufferGeometry;
    if ((o as any).isLineSegments2) {
      const d = (g.getAttribute("instanceStart") as THREE.InterleavedBufferAttribute).data;
      const arr = d.array as Float32Array, n = Math.min((g as THREE.InstancedBufferGeometry).instanceCount, 20000);
      for (let i = 0; i < n; i++) { a.fromArray(arr, i * 6); b.fromArray(arr, i * 6 + 3); consider(o); }
      return;
    }
    if (!(o as any).isLineSegments) return;
    const pos = g.getAttribute("position");
    const idx = g.index, start = g.drawRange.start;
    const end = Math.min(idx ? idx.count : pos.count, start + g.drawRange.count, start + 40000);
    for (let i = start; i + 1 < end; i += 2) {
      const i0 = idx ? idx.getX(i) : i, i1 = idx ? idx.getX(i + 1) : i + 1;
      a.fromBufferAttribute(pos, i0); b.fromBufferAttribute(pos, i1); consider(o);
    }
  });
}

function animate() {
  if (props.active === false) return; // paused — don't schedule next frame
  raf = requestAnimationFrame(animate);
  recordRafTick();   // render-loop cadence + GPU fence poll (viewerPerf)
  noteCameraFrame(); // a camera change of this frame, once (guidedMarks)

  // Apply pending state before render (natural frame dropping —
  // if multiple status updates arrive between frames, only the latest is used).
  // applyState diffs key fields and sets _needsRender only when the visible
  // state changes — so a steady 30 Hz status flood with no joint motion does
  // not force a render.
  if (pendingState && viewerInit.value) {
    const _tApply = performance.now();
    applyState(viewerInit.value, pendingState as ViewerState);
    recordApply(performance.now() - _tApply);
    pendingState = null;

    // Re-frame after first status update so camera accounts for actual axis positions
    if (_needsReframe && _iniBox) {
      _needsReframe = false;
      const box = _boundsWorldBox();
      if (box) frameToBounds(box);
    }
  }

  // Camera tracking — move both target and camera to maintain viewing angle.
  // Only flags a render if the tracked point actually moved this tick;
  // otherwise tracking-mode would force every frame even at machine idle.
  if (trackingMode !== "none" && controls && camera) {
    // getWorldPosition overwrites _trackTarget each frame; .sub() then turns it
    // into the delta in place — safe because we re-fetch before every use.
    // Reset first so a non-matching mode falls back to origin (as the old
    // fresh-Vector3 did) rather than reusing last frame's stale delta.
    _trackTarget.set(0, 0, 0);
    if (trackingMode === "tool" && toolMarker) {
      toolMarker.getWorldPosition(_trackTarget);
    } else if (trackingMode === "wcs" && (workAxesGroup ?? workOrigin)) {
      (workAxesGroup ?? workOrigin)!.getWorldPosition(_trackTarget);
    }
    const delta = _trackTarget.sub(controls.target);
    if (delta.lengthSq() > 1e-12) {
      controls.target.add(delta);
      camera.position.add(delta);
      _needsRender = true;
    }
  }

  // Render-on-demand gate. Skip the prep-and-render block unless something
  // explicitly requested a render (state diff, controls 'change', layer
  // toggle, tracking delta, …) or a tween is in flight.
  if (!_needsRender && !_tweenRaf) {
    // A change of the POSE alone (F16): prepare the frame as a draw would —
    // so the matrices compared are the ones it would draw (billboards, pins,
    // type labels, LOD / overlay gates, clip planes) — then draw only when
    // the visible set, the camera or the clip chain changed, or something
    // moved half a drawing-buffer pixel or more since the last DRAW.
    if (!_poseDirty) return;
    _poseDirty = false;
    // without the camera's upkeep (controls.update, the parallel eye): both
    // ran only for a draw before, and each nudges the camera by a rounding
    // error — a camera change the decision would have to draw every time
    const t0 = performance.now();
    const patternChanged = _prepareFrame(false);
    let reason: PoseDrawReason | "request" | "pattern";
    if (_needsRender) reason = "request";            // the preparation asked (a label synced, the controls moved)
    else if (patternChanged) reason = "pattern";     // a box's dash cells were re-chosen
    else if (!scene || !camera || !renderer) reason = "no-reference";
    else {
      scene.updateMatrixWorld();
      const t1 = performance.now();
      reason = _drawn.decide(scene, camera, renderer.domElement.width, renderer.domElement.height, _clipChainNow).reason;
      const boundMs = performance.now() - t1;
      _drawStats.boundMsSum += boundMs;
      if (boundMs > _drawStats.boundMsMax) _drawStats.boundMsMax = boundMs;
    }
    const decideMs = performance.now() - t0;
    recordPoseDecision(reason, decideMs);
    _drawStats.decideN++;
    _drawStats.decideMsSum += decideMs;
    if (decideMs > _drawStats.decideMsMax) _drawStats.decideMsMax = decideMs;
    // not drawn: what was prepared stands on screen within half a drawing-
    // buffer px (the decision) — the labels' read says so, never "drawn"
    // (LP-C05, Codex R658 LP-I08: 0.3 px off the drawn frame)
    if (reason === "none") { _drawStats.poseSkip++; _skippedPrepSerial = _prepSerial; return; }
    _drawStats.poseDraw[reason] = (_drawStats.poseDraw[reason] ?? 0) + 1;
    _prepareFrame(true);
    _drawFrame();
    return;
  }
  _prepareFrame(true);
  _drawFrame();
}

/** The F16 oracle, independent of the bound AND of the decision's reference
 *  (renderBound.ts): its own snapshot, taken in _drawFrame only while a test
 *  watches (`watchPoseLag`) — the largest screen distance (drawing-buffer px)
 *  of any real VERTEX between the matrix it was last DRAWN with and its
 *  matrix now, for vertices on screen in either pose, up to 4000 per object. */
let _lagProbe: Map<number, { o: THREE.Object3D; m: Float64Array }> | null = null;
function _poseLagPx(): number | null {
  if (!scene || !camera || !renderer || !_lagProbe) return null;
  scene.updateMatrixWorld();
  camera.updateMatrixWorld();
  const W = renderer.domElement.width, H = renderer.domElement.height;
  const m1 = new THREE.Matrix4(), a = new THREE.Vector3(), b = new THREE.Vector3();
  const onScreen = (v: THREE.Vector3) => Math.abs(v.x) <= 1 && Math.abs(v.y) <= 1 && Math.abs(v.z) <= 1;
  let worst = 0;
  for (const { o, m } of _lagProbe.values()) {
    m1.fromArray(m as unknown as number[]);
    if (m1.equals(o.matrixWorld)) continue;
    const g = (o as THREE.Mesh).geometry as THREE.BufferGeometry | undefined;
    const attrs = ["position", "instanceStart", "instanceEnd"].map(n => g?.getAttribute(n)).filter(x => !!x) as THREE.BufferAttribute[];
    for (const at of attrs) {
      const n = Math.min(at.count, 4000), step = Math.max(1, Math.floor(at.count / n));
      for (let i = 0; i < at.count; i += step) {
        a.fromBufferAttribute(at, i).applyMatrix4(m1).project(camera!);
        b.fromBufferAttribute(at, i).applyMatrix4(o.matrixWorld).project(camera!);
        if (!onScreen(a) && !onScreen(b)) continue;
        worst = Math.max(worst, Math.hypot((b.x - a.x) * W / 2, (b.y - a.y) * H / 2));
      }
    }
  }
  return worst;
}

/** Everything a draw needs before renderer.render — the camera's matrices of
 *  THIS frame and what is posed, sized or gated from them. True when a box's
 *  dash pattern changed (a change no matrix shows). `cameraUpkeep` false (the
 *  pose decision): the controls' update and the parallel eye are left to the
 *  draw — they move nothing without input but a rounding error. */
function _prepareFrame(cameraUpkeep: boolean): boolean {
  _prepSerial++;
  let patternChanged = false;
  // Update overflow clipping planes to track the MACHINE frame's world
  // transform (table travel, never table rotation — see machineFrameGrp).
  // Only runs when we're actually rendering — C4 lazy clip planes.
  if (_localBoundsPlanes.length > 0 && _localBoundsPlanes.length === boundsClipPlanes.length && machineFrameGrp) {
    machineFrameGrp.updateWorldMatrix(true, false);  // ancestors too — the table's travel this frame
    for (let i = 0; i < _localBoundsPlanes.length; i++) {
      boundsClipPlanes[i]!.copy(_localBoundsPlanes[i]!);
      boundsClipPlanes[i]!.applyMatrix4(machineFrameGrp.matrixWorld);
      insideBoundsClipPlanes[i]!.copy(boundsClipPlanes[i]!).negate();
    }
  }

  // Billboard text labels — face camera each frame
  // Labels may be children of rotated groups (e.g. workOrigin with WCS rotation),
  // so we compensate by applying the inverse parent world quaternion first.
  if (camera) {
    for (const lbl of _billboardLabels) {
      if (lbl.parent) {
        lbl.parent.getWorldQuaternion(_bbQ);
        _bbQ.invert().multiply(camera.quaternion);
        lbl.quaternion.copy(_bbQ);
      } else {
        lbl.quaternion.copy(camera.quaternion);
      }
    }
  }

  // Skip controls.update() while the view tween is in flight: it calls
  // spherical.makeSafe() which clamps the polar angle, freezing the vertical
  // component of the rotation before the azimuth finishes — visible at top/
  // bottom transitions. The tween writes camera.position/quaternion directly
  // each frame; controls.update() runs once at tween completion to re-sync.
  if (cameraUpkeep) {
    if (!_tweenRaf) controls?.update();
    _orthoEyeOutsideScene();
  }
  // The camera's matrices for THIS frame, before anything is sized or culled
  // from them: the tween writes position / quaternion and skips
  // controls.update(), so only the render renewed them — after the end
  // marks, pins and labels had been scaled from the last frame's view (Codex
  // R67: 8.5–11.7 px for 10 while a view preset animated).
  camera?.updateMatrixWorld();
  // the point markers: the same size on screen at every zoom, their labels up on screen
  if (camera && renderer) {
    // every label in draw rank (viewer/onTop.ts LABEL_RANK): a label that
    // would cover an earlier one's plate goes a row up (labelRows, with
    // hysteresis); the pins sized to the screen with them
    _placeLabels(renderer.domElement, true);
    patternChanged = _updateBoundsPattern();
  }
  // Per-chunk overlay gate + frustum count (viewer/lineChunks.ts): decides
  // which outside-bounds overlays are drawn this frame at the current pose.
  if (camera) toolpath.updateCulling(toolpathCtx(), camera, renderer?.domElement.height ?? 1000);
  return patternChanged;
}

function _onViewerContextLost() { _drawn.invalidate(); }
function _onViewerContextRestored() { _drawn.invalidate(); requestRender(); }

/** The draw itself, and what it showed for the next pose decision. */
function _drawFrame() {
  // a label shown in this draw is its CURRENT text on its plate (Codex R657
  // LP-I01 — troika draws its old glyphs until the new layout lands; R658
  // LP-I07 — a text whose late layout returned without its plate)
  for (const t of _billboardLabels) {
    let shown = true;
    for (let p: THREE.Object3D | null = t; p && shown; p = p.parent) shown = p.visible;
    if (shown && labelKindOf(t) && (!labelCurrent(t) || (String(t.text ?? "") !== "" && !labelPlateOf(t)?.visible)))
      _drawStats.staleLabels++;
  }
  const _tRender = performance.now();
  renderer?.render(scene!, camera!);
  if (_frameProbe && camera && renderer) _frameProbe.push(_probeFrame());
  recordRender(performance.now() - _tRender);
  // Draw-call counts of the MAIN pass (info auto-resets per render(), so a
  // later pass would zero them) — read here for the perf probe.
  _glCalls = renderer?.info.render.calls ?? 0;
  _glLines = renderer?.info.render.lines ?? 0;

  _needsRender = false;
  _poseDirty = false;
  _drawStats.draws++;
  // a lost context drew nothing (three's render returns at once): the
  // prepared pose is not on screen (Codex R660 LP-I11)
  const drew = !!renderer && !renderer.getContext().isContextLost();
  if (drew) _drawnPrepSerial = _prepSerial;
  if (_lagProbe && scene) {
    const probe = _lagProbe;
    probe.clear();
    scene.traverseVisible(o => { if (isDrawable(o)) probe.set(o.id, { o, m: Float64Array.from(o.matrixWorld.elements) }); });
  }
  // a lost context drew nothing: no frame to compare the next pose against
  if (scene && camera && renderer && drew) {
    _drawn.record(scene, camera, renderer.domElement.width, renderer.domElement.height, _clipChainNow);
  }
}

function sceneForegroundFromTheme(): THREE.Color {
  return new THREE.Color(getComputedStyle(document.documentElement).getPropertyValue("--fg").trim());
}

function updateSceneTheme() {
  const background = sceneBgFromTheme();
  const foreground = sceneForegroundFromTheme();
  if (scene) scene.background = background;
  if (groundGrid) updateGroundGridColors(groundGrid, background, foreground);
  for (const edge of _machineEdgeLines) (edge.material as THREE.LineBasicMaterial).color.copy(foreground);
  refreshPalette();                         // Automatic follows the theme; the finding roles always
  toolpath.setStale(pathStaleNow.value);   // the muted mix follows the background
  requestRender();
}

watch(themeMode, updateSceneTheme, { flush: "post" });

onMounted(() => {
  themeMedia = window.matchMedia("(prefers-color-scheme: dark)");
  themeMedia.addEventListener("change", updateSceneTheme);
  scene = new THREE.Scene();
  scene.background = sceneBgFromTheme();

  perspCam = new THREE.PerspectiveCamera(45, 1, 1, 20000);
  perspCam.up.set(0, 0, 1); // Z-up
  perspCam.position.set(1200, -1200, 800);

  // Ortho camera — frustum will be computed on first switch
  orthoCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 20000);
  orthoCam.up.set(0, 0, 1);
  orthoCam.position.copy(perspCam.position);

  camera = perspCam;

  renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.domElement.dataset.viewerCanvas = "";   // the scene's own canvas (tests tell it from the cube's)
  // A lost context draws nothing (three's render returns early) and a
  // restored one draws nothing by itself: the pose decision must never
  // compare against a frame that is not on screen, and the restored canvas
  // needs its picture even at rest (F16 — before, a jittering status drew
  // anyway; Fable B1).
  renderer.domElement.addEventListener("webglcontextlost", _onViewerContextLost);
  renderer.domElement.addEventListener("webglcontextrestored", _onViewerContextRestored);
  renderer.setPixelRatio(window.devicePixelRatio);
  renderer.localClippingEnabled = true;
  setViewerPerfGl(renderer.getContext());   // GPU completion fences (WebGL2 only)

  // Leak probe (A2): live renderer resource counts for e2e/viewer.spec.ts.
  // Read straight off renderer.info so it reflects actual GPU-tracked
  // geometries/textures/programs at the moment of the call.
  window.__viewerLeakProbe = () => {
    if (!renderer) return null;
    return {
      geometries: renderer.info.memory.geometries,
      textures: renderer.info.memory.textures,
      programs: renderer.info.programs?.length ?? 0,
    };
  };

  if (host.value) {
    host.value.appendChild(renderer.domElement);
  }

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = false;
  controls.target.set(0, 0, 0);

  controls.rotateSpeed = 0.6;
  controls.zoomSpeed = 1.2;
  controls.panSpeed = 0.8;

  controls.enablePan = true;
  controls.screenSpacePanning = true;

  // Render-on-demand: any user-initiated camera move flags a render.
  controls.addEventListener("change", requestRender);
  // The page's camera marks (plan guided v3 §2): real changes inside held
  // gestures — passive, the same with and without a check.
  _detachCameraMarks = attachCameraMarks(controls);
  noteEnvironment(renderer.getContext());   // the measured browser, once per viewer
  // (A running collision check does NOT pause while the camera moves — it
  // used to, for the GPU side of a busy browser, 2026-09-10; the operator
  // decided on 2026-11-26 that the check runs through. README: no check on
  // a weak machine PC.)

  // Pause RAF when the document is hidden (browser tab switch / system sleep).
  // Independent of props.active, which gates Vue tab visibility within the SPA.
  document.addEventListener("visibilitychange", _onVisibilityChange);

  resizeObs = new ResizeObserver(() => resize());
  resizeObs.observe(host.value!);
  // The DRO card fits the pane (fitHud): the pane, the bottom column and
  // the card itself (its content changes) — a fit that changes nothing
  // settles, so the card's own resize cannot loop.
  _hudFitObs = new ResizeObserver(() => fitHud());
  for (const el of [wrapEl.value, bottomEl.value, hudEl.value]) if (el) _hudFitObs.observe(el);



  resize();
  animate();

  // viewerInit / viewerGcode may already be set before this component mounted
  // (e.g. dynamically-added panels after WebSocket connected).
  // The immediate watcher fires during setup (before scene exists) and bails,
  // so we must call buildFromInit here now that scene is ready.
  if (viewerInit.value) buildFromInit(viewerInit.value);
  if (viewerGcode.value) applyGcode(viewerGcode.value);

  // Apply saved defaults (self-contained — no external wiring needed)
  applyViewerDefaults();
});

// Idempotent re-apply of viewer defaults — called on mount and from the
// settingsVersion watcher when server settings arrive or another tab edits them.
function applyViewerDefaults() {
  // Machine edges FIRST: setMachineEdges (not a bare flag write — that never
  // built/hid the actual edge lines on a settings echo), and before the layer
  // loop because setLayerVisible('machine') reads the machineEdges flag.
  setMachineEdges(viewerDefaults.machineEdges);
  // Layer visibility, tracking, on top per layer
  for (const layer of ALL_LAYERS) setLayerVisible(layer, viewerDefaults.layers[layer]);
  setTrackingMode(viewerDefaults.trackingMode);
  Object.assign(_onTop, viewerDefaults.onTop);
  applyAllOnTop();

  // Projection: sync to the persisted value on EVERY apply (mount, settings
  // change, reset) — absolute set, not a blind toggle. Manual changes are
  // already persisted (SettingsPanel.onProjectionChange saves), so this can't
  // fight the user: when they match it's a no-op; on a reset it restores the
  // default. (Previously initialMount-gated, so a reset-to-parallel never took
  // until a browser reload.)
  const wantOrtho = viewerDefaults.projection === "parallel";
  if (isOrtho.value !== wantOrtho) switchProjection();

  // The palette (mode, custom colours) — onto the live lines and the shared
  // MAT instances (they used to apply only at line-creation time, so a
  // colour change needed a program reload).
  refreshPalette();

  // Per-part color overrides — re-apply via setMachinePartColor, which clones
  // on write (a direct mat.color.set here tinted the shared MAT.axis*/frame
  // instances session-permanently — no restore path exists for those). Passing
  // null reverts parts whose override was cleared in another tab. Meshes built
  // later read viewerDefaults directly during buildFromInit (clone-safe there).
  const _seenParts = new Set<string>();
  for (const mesh of machineMeshes) {
    const partId = mesh.userData.partId as string | undefined;
    if (!partId || _seenParts.has(partId)) continue;
    _seenParts.add(partId);
    setMachinePartColor(partId, viewerDefaults.machineColors[partId] ?? null);
  }
}

onUnmounted(() => {
  _unmounted = true;
  // the bake hold ends with the viewer, without its catch-up: its window's
  // timer and a reply still held would rebuild for a gone scene (VP-I133)
  clearTimeout(_holdTimer);
  _hold = freeHold(_hold.n + 1);
  _pfHeldReplies.length = 0;
  if (_g30Timer) clearTimeout(_g30Timer);
  _g30Timer = null;
  _g30Gen++;
  themeMedia?.removeEventListener("change", updateSceneTheme);
  document.removeEventListener("visibilitychange", _onVisibilityChange);
  renderer?.domElement.removeEventListener("webglcontextlost", _onViewerContextLost);
  renderer?.domElement.removeEventListener("webglcontextrestored", _onViewerContextRestored);
  setViewerPerfContext(null);
  setWitnessTickSink(null);
  setViewerPerfGl(null);
  clearTimeout(_pfWcsTimer);
  clearTimeout(_colAutoTimer);
  _colAutoPending = false;
  clearTimeout(_colDriftTimer);
  clearTimeout(_colSettleTimer);
  clearTimeout(_colFullTimer);
  clearTimeout(_contactsTimer);
  clearTimeout(_reachTimer);
  _pfWorker?.terminate();
  _pfWorker = null;
  _reachWorker?.terminate();
  _reachWorker = null;
  _pfLoadedFor = null;
  _colWorker?.terminate();
  _colWorker = null;
  _colProgressEnd();
  resizeObs?.disconnect();
  resizeObs = null;
  _hudFitObs?.disconnect();
  _hudFitObs = null;
  cancelAnimationFrame(raf);
  if (_tweenRaf) cancelAnimationFrame(_tweenRaf);
  _tweenRaf = 0;

  _detachCameraMarks?.();
  _detachCameraMarks = null;
  controls?.dispose();

  window.__viewerLeakProbe = undefined;
  if (renderer) {
    renderer.dispose();
    if (renderer.domElement.parentElement) {
      renderer.domElement.parentElement.removeChild(renderer.domElement);
    }
  }
  // Dispose troika text labels
  for (const lbl of _billboardLabels) disposeSceneLabel(lbl);
  _billboardLabels.length = 0;


  if (scene) clearScene();

  renderer = null;
  scene = null;
  camera = null;
  controls = null;
});

// ---------- reactive wiring ----------

// Rebuild when init arrives — dedup by content to prevent unnecessary scene rebuilds
let _lastInitJson = "";
watch(
  () => viewerInit.value,
  (init) => {
    if (!init) return;
    const json = JSON.stringify({ ...init, lcnc_run: null });   // another run, the same machine
    if (json === _lastInitJson) return;
    _lastInitJson = json;
    buildFromInit(init);
  },
  { immediate: true }
);

// Re-apply viewer defaults when server settings arrive or another client changes them.
// Refresh the reactive state in place (Object.assign triggers template updates),
// then push colors/opacities/layers into live scene objects.
watch(settingsVersion, () => {
  Object.assign(viewerDefaults, loadViewerDefaults());
  applyViewerDefaults();
  // Preview-mode change (this tab's Settings or another client's) rebuilds
  // the toolpath in the newly selected frame.
  const g = viewerGcode.value;
  if (g && _pfAppliedMode) {
    const desired = _partFrameEligible(g) ? "part" : "programmed";
    if (desired !== _pfAppliedMode) applyGcode(g);
  }
});

// Pause/resume RAF loop when active prop changes
// flush: 'post' ensures DOM (v-show) has updated before we resize
watch(() => props.active, (now) => {
  if (now !== false && renderer) {
    requestRender(); // force one render on resume
    resize();
    animate();
  } else {
    cancelAnimationFrame(raf);
  }
}, { flush: 'post' });

// Buffer latest status for rAF consumption (frame dropping)
// Always buffer even when hidden so state is ready when viewer becomes active.
// tool_meta lives at the envelope top level (sibling of data) — fold it into
// pendingState so applyState's `st.tool_meta` read just works. Also cache it
// in the shared map; gateway sends it only once per tool change, so we must
// grab it here before pendingState gets overwritten.
watch(
  () => status.value,
  (msg) => {
    if (!msg?.data) return;
    const tm: ToolMeta | null = msg.tool_meta ?? null;
    pendingState = tm ? { ...msg.data, tool_meta: tm } : msg.data;
    notePendingReceipt(statusReceiptOf(msg));   // its frames' socket receipt waits for the apply
    if (tm && msg.data.tool_number != null) {
      setToolMeta(msg.data.tool_number, tm);
    }
    _twpRefresh();
  },
);

// The unload's own empty payload (the gateway's `viewer_gcode` without a
// file): what the viewer draws while no preview of the ACTIVE program is
// shown — a new object each time, as each unload frame is.
const noPreview = (): ViewerGcode => ({ file: null, feed: [], feed_lines: [], rapid: [] });
/** No preview of the ACTIVE program is shown — the identity gate hands null:
 *  another program is active, or none is proven (P2b-F1). The old preview's
 *  drawn products leave the scene exactly as at an unload (the pre-update
 *  check 2026-11-24: case (c) kept drawing A2's path through C's run while
 *  every word said "Preview after the run"): the path, its box and its limit
 *  overlay go through the unload's empty payload — the controller keeps
 *  THAT, never the old one, for a rebuild (a line-mode or LOD change) —, a
 *  part-frame reply or a bake still out draws nothing, no key vouches for a
 *  drawn path, and the frame is drawn again (the viewer renders on demand —
 *  the controller's apply asks for it).
 *  The collision result goes with the viewerGcode watcher below; the run's
 *  line with its track (runDisplay); the program's own publication draws
 *  again. */
function _clearShownPreview() {
  clearTimeout(_pfWcsTimer);
  _applyGcodeNow(noPreview());
  drawnKey.value = null;
  _refreshWantKey();
}

// Apply gcode preview when it arrives
watch(
  () => viewerGcode.value,
  (g) => {
    // the adoption ends a hold for this program's newer version (its own
    // bake follows); another program ends it without a catch-up
    _holdEvent({ kind: "adopted", file: g?.file ?? null, version: g?.publishedVersion ?? null });
    if (g) applyGcode(g);
    else _clearShownPreview();
    _holdRefresh();   // a parse already running for it begins a hold now
  },
);


// Format coordinate for HUD display
// formatCoord → fmtCoord imported from format.ts

const hudAxes = computed(() => props.axes ?? [...DEFAULT_AXES]);
// One grid row per axis in machine order — primary/abc/uvw grouping is not
// needed in the tabular HUD, entries already carry letter + status index.
const { entries: hudEntries } = useAxes(hudAxes);
const hudCfg = computed(() => viewerDefaults.hud);

// ─── HUD fits its pane (design wave D9) ─────────────────────────
// The DRO card never leaves the viewer pane and never covers the ViewCube
// column: in a short or narrow pane (150 % portrait, 1024 × 768) it steps
// its scale DOWN from the operator's setting (the ceiling, never raised),
// then drops the Machine column (the operator's own toggle, applied
// automatically) — measured, never clipped (the pane used to clip the
// card and a warning vanished) and never transform-scaled. The findings
// (mode chip, warnings, a failed model part) live in their own card at the
// bottom edge, whose height the DRO card leaves free. A narrow pane
// (< NARROW_VIEWER_PX) draws the ViewCube and its quick grid smaller.
// If the smallest form still does not fit, that is a named limit (a
// 9-axis DRO in a 150 % landscape pane), not a clip.
// The operator's scales, and below them `xs` and `xxs` — the fit's own last
// resort (never offered in Settings): the smallest forms that still show
// every axis value (6 axes at 150 % portrait with a program's timeline and a
// sweep verdict wrapping the scrub bar's second row, UI-DI12). xxs draws the
// values at 12 CSS px (the UI's base size; 18 device px at 150 %).
const HUD_SCALES = ["xxs", "xs", "sm", "md", "lg", "xl"] as const;
const NARROW_VIEWER_PX = 440;
// fold: the DRO card's fold steps (HUD_FOLD, fitDro) — 0 none (the tool
// details open), then the details, the Machine column, F / S, the tool line,
// the column head, the corner's T; the lines are operator toggles already
// (Settings › HUD), applied by the fit.
// notesCompact: the last step — the findings card folds to ONE summary line
// with an explicit "show" toggle (review round 6, UI-DI12: with the scrub
// bar up, the fully folded DRO card and the findings still overlapped).
// `detailsRoom`: the tool details would open at the closed card's pick (its
// scale, nothing else folded, the findings unfolded) — else the chevron is
// dimmed and says why; a tap never opens and closes them in one frame
// (Fable R729 F3).
const hudFit = reactive({ scale: viewerDefaults.hud.scale as (typeof HUD_SCALES)[number], fold: 0, notesCompact: false, narrow: false, overflow: false, detailsRoom: true });
/** The operator opened the folded findings (a deliberate tap: the card may
 *  then cover the DRO until it is folded again). */
const notesOpen = ref(false);
/** The coordinate basis's line (F-G5X step 1): ONLY a real finding, loud —
 *  none while a program or MDI runs (coordBasisView.droLine). */
const coordLine = computed(() => droLine(coordBasis.value, (vst.value?.interp_state ?? INTERP_IDLE) !== INTERP_IDLE));
/** The spindle tool's own length not in effect (plan speeds S3: the Tool
 *  block's warn row moved here; words by state, viewer/toolOffsetState.ts).
 *  Independent of the control-point pin (live view + visible tool layer). */
const toolWarn = computed(() => vst.value ? toolOffsetWarning(vst.value) : null);
/** The tool line's details (plan speeds S3): folded by default, per page —
 *  not a setting. The fit collapses them first when the card does not fit. */
const toolDetailsOpen = ref(false);
const HUD_DETAILS_NO_ROOM = "No room for the details — enlarge the viewer";
/** The details' row, read failure and re-read — here, in the always-mounted
 *  card, so a tool change re-reads while the details are folded. */
const hudTool = useHudTool(() => vst.value?.tool_number ?? 0);
const hudToolOffset = computed(() => vst.value ? toolOffsetState(vst.value) : ({ kind: "unknown" } as const));
/** The warning lines the findings card holds (the mode chip aside). */
const hudWarnCount = computed(() => [coordLine.value, toolWarn.value, vst.value?.eoffset_enabled, vst.value?.rotation_xy, foreignWcs.value.length,
  rewrittenWcs.value.length, kinsEndWarn.value, previewSchemaStale.value, previewRefresh.value,
  showWcsStaleLine.value, !previewRefresh.value && previewTloStale.value,
  previewTableStale.value, toolpathOverflow.value, previewWaitView.value.hud,
  failedParts.value.length].filter(Boolean).length);
/** The folded card's one line: the mode and how many warnings wait behind it. */
/** The mode line: the chip, the fixture, the plane's word — each said once.
 *  A wrong-fixture chip names its fixture already ("TWP · G54"), and the
 *  plane's word names a moved datum the chip also carries (viewer contrast
 *  plan, V4: the word follows the drawn plane). */
function hudModeLine(withPlane: boolean): string {
  const m = hudMode.value;
  if (!m) return "";
  const word = withPlane ? hudPlaneWord.value : null;
  const segs = m.text.split(" · ").filter(s => !(word?.includes("datum moved") && s === "datum moved"));
  const fx = props.g5xLabel || NO_VALUE;
  if (!segs.includes(fx)) segs.push(fx);
  if (word) segs.push(word);
  return segs.join(" · ");
}
const hudNotesSummary = computed(() => [hudModeLine(false),
  hudWarnCount.value ? `${hudWarnCount.value} warning${hudWarnCount.value === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · "));
/** Anything for the findings card: the mode chip or a warning line — read
 *  from the ONE list of warning lines (hudWarnCount). A second list of its
 *  own left the mid-run tool-table line out: on a machine with no mode chip
 *  the card never rendered and the muted path went unexplained (Codex R42). */
const hasHudNotes = computed(() => !!hudMode.value || hudWarnCount.value > 0);
const wrapEl = ref<HTMLDivElement | null>(null);
const hudEl = ref<HTMLDivElement | null>(null);
const viewCubeRef = ref<InstanceType<typeof ViewCube> | null>(null);
const bottomEl = ref<HTMLDivElement | null>(null);
const simBannerEl = ref<HTMLDivElement | null>(null);
let _hudFitObs: ResizeObserver | null = null;

function fitHud() {
  const wrap = wrapEl.value;
  if (!wrap) return;
  const W = wrap.clientWidth, H = wrap.clientHeight;
  if (!W || !H) return;
  // The SHARED viewer geometry — the narrow flag (the banner's short form,
  // the smaller cube) and the bottom column's cap below — holds whether or
  // not the DRO card shows (Settings → Layers → HUD off left both stale
  // after a resize, review round 9, UI-DI16); only the DRO's size pick
  // needs the card.
  const narrow = W < NARROW_VIEWER_PX;
  wrap.classList.toggle("narrowViewer", narrow);
  const cs = getComputedStyle(wrap);
  const gap = parseFloat(cs.getPropertyValue("--gap-section")) || 12;
  // Between the DRO card and the bottom column two cards meet: the tight
  // gap, not the viewer's own margin.
  const between = parseFloat(cs.getPropertyValue("--gap-tight")) || 4;
  const notes = wrap.querySelector<HTMLElement>(".hudNotes");
  const card = hudEl.value;
  if (card && card.offsetParent !== null) fitDro(wrap, card, notes, W, H, gap, between, narrow);
  else {
    // No DRO to make room for: the findings card (then only a failed model
    // part) never folds.
    Object.assign(hudFit, { notesCompact: false, narrow, overflow: false });
    notesOpen.value = false;
  }
  // An opened detail view grows the bottom column upward over the DRO — by
  // the operator's choice — but never over the simulation banner nor out of
  // the viewer: the column is capped there and its detail bodies scroll
  // under their pinned heads (the toggles are the way back; round 8,
  // UI-DI16/17).
  const bannerNow = simBannerEl.value?.offsetHeight ?? 0;
  wrap.style.setProperty("--viewer-bottom-max", `${Math.max(0, H - 2 * gap - (bannerNow ? bannerNow + between : 0))}px`);
  // A body the cap cuts scrolls — by touch too, so it takes the pointer.
  const body = notes?.querySelector<HTMLElement>(".hudNotesBody");
  body?.classList.toggle("scrolls", body.scrollHeight > body.clientHeight + 1);
}
/** The DRO card's fold steps, in order (fitDro). */
const HUD_FOLD = { details: 1, mach: 2, fs: 3, tool: 4, head: 5, corner: 6 } as const;
/** The DRO card's size pick (fitHud with the card shown). */
function fitDro(wrap: HTMLElement, card: HTMLElement, notes: HTMLElement | null, W: number, H: number,
                gap: number, between: number, narrow: boolean) {
  const cube = parseFloat(getComputedStyle(wrap).getPropertyValue("--viewcube-size")) || 140;
  const availW = W - 3 * gap - cube;
  const top = HUD_SCALES.indexOf(hudCfg.value.scale);
  // Order: the DRO steps down and folds its extras first; the findings fold
  // to one line only when even the smallest DRO does not fit beside them.
  // Folds (HUD_FOLD): 1 the opened tool details, 2 the Machine column, 3 F / S,
  // 4 the tool line — LAST of the lines since the Tool block left the strip
  // (plan speeds S3: it is the one place the loaded tool shows; folded, its
  // "T8" stands in the head's corner) —, 5 the column head ("Work · G54" —
  // the folded findings line names the fixture too; the T stays), 6 the
  // corner's T itself: the last resort, so the smallest card is the one it
  // was before S3 (a six-axis portrait at 150 % overflowed by the T's row).
  // The opened details never shrink the DRO (Fable R728 Q-F728-1, the
  // operator's "the HUD grows to show them", 2026-12-19): the closed card is
  // picked first; the details stay open only when the card fits with them AT
  // THAT PICK — its scale, nothing else folded, the findings unfolded.
  const tries: { scale: (typeof HUD_SCALES)[number]; fold: number; notesCompact: boolean }[] = [];
  for (const notesCompact of notes ? [false, true] : [false]) {
    for (let fold = HUD_FOLD.details; fold <= (notesCompact ? HUD_FOLD.corner : HUD_FOLD.tool); fold++) {
      for (let i = top; i >= 2; i--) tries.push({ scale: HUD_SCALES[i]!, fold, notesCompact });
    }
  }
  tries.push({ scale: "xs", fold: HUD_FOLD.corner, notesCompact: !!notes }, { scale: "xxs", fold: HUD_FOLD.corner, notesCompact: !!notes });
  // Measure each candidate WHOLE on the live cards — the DRO card and the
  // findings card at the candidate's scale and folds, the bottom column's
  // real height with the scrub bar — classes set directly, one synchronous
  // layout each, then restored. The pick depends only on the pane and the
  // content, never on the state the cards are in now: measuring the bottom
  // at the CURRENT scale let the next pick change it and the fit swung
  // between two sizes forever (review round 6, UI-DI13). An OPENED warnings
  // card is measured folded: the operator asked for it over the DRO, and the
  // DRO keeps its form (opening it used to shrink the DRO a step for an
  // overlap it could not avoid).
  const wasCard = card.className, wasNotes = notes?.className ?? "";
  // The bottom column's cap (below) off while measuring: the candidates see
  // its natural folded height.
  wrap.style.removeProperty("--viewer-bottom-max");
  let pick = tries[tries.length - 1]!, fits = false;
  const fitsAs = (t: (typeof tries)[number]) => {
    for (const sc of HUD_SCALES) {
      card.classList.toggle(`hudScale-${sc}`, sc === t.scale);
      notes?.classList.toggle(`hudScale-${sc}`, sc === t.scale);
    }
    card.classList.toggle("hudFoldDetails", t.fold >= HUD_FOLD.details);
    card.classList.toggle("hudFoldMach", t.fold >= HUD_FOLD.mach);
    card.classList.toggle("hudFoldFS", t.fold >= HUD_FOLD.fs);
    card.classList.toggle("hudFoldTool", t.fold >= HUD_FOLD.tool);
    card.classList.toggle("hudFoldHead", t.fold >= HUD_FOLD.head);
    card.classList.toggle("hudFoldCorner", t.fold >= HUD_FOLD.corner);
    notes?.classList.toggle("needsCompact", t.notesCompact);
    notes?.classList.remove("notesOpen");
    const bottom = bottomEl.value?.offsetHeight ?? 0;
    const banner = simBannerEl.value?.offsetHeight ?? 0;
    const availH = H - 2 * gap - (bottom ? bottom + between : 0) - (banner ? banner + between : 0);
    return card.offsetHeight <= availH && card.offsetWidth <= availW;
  };
  for (const t of tries) {
    if (fitsAs(t)) { pick = t; fits = true; break; }
  }
  // Room for the details is measured whether they are open or not: a closed
  // chevron with no room is dimmed with its reason.
  let detailsRoom = false;
  if (fits && pick.fold === HUD_FOLD.details && !pick.notesCompact) {
    const open = { ...pick, fold: 0 };
    detailsRoom = fitsAs(open);
    if (detailsRoom && toolDetailsOpen.value) pick = open;
  }
  card.className = wasCard;
  if (notes) notes.className = wasNotes;
  Object.assign(hudFit, { scale: pick.scale, fold: pick.fold, notesCompact: pick.notesCompact, narrow, overflow: !fits, detailsRoom });
  if (!pick.notesCompact) notesOpen.value = false;
  // Opened details that do not fit collapse — the chevron says so (it reads
  // "Show tool details" again); the card's shrink re-fits.
  if (pick.fold >= HUD_FOLD.details && toolDetailsOpen.value) toolDetailsOpen.value = false;
}
// The sim banner mounts with the sim mode: observe it while it exists (its
// height is part of the fit, UI-DI16).
watch(simBannerEl, (el, old) => {
  if (old) _hudFitObs?.unobserve(old);
  if (el) _hudFitObs?.observe(el);
  nextTick(fitHud);
});
// The operator's scale / machine column are the ceiling: a change there
// re-fits (the card's own size has not moved yet, so no observer fires).
watch(() => [hudCfg.value.scale, hudCfg.value.showMachine, toolDetailsOpen.value], () => nextTick(fitHud));
// What the tool details would show (Codex R729 MT-I188): folded, a new row,
// read failure or offset word changes no size an observer sees, and the
// chevron's room was measured for the old content. A change of the SHOWN
// values re-measures after the DOM update — a string key, so a status frame
// that changes none of them fits nothing.
const hudDetailsKey = computed(() => {
  const r = hudTool.row.value;
  return [vst.value?.tool_number ?? 0, r?.P ?? "", r?.type ?? "", r?.description ?? "",
    hudTool.tableError.value ?? "", toolOffsetWord(hudToolOffset.value) ?? ""].join("\u0001");
});
watch(hudDetailsKey, () => nextTick(fitHud));

// Feed/spindle grid-row values (current_vel is units/s → units/min)
const hudFeed = computed(() =>
  vst.value?.current_vel != null ? (vst.value.current_vel * 60).toFixed(1) : NO_VALUE,
);
const hudLoad = computed(() =>
  vst.value?.spindle_load != null ? fmtPct(vst.value.spindle_load / 100) : "",
);

const spindleLoadZone = computed(() => {
  const v = vst.value?.spindle_load;
  if (v == null) return "";
  if (v <= 100) return "zone-ok";
  if (v <= 200) return "zone-warn";
  return "zone-danger";
});
const spindleLoadFillPct = computed(() => {
  const v = vst.value?.spindle_load;
  if (v == null) return 0;
  return Math.max(0, Math.min(100, (v / 300) * 100));
});

// ─── Surface map layer ──────────────────────────────────────────

watch(() => props.surfacePoints, (pts) => {
  surface.build(viewerCtx(), pts ?? [], props.compGrid);
});

watch(() => surfaceMap.value !== null, (machine) => {
  surface.place(machine, _liveAnchor.oz);
  if (props.surfacePoints?.length) surface.build(viewerCtx(), props.surfacePoints, props.compGrid);
});
watch(() => props.compGrid, () => {
  if (props.surfacePoints?.length) surface.build(viewerCtx(), props.surfacePoints, props.compGrid);
});

/** Live-update a machine part's color without rebuilding the scene.
 *  Pass `null` as color to revert to the built-in default. */
function setMachinePartColor(partId: string, color: string | null) {
  const grp = _partGroupMap[partId];
  const dir = grp ? _groupDirMap[grp] : null;
  const defaultHex = defaultPartHex(dir);
  // machine.json default color (if any) beats the direction-derived fallback
  const partColor = viewerInit.value?.parts?.find((p) => p.id === partId)?.color;

  for (const mesh of machineMeshes) {
    if (mesh.userData.partId !== partId) continue;
    const mat = (mesh.material as THREE.MeshStandardMaterial);
    if (color) {
      if (!mat.userData._clonedFor || mat.userData._clonedFor !== partId) {
        const cloned = mat.clone();
        // Private clone — clear the _shared inherited from MAT.* via clone()
        // so teardown frees it (H4); tag it so a repeat colour reuses it.
        cloned.userData._shared = false;
        cloned.userData._clonedFor = partId;
        // Free the material we're replacing IF it was private (a prior
        // settings/colour clone). The base shared MAT.* (groupMat/MAT.frame) is
        // still used by other meshes — never dispose it (H4 leak: the replaced
        // private clone was orphaned and never freed).
        const prev = mesh.material as THREE.Material;
        mesh.material = cloned;
        cloned.color.set(color);
        if (prev !== cloned && prev.userData._shared !== true) prev.dispose();
      } else {
        mat.color.set(color);
      }
    } else if (mat.userData._clonedFor) {
      if (partColor) mat.color.setRGB(partColor[0], partColor[1], partColor[2], THREE.SRGBColorSpace);
      else mat.color.setHex(defaultHex);
    }
  }
  // Render-on-demand: an idle machine produces no status-diff renders, so the
  // color change must request its own frame or it stays invisible until the
  // camera moves.
  requestRender();
}

/** Build edge lines off-thread via Web Worker to avoid blocking the UI. */
let _edgeBuildToken = 0;
let _edgesBuilt = false;
let _edgeWorker: Worker | null = null;

function getEdgeWorker(): Worker {
  if (!_edgeWorker) {
    _edgeWorker = new Worker(new URL("./edgeWorker.ts", import.meta.url), { type: "module" });
  }
  return _edgeWorker;
}

function computeEdgesOffThread(geom: THREE.BufferGeometry, partId: string): Promise<Float32Array> {
  return new Promise((resolve, reject) => {
    const worker = getEdgeWorker();
    const handler = (e: MessageEvent) => {
      if (e.data.id === partId) {
        worker.removeEventListener("message", handler);
        if (e.data.error) reject(new Error(e.data.error));
        else resolve(new Float32Array(e.data.positions));
      }
    };
    worker.addEventListener("message", handler);

    const srcPos = geom.attributes.position!.array as Float32Array;
    const srcIdx = geom.index?.array as Uint32Array | undefined;
    const posCopy = new Float32Array(srcPos);
    const idxCopy = srcIdx ? new Uint32Array(srcIdx) : null;
    const transfer: ArrayBuffer[] = [posCopy.buffer];
    if (idxCopy) transfer.push(idxCopy.buffer);

    worker.postMessage({ id: partId, positions: posCopy, index: idxCopy, threshold: 30 }, transfer);
  });
}

async function buildEdgesLazy() {
  if (_edgesBuilt) return;
  // No meshes yet → nothing to build, and CRITICALLY do not mark _edgesBuilt:
  // applyViewerDefaults calls setMachineEdges during buildFromInit's STL-await
  // window (onMounted + settings echoes), when machineMeshes is still empty.
  // An empty run completing synchronously here poisoned the flag, so the real
  // build at the end of buildFromInit early-returned — no outlines until the
  // next scene rebuild, and toggle/reset couldn't recover (empty line array).
  if (machineMeshes.length === 0) return;
  const token = ++_edgeBuildToken;

  // Sweep partial output of an aborted prior run (the token bump above kills
  // it; its post-await token check means it adds nothing after this point).
  // Without this, a second call mid-build duplicated already-built edge lines.
  for (const e of _machineEdgeLines) {
    e.parent?.remove(e);
    disposeObject(e);
  }
  _machineEdgeLines = [];

  for (const mesh of machineMeshes) {
    if (token !== _edgeBuildToken) return;
    const partId = mesh.userData.partId as string;

    let edgePositions: Float32Array;
    try {
      edgePositions = await computeEdgesOffThread(mesh.geometry, partId);
    } catch (err) {
      // One malformed part must not kill outlines for every other part.
      console.warn(`edge build failed for part ${partId}:`, err);
      emitTelemetry("viewer.edge_build_failed", { part: partId, error: String(err) });
      continue;
    }
    if (token !== _edgeBuildToken) return;

    const edgesGeom = new THREE.BufferGeometry();
    edgesGeom.setAttribute("position", new THREE.Float32BufferAttribute(edgePositions, 3));
    const edgeMat = createMachineEdgeMaterial(sceneForegroundFromTheme());
    const edgeLine = new THREE.LineSegments(edgesGeom, edgeMat);
    edgeLine.position.copy(mesh.position);
    edgeLine.rotation.copy(mesh.rotation);
    edgeLine.scale.copy(mesh.scale);
    edgeLine.userData.partId = partId;
    edgeLine.visible = machineEdges && mesh.visible;
    mesh.parent?.add(edgeLine);
    _machineEdgeLines.push(edgeLine);
  }
  if (token === _edgeBuildToken) _edgesBuilt = true;
  requestRender();
}

/** Toggle CAD-like edge outline mode for machine STLs. */
function setMachineEdges(on: boolean) {
  machineEdges = on;
  if (on && !_edgesBuilt) {
    buildEdgesLazy();
  } else {
    for (const e of _machineEdgeLines) e.visible = on && machineMeshes.some(m => m.userData.partId === e.userData.partId && m.visible);
  }
  requestRender();
}

/** Re-resolve the palette (theme tokens, mode, custom colours) and put it
 *  on every live object: the toolpath streams, the limit overlay and the
 *  selected segment (toolpath controller), the backplot, both bounds boxes,
 *  the reach outlines, the tool materials and a collision tint on screen.
 *  Objects built later read `palette` at creation. */
function refreshPalette() {
  palette = resolveViewerPalette(readRootToken, viewerDefaults);
  toolpath.setColors(palette);
  backplot.setColor(palette.backplot);
  machineBoundsMesh?.setColors(palette.bounds, palette.boundsAlt);
  for (const m of [toolsetterMarker, toolChangeMarker, controlPointMarker]) m?.setColors(palette.bounds, palette.pin);
  for (const g of [reachRoomMesh, reachPartMesh]) g?.setColors(palette.reach, palette.boundsAlt);
  // every 3D label: the theme's pair (viewer/labelPlate.ts)
  { const style = _labelStyle();
    for (const label of _billboardLabels) styleSceneLabel(label, style); }   // colour is no troika layout input: the render request below draws it
  MAT.tool.color.set(palette.tool);
  MAT.cutter.color.set(palette.cutter);
  for (const mesh of [...machineMeshes, toolCutterMesh, toolBodyMesh]) {
    if (mesh?.userData._clashOn) (mesh.material as THREE.MeshStandardMaterial).emissive.set(palette.collision);
  }
  _twpSig = "";   // the plane's role colours changed with the theme
  _twpRefresh();
  requestRender();
}

/** Settings changed a colour or the palette mode: the saved section is in
 *  the settings cache already (saveSection writes it before the debounce),
 *  the server's echo re-applies it once more. */
function applyPaletteFromSettings() {
  Object.assign(viewerDefaults, loadViewerDefaults());
  refreshPalette();
}

/** The palette as drawn (Settings' legend and its first switch to Custom). */
function currentPalette(): ViewerPalette { return { ...palette }; }

// Getter passed to ViewCube — runs every frame so it tracks camera replacement
// (perspective ↔ ortho swap re-binds the local `camera` variable).
function getMainCameraQuaternion(): THREE.Quaternion | null {
  return camera?.quaternion ?? null;
}

defineExpose({
  resetBackplot,
  setView,
  applyViewDirection,
  setLayerVisible,
  setLayerOnTop,
  setTrackingMode,
  switchProjection,
  isOrtho,
  setMachinePartColor,
  setMachineEdges,
  applyPaletteFromSettings,
  currentPalette,
});


</script>

<template>
  <div ref="wrapEl" class="viewerWrapper" :class="{ narrowViewer: hudFit.narrow }">
    <div ref="host" class="viewerHost bordered-panel" />

    <!-- HUD Overlay — one card, one visual language: every live value is a
         grid row (muted letter label | right-aligned value), so feed and
         spindle read exactly like the axis rows. Tool is static context and
         stays a smaller single line. All text sizes scale with --hud-scale
         (settings: HUD scale). -->
    <!-- The top-left column (design wave D9, review round 7 UI-DI16): the
         SIMULATION banner above the DRO card, both in the left zone (never
         under the ViewCube column); fitHud leaves the banner's height free.
         The banner is unmissable: the model is posed along the program, NOT
         the machine, and motion controls are locked. In a narrow viewer it
         says SIMULATION and its "?" the rest (the whole sentence ran past
         both edges and over the DRO). -->
    <div class="viewerTop stack-tight">
    <DisplayPart name="Simulation banner">
    <div v-if="simMode" ref="simBannerEl" class="simBanner overlay-card warn">
      SIMULATION<template v-if="!hudFit.narrow"> &mdash; model shows the program, not the machine</template><HelpIcon v-else label="Simulation">The model shows the program, not the machine; machine controls stay locked until you exit.</HelpIcon>
    </div>
    </DisplayPart>
    <DisplayPart name="Position card">
    <div v-show="hudVisible" ref="hudEl" class="hud hudCard overlay-card stack-tight"
         :class="[`hudScale-${hudFit.scale}`, { hudFoldDetails: hudFit.fold >= HUD_FOLD.details || !toolDetailsOpen, hudFoldMach: hudFit.fold >= HUD_FOLD.mach, hudFoldFS: hudFit.fold >= HUD_FOLD.fs, hudFoldTool: hudFit.fold >= HUD_FOLD.tool, hudFoldHead: hudFit.fold >= HUD_FOLD.head, hudFoldCorner: hudFit.fold >= HUD_FOLD.corner }]"
         :data-hud-fit="hudFit.overflow ? 'overflow' : 'fits'">
      <div class="hudGrid" :class="{ noMach: !hudCfg.showMachine, hudOld: !statusCurrent }">
        <!-- The corner: empty — or, with the tool line folded, the loaded
             tool (plan speeds S3: the one place it shows; .hudFoldHead keeps it). -->
        <span class="hudCorner"><span v-if="hudCfg.showTool" class="hudToolTag">T{{ vst?.tool_number ?? NO_VALUE }}</span></span>
        <span class="hudHead">Work · {{ props.g5xLabel || NO_VALUE }}</span>
        <span v-if="hudCfg.showMachine" class="hudHead hudMachCell">Machine</span>
        <template v-for="a in hudEntries" :key="a.letter">
          <span class="hudAxis" :data-pos-name="`card:${a.index}`">{{ a.letter }}</span>
          <span class="hudWork" :data-pos-axis="a.index" data-pos-place="card" :data-pos-letter="a.letter">{{ fmtCoord(vst?.work_pos?.[a.index], a.letter) }}</span>
          <span v-if="hudCfg.showMachine" class="hudMach hudMachCell">{{ fmtCoord(vst?.machine_pos?.[a.index], a.letter) }}</span>
        </template>
        <template v-if="hudCfg.showFeedSpindle">
          <div class="sep hudFS"></div>
          <span class="hudAxis hudFS">F</span>
          <span class="hudWork hudFS">{{ hudFeed }}</span>
          <span v-if="hudCfg.showMachine" class="hudMach hudMachCell hudFS"></span>
          <span class="hudAxis hudFS">S</span>
          <span class="hudWork hudFS">{{ fmtRpm(vst?.spindle_speed_actual ?? null) }}<span v-if="!hudCfg.showMachine && hudLoad" class="hudLoadInline"> {{ hudLoad }}</span></span>
          <span v-if="hudCfg.showMachine" class="hudMach hudMachCell hudFS">{{ hudLoad }}</span>
        </template>
      </div>

      <template v-if="hudCfg.showTool">
        <div class="sep hudTool"></div>
        <div class="hudCtx hudTool row-tight">
          <span class="hudToolText"><span>T{{ vst?.tool_number ?? NO_VALUE }}</span><span>Ø{{ fmtCoord(vst?.tool_diameter) }}</span><span>L{{ fmtCoord(vst?.tool_length) }}</span></span>
          <!-- The details behind one tap (plan speeds S3, operator 2026-12-19). -->
          <MachineBtn type="windowToggle" class="hudToolToggle" :aria-expanded="toolDetailsOpen"
                      :disabled="!toolDetailsOpen && !hudFit.detailsRoom" :reason="HUD_DETAILS_NO_ROOM"
                      :aria-label="toolDetailsOpen ? 'Hide tool details' : 'Show tool details'"
                      :title="toolDetailsOpen ? 'Hide tool details' : 'Show tool details'"
                      @click="toolDetailsOpen = !toolDetailsOpen"><ChevronUp v-if="toolDetailsOpen" :size="14" /><ChevronDown v-else :size="14" /></MachineBtn>
        </div>
        <!-- Mounted while folded (hidden by .hudFoldDetails): the fit measures
             their room whether they are open or not (Fable R729 F3). -->
        <HudToolDetails class="hudTool hudDetails"
                        :toolNumber="vst?.tool_number ?? null" :row="hudTool.row.value" :tableError="hudTool.tableError.value"
                        :offsetState="hudToolOffset" @retry="hudTool.retry" />
      </template>
      <div v-if="hudCfg.showLoadBar && vst?.spindle_load != null" class="loadBar" :class="spindleLoadZone">
        <div class="loadBarFill" :style="{ width: spindleLoadFillPct + '%' }"></div>
      </div>

    </div>
    </DisplayPart>
    </div>

    <!-- View navigation cube (top-right) -->
    <DisplayPart name="View cube">
    <ViewCube
      ref="viewCubeRef"
      :get-camera-quaternion="getMainCameraQuaternion"
      @view-change="applyViewDirection"
    />
    </DisplayPart>

    <!-- Quick-access grid under the ViewCube: Reset, Clear, PIP, Camera follows -->
    <DisplayPart name="View buttons">
    <div class="viewerQuickGrid">
      <MachineBtn type="viewPreset" aria-label="Reset view" title="Reset view" @click="setView('reset')">Reset</MachineBtn>
      <MachineBtn type="viewPreset" aria-label="Clear backplot" title="Clear backplot" @click="resetBackplot">Clear</MachineBtn>
      <MachineBtn v-if="cameraShown" data-feature="camera" type="viewerQuickToggle" :selected="pipVisible" @click="togglePip" :aria-label="pipVisible ? 'Hide camera' : 'Show camera'" :title="pipVisible ? 'Hide camera' : 'Show camera'">
        <Camera :size="14" />
      </MachineBtn>
      <!-- What the camera follows (operator 2026-12-20: in the gear's place;
           Settings opens by the top button alone). One tap = the next mode. -->
      <MachineBtn type="viewerTrackMode" :selected="trackMode !== 'none'" :disabled="!!trackBlock" :reason="trackBlock ?? undefined"
                  :aria-label="trackLabel" :title="trackLabel" @click="emit('track-mode', TRACK_NEXT[trackMode])">
        <Drill v-if="trackMode === 'tool'" :size="14" />
        <Axis3d v-else-if="trackMode === 'wcs'" :size="14" />
        <LocateOff v-else :size="14" />
      </MachineBtn>
    </div>
    </DisplayPart>

    <!-- Camera PIP overlay — gone with the camera switched off (settings split
         package 3): its stream closes with it (the gateway ends it too) -->
    <DisplayPart name="Camera">
    <CameraPip v-if="cameraShown" data-feature="camera" :visible="pipVisible" @close="closePip" />
    </DisplayPart>


    <!-- The bottom edge (design wave D9): the findings card — the mode chip
         and the warnings ("what to know", kept together — operator
         2026-09-12) and a failed model part — above the program-scrub bar.
         One column, bottom-aligned; the DRO card above leaves its height
         free (fitHud). A finding is a .hudWarn line in this ONE card, never
         a chip of its own (UI-N102). -->
    <div ref="bottomEl" class="viewerBottom stack-tight">
    <DisplayPart name="Notes">
    <div v-if="(hudVisible && hasHudNotes) || failedParts.length || pathRevealText" class="hudNotes overlay-card stack-tight"
         :class="[`hudScale-${hudFit.scale}`, { needsCompact: hudFit.notesCompact, notesOpen }]">
      <!-- Folded (fitHud's last step): one line, the rest behind a toggle. -->
      <div class="hudNotesSummary">
        <span>{{ hudNotesSummary }}</span>
        <MachineBtn type="windowToggle" class="notesToggle" :aria-expanded="notesOpen"
                    :aria-label="notesOpen ? 'Hide viewer warnings' : 'Show viewer warnings'"
                    :title="notesOpen ? 'Hide viewer warnings' : 'Show viewer warnings'"
                    @click="notesOpen = !notesOpen"><ChevronDown v-if="notesOpen" :size="14" /><ChevronUp v-else :size="14" /></MachineBtn>
      </div>
      <!-- The lines: opened in a short viewer they scroll under the pinned
           summary (the bottom column is capped, review round 8, UI-DI17). -->
      <div class="hudNotesBody stack-tight scroll-thin">
      <template v-if="hudVisible">
        <!-- The mode/datum chip leads the warnings (operator, 2026-09-12: the
             readout, the tool line and the load bar are the readout; the chip
             and the warnings are the "what to know" block — keep them together). -->
        <div v-if="hudMode" class="hudMode val-status" :class="hudMode.cls" :title="hudMode.title">
          {{ hudModeLine(true) }}<HelpIcon v-if="hudMode.help" label="Kinematics state">{{ hudMode.help }}</HelpIcon>
        </div>

        <!-- The coordinate basis (F-G5X step 1): ONLY a real finding — the
             interpreter and the status disagree — loud and short; nothing for a
             basis merely not confirmed (operator 2026-11-26). -->
        <div v-if="coordLine" class="hudWarn" data-coord-basis="finding">{{ coordLine.text }}<HelpIcon label="Coordinates">{{ coordLine.help }}</HelpIcon></div>
        <!-- The spindle tool's own length not in effect (plan speeds S3: the
             Tool block's warn row; words by state). -->
        <div v-if="toolWarn" class="hudWarn" data-tool-offset-warn>{{ toolWarn.text }}<HelpIcon label="Tool length">{{ toolWarn.help }}</HelpIcon></div>
        <div v-if="vst?.eoffset_enabled" class="hudWarn">Comp Z {{ fmtNum(vst.eoffset_z, 3) }}</div>
        <div v-if="vst?.rotation_xy" class="hudWarn">Rotation {{ fmtNum(vst.rotation_xy, 1) }}°</div>
        <div v-if="foreignWcs.length" class="hudWarn">Program cuts in {{ foreignWcs.join(', ') }} — {{ props.g5xLabel }} active</div>
        <div v-if="rewrittenWcs.length" class="hudWarn">Program writes {{ rewrittenWcs.join(', ') }} — its preview ignores live edits there</div>
        <!-- A HUD warning's "why" is a HelpIcon beside it (design wave D1,
             UI-N32): the HUD ignores the pointer, so a title never showed on a
             touchscreen; the icon alone takes taps (.hudWarn .helpIcon). -->
        <div v-if="kinsEndWarn" class="hudWarn">{{ kinsEndWarn.text }}<HelpIcon label="Program ends in kinematics">{{ kinsEndWarn.title }}</HelpIcon></div>
        <!-- Stale-preview chips are REPORTS, not actions (operator, 2026-09-12:
             "what still clickable warnings do we have? is it needed?"). The
             gateway owns every re-parse decision — the schema edge once per
             file, the offset / tool-length drift edges when idle — so a click
             here could only race an edge about to fire, or repeat a schema
             parse that already failed. One source decides; the HUD says so. -->
        <div v-if="previewSchemaStale" class="hudWarn">Preview from a different suite version — re-parsing; if it stays, restart the suite<HelpIcon label="Preview version">The preview comes from another suite version. It re-parses once; if this stays, restart the suite.</HelpIcon></div>
        <!-- Same bar as the status banner (one fraction, previewRefreshPct):
             a fixed-width track under the chip, numbers in the tooltip. -->
        <template v-if="previewRefresh">
          <!-- The line names the state only; the reason sits in its "?"
               (operator 2026-10-01: "Preview re-parsing" is enough — the
               reason only took width). -->
          <div class="hudWarn">{{ previewRefresh.first ? "Preview loading" : "Preview re-parsing" }}<HelpIcon label="Preview re-parsing">Why: {{ previewRefreshLabel(previewRefresh.reason) }}. Path, limits, collision check and simulation update when it lands — {{ fmtProgressTimes(previewRefreshElapsedMs, previewRefresh.expected_ms) }}.</HelpIcon></div>
          <div class="progressTrack" :title="fmtProgressTimes(previewRefreshElapsedMs, previewRefresh.expected_ms)"><div class="progressFill" :style="{ width: previewRefreshPct + '%' }"></div></div>
        </template>
        <div v-else-if="showWcsStaleLine" class="hudWarn">Preview uses older offsets — re-parses when idle<HelpIcon label="Preview offsets">A work offset changed after parsing — re-parses once the machine is idle.</HelpIcon></div>
        <!-- The active program's own preview is not on screen (P2b-F1-2/3):
             why, from the one state decider — never another program's path. -->
        <div v-if="previewWaitView.hud" class="hudWarn" data-preview-wait>{{ previewWaitView.hud }}<HelpIcon label="Preview">{{ previewWaitView.help }}</HelpIcon></div>
        <!-- While the re-parse runs, its line with the bar says it (operator
             2026-09-30: no extra line under the bar for the tool measured). -->
        <div v-if="previewTloStale && !previewRefresh" class="hudWarn">Preview parsed with a different T{{ previewTloStale.tool }} length — re-parse follows<HelpIcon label="Preview tool length">T{{ previewTloStale.tool }} was {{ fmtNum(previewTloStale.parsed, 3) }} when parsed, now {{ fmtNum(previewTloStale.live, 3) }} — the preview re-parses with it, during a run too.</HelpIcon></div>
        <div v-if="previewTableStale" class="hudWarn" data-table-stale>Tool table changed — preview updates after the run<HelpIcon label="Preview tool table">{{ previewTableStale.why === "unsupported"
          ? "This machine's random tool changer cannot be re-parsed during a run; the preview re-parses once idle."
          : "The preview's start state is not known for this program; it re-parses once the machine is idle." }}</HelpIcon></div>
        <div v-if="toolpathOverflow" class="hudWarn hudMarkLimit">{{ toolpathOverflowCount }} limit violation{{ toolpathOverflowCount === 1 ? '' : 's' }}</div>
      </template>
      <div v-if="failedParts.length" class="hudWarn">{{ failedParts.length }} machine part{{ failedParts.length === 1 ? '' : 's' }} failed to load — check the model files<HelpIcon label="Model parts">Not loaded: {{ failedParts.join(', ') }}.</HelpIcon></div>
      </div>
      <!-- A finding's view of a hidden layer is PINNED (Codex R31 VP-I02):
           shown with the HUD off and in the folded card too — a layer the
           operator switched off never comes back unexplained, nor only as a
           "warning" in the count. -->
      <div v-if="pathRevealText" class="hudWarn hudPinned" data-path-reveal>{{ pathRevealText }}</div>
    </div>
    </DisplayPart>

    <!-- Program-scrub timeline (stage 2) + collision check (stage 3) -->
    <!-- the check as published with its contact views (plan 3.6): never ahead of them -->
    <DisplayPart name="Timeline">
    <ScrubBar v-if="simShown"
      :collisionBusy="colShown?.busy ?? false"
      :collisionProgress="colShown?.progress ?? 0"
      :sweepTool="{ num: vst?.tool_number ?? null, diam: vst?.tool_diameter ?? null, programTools }"
      :collisionResult="colShown?.result ?? null"
      :collisionTrack="colShown?.track ?? null"
      :collisionStopped="colShown?.stopped ?? null"
      :collisionResumable="colShown?.resumable ?? false"
      :collisionPartial="colShown?.partial ?? null"
      :collisionPartialTrack="colShown?.partialTrack ?? null"
      :collisionEntryResult="colShown?.entryResult ?? null"
      :collisionPrevious="colShown?.previous ?? null"
      :collisionContext="colShown?.context ?? null"
      :collisionHeader="collisionHeader"
      :collisionContextStale="colShown?.contextStale ?? false"
      :collisionRunCheck="colShown?.runCheck ?? null"
      :collisionRunNotChecked="collisionRunNotChecked"
      @timeline-columns="onTimelineColumns"
      @check-entry="runEntryCheck"
      @pose="onScrubPose"
      @finding="onFinding"
      @manual-scrub="endPathReveal"
      @cancel-check="_colInvalidate"
      @open-sim-tab="emit('open-sim-tab')"
      :contactViewFor="contactViewFor"
      :contactsVersion="contactsVersion"
    />
    </DisplayPart>
    </div>

    <!-- the last thing this template updates (displayGuard.ts) -->
    <span hidden data-display-part="viewer" :data-display-beat="displayBeat"></span>
  </div>
</template>

<style scoped>
/* A count of limit violations reads in the ▲ mark's colour (operator
   2026-10-06). */
.hudWarn.hudMarkLimit { color: var(--mark-limit); }
.viewerWrapper {
  position: relative;
  width: 100%;
  height: 100%;
}

/* Quick-access 2×2 grid under the ViewCube: the cube sits --gap-section
   from the top and is --viewcube-size tall (one token, ViewCube.vue reads
   the same one), the grid starts --gap-tight below its bottom edge. */
.viewerQuickGrid {
  position: absolute;
  z-index: var(--z-raised);
  top: calc(var(--gap-section) + var(--viewcube-size) + var(--gap-tight));
  right: var(--gap-section);
  width: var(--viewcube-size);
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--gap-tight);
}


.viewerHost {
  position: relative;
  z-index: var(--z-base);
  width: 100%;
  height: 100%;
  border-radius: var(--radius-container);
  /* The WebGL canvas lives on its own GPU compositor layer, and some
     browsers drop the overflow:hidden rounded clip for composited
     children — the border paints rounded while the canvas escapes
     square. clip-path is applied in the compositor and always holds
     (same workaround as the codeViewer scrollbar clip in style.css). */
  clip-path: inset(0 round var(--radius-container));
  background: color-mix(in oklab, var(--panel) 70%, transparent);
}

/* Every overlay on the viewer sits --gap-section (12px) from its frame —
   the HUD, the quick grid, the STL chip, the sim bar and banner alike. */
/* The top-left column: the sim banner above the DRO card, in the left zone
   (never under the ViewCube column); the column ignores the pointer. */
.viewerTop {
  position: absolute;
  /* The bottom column (later in the DOM, same layer) paints above it: the
     fit keeps them apart, so they meet only when the operator opened a
     detail view (the warnings card) — which then shows
     whole. */
  z-index: var(--z-float);
  top: var(--gap-section);
  left: var(--gap-section);
  max-width: calc(100% - 3 * var(--gap-section) - var(--viewcube-size));
  align-items: flex-start;
  pointer-events: none;
}
.hud {
  max-width: 100%;
  pointer-events: none;
  user-select: none;
}
.simBanner :deep(.helpIcon) { pointer-events: auto; }

/* Single HUD card (chrome from the global .overlay-card, shared with the
   sim bar). Every font-size below multiplies a --fs-* token by --hud-scale
   so the whole card scales coherently from one setting. */
.hudCard {
  --hud-scale: 1;
  padding: var(--gap-controls) var(--gap-section);
  font-variant-numeric: tabular-nums;
  line-height: 1.3;
}
/* The findings card scales with the DRO card (fitHud's pick); md = 1. */
.hudNotes { --hud-scale: 1; }
.hudScale-xxs { --hud-scale: 0.6; }  /* fitHud's last resorts, not settings */
.hudScale-xs { --hud-scale: 0.7; }
.hudScale-sm { --hud-scale: 0.85; }
.hudScale-lg { --hud-scale: 1.25; }
.hudScale-xl { --hud-scale: 1.55; }

/* Position table: axis | work | machine. Work is the distance-readable
   hero; machine rides along smaller and muted. Baseline alignment keeps
   the mixed sizes on one visual line per row. */
.hudGrid {
  display: grid;
  grid-template-columns: auto auto auto;
  column-gap: calc(var(--gap-section) * var(--hud-scale));
  row-gap: var(--gap-micro);
  align-items: baseline;
}
.hudGrid.noMach { grid-template-columns: auto auto; }
/* The fit's folds (fitHud): hidden by class, so each candidate is measured
   on the live card; the operator's own toggles stay v-if — but the tool
   details, folded by class while closed too, so their room is measured
   before the chevron is offered (Fable R729 F3). */
.hudFoldMach .hudGrid { grid-template-columns: auto auto; }
.hudFoldMach .hudMachCell,
.hudFoldFS .hudFS,
.hudFoldDetails .hudDetails,
.hudFoldTool .hudTool,
.hudFoldHead .hudHead { display: none; }
/* The head's corner holds the loaded tool while its line is folded (plan
   speeds S3); the axis letters keep column 1 when the head row is only that
   corner (.hudFoldHead hides the other heads). */
.hudToolTag { display: none; }
.hudFoldTool .hudToolTag { display: inline; }
.hudFoldHead .hudCorner:empty,
.hudFoldCorner .hudCorner { display: none; }
.hudCorner {
  font-size: calc(var(--fs-sm) * var(--hud-scale));
  font-weight: var(--fw-medium);
  white-space: nowrap;
}
.hudGrid > .hudAxis { grid-column: 1; }
/* Divider row between axis block and F/S rows (layout-only override of
   the global .sep divider so it spans the whole grid). */
.hudGrid > .sep { grid-column: 1 / -1; align-self: center; }

.hudHead {
  font-size: calc(var(--fs-sm) * var(--hud-scale));
  color: var(--fg-muted);
  text-align: right;
  white-space: nowrap;
}
.hudAxis {
  font-size: calc(var(--fs-lg) * var(--hud-scale));
  color: var(--fg-muted);
}
.hudWork {
  font-size: calc(var(--fs-2xl) * var(--hud-scale));
  font-weight: var(--fw-semibold);
  text-align: right;
  white-space: nowrap;
  /* Fixed floor ("-999.999" = 8ch) so sign flips and digit growth don't
     resize the grid column — the card keeps constant width while moving.
     Machines with >1m travel grow the column once, then it's stable. */
  min-width: 8ch;
}
/* the status is old: its figures step back, the banner says how old */
.hudGrid.hudOld .hudWork { color: var(--fg-muted); }
.hudMach {
  font-size: calc(var(--fs-lg) * var(--hud-scale));
  color: var(--fg-muted);
  text-align: right;
  white-space: nowrap;
  min-width: 8ch;
}
/* Spindle load riding inside the S value cell when the machine column
   (its usual home) is hidden — machine-column styling, inline. */
.hudLoadInline {
  font-size: calc(var(--fs-lg) * var(--hud-scale));
  color: var(--fg-muted);
}

/* Tool context line: T · Ø · L in G-code notation — no word labels. */
/* Mode line: colour semantics come from the global .val-status.ok/warn/bad/
   muted classes; only layout is local (the HUD's width-0/min-width trick so
   a long text cannot widen the card). */
.hudMode {
  font-size: calc(var(--fs-md) * var(--hud-scale));
  text-align: left;
  /* text + "?" one centred row (the icon never drops onto a line of its own) */
  display: flex;
  align-items: center;
  white-space: normal;
}
.hudCtx {
  font-size: calc(var(--fs-md) * var(--hud-scale));
  font-weight: var(--fw-medium);
  white-space: nowrap;
}
.hudToolText > span + span::before {
  content: " · ";
  opacity: var(--opacity-subtle);
}
/* The tool line's chevron takes the pointer (the card ignores it). */
.hudToolToggle { pointer-events: auto; margin-left: auto; }

/* The HUD ignores the pointer (the camera works through it); the one thing
   in it that takes a tap is a warning's help icon (design wave D1). */
.hudWarn :deep(.helpIcon), .hudMode :deep(.helpIcon) { pointer-events: auto; }
.hudWarn {
  font-size: calc(var(--fs-md) * var(--hud-scale));
  font-weight: var(--fw-medium);
  display: flex;
  align-items: center;
  color: var(--warn-text);
  white-space: normal;
}

/* The re-parse bar rides the card as a row. The global track is flex:1 for
   its row-layout home (GcodePanel); in this column that would zero its
   height — pin it to its own height, stretched to the card's width. */
.hudNotesBody > .progressTrack {
  flex: none;
}
/* The bottom edge: the findings card above the scrub bar, one column. The
   column ignores the pointer (the camera works through it); the scrub bar
   and a finding's "?" take it. */
.viewerBottom {
  position: absolute;
  z-index: var(--z-float);
  left: var(--gap-section);
  right: var(--gap-section);
  bottom: var(--gap-section);
  /* fitHud's cap: an opened detail view never reaches the banner or leaves
     the viewer (UI-DI16/17); the cards shrink, their bodies scroll. */
  max-height: var(--viewer-bottom-max, none);
  align-items: flex-start;
  pointer-events: none;
}
.viewerBottom > .hudNotes,
.viewerBottom > .scrubBar {
  flex: 0 1 auto;
  min-height: 0;
}
.viewerBottom > .scrubBar {
  align-self: stretch;
  pointer-events: auto;
}
/* The folded findings card (fitHud's last step, UI-DI12): the summary line
   stands in for every line until the operator opens it. */
.hudNotesSummary {
  display: none;
  flex: none;
  align-items: center;
  gap: var(--gap-tight);
  font-size: calc(var(--fs-md) * var(--hud-scale));
  font-weight: var(--fw-medium);
  color: var(--warn-text);
}
.hudNotes.needsCompact > .hudNotesSummary { display: flex; }
.hudNotes.needsCompact:not(.notesOpen) > :not(.hudNotesSummary):not(.hudPinned) { display: none; }
/* A pinned line stays whole under the column's cap (the body scrolls). */
.hudPinned { flex: none; }
.hudNotesSummary > .notesToggle { pointer-events: auto; }
/* Pinned summary (flex: none above), scrolling lines: a capped column
   shrinks the body. Opened — or cut by the cap (fitHud's .scrolls) — the
   lines take the pointer: a touch must scroll them. */
.hudNotesBody {
  min-height: 0;
  overflow-y: auto;
  /* A line's "?" reaches past its glyph by its invisible hit area
     (--help-hit, style.css .helpIcon::before): in this scroller that reach
     was overflow — a scrollbar under the off-datum chip, the card 10 px
     taller, an uncut body that took the pointer (operator, 2026-09-27) —
     and the scroller clipped the target. The padding holds the reach (at the
     top no more than the gap above: the summary's toggle stays whole), the
     negative margin gives the room back: the card keeps its size. */
  --help-reach: calc((var(--help-hit) - var(--help-icon-size)) / 2);
  --help-reach-top: min(var(--help-reach), var(--gap-tight));
  padding: var(--help-reach-top) var(--help-reach) var(--help-reach) 0;
  margin: calc(-1 * var(--help-reach-top)) calc(-1 * var(--help-reach)) calc(-1 * var(--help-reach)) 0;
}
.hudNotes.notesOpen > .hudNotesBody,
.hudNotesBody.scrolls { pointer-events: auto; }
.hudNotes {
  /* the left zone, like the DRO card: never under the ViewCube column */
  max-width: calc(100% - var(--gap-section) - var(--viewcube-size));
  overflow: hidden;
  padding: var(--gap-tight) var(--gap-section);
  line-height: 1.3;
}
/* A narrow pane (fitHud: < NARROW_VIEWER_PX) draws the ViewCube and its
   quick grid smaller — beside a DRO card a 140 px cube left the card no
   width at 150 % portrait. The cube reads the token for its CSS size. */
.viewerWrapper.narrowViewer { --viewcube-size: 96px; }

</style>
