<script setup lang="ts">
import { ref, computed, inject, onMounted, onUnmounted, watch, type Ref } from "vue";
import DialogFrame from "./DialogFrame.vue";
import MachineBtn from "./MachineBtn.vue";
import { fmtNum, NO_VALUE } from "./format";
import { AXIS_HEX, AXIS_CSS } from "./axisColors";
import MachineInput from "./MachineInput.vue";
import MachineToggle from "./MachineToggle.vue";
import MachineRadio from "./MachineRadio.vue";
import { usePermissions, useFire } from "./permissions";
import ChoiceGroup from "./ChoiceGroup.vue";
import type { ChoiceOption } from "./choiceGroup";
import { confirmedSection, loadProbeDefaults, loadProbeDraft, saveProbeDefaults, settingsVersion, serverSettingsReady,
  deviceState, deviceSettingsBlock, type ProbeDefaults } from "./defaults";
import CornerGlyph from "./CornerGlyph.vue";
import Gate from "./Gate.vue";
import FormField from "./FormField.vue";
import HelpIcon from "./HelpIcon.vue";
import { PROBE_HINT_FIELDS, CAL_ROUND_FIELD, CAL_RECT_FIELDS, SCAN_FIELDS, unitText,
         bossPocketRefusal, bossPocketNote } from "./probeFields";
import { showBtnHint } from "./btnHint";
import { status, request } from "./lcncWs";
import { calOffsetView, type CalRefusal } from "./calibrationView";
import { fieldStates, sectionRefusal } from "./fieldState";
import { savesVersion, sectionSave } from "./confirmedSaves";
import { PROBE_SETTING_KEYS, SETTINGS_UNREAD_REASON, actsOnJob, changesJob, probeJobVars } from "./probeJob";
import { probeMachineState, probeSectionLine, settingsOpenText, valuesSource } from "./probeMachine";
import { LABEL_FONT_URL } from "./viewer/labelFont";
import TabNav from "./TabNav.vue";
import { tabIds } from "./tabIds";
import { PROBE_SWITCHES, PROBE_VIEWS, type ProbeView } from "./probeViews";
import { PROBE_FALLBACK } from "./probeVars";
import { features, featureShown } from "./features";

const props = defineProps<{
  probing: boolean;
  probeTripped: boolean;
  probeInput: boolean;
  probedPosition: number[] | null;
  workPos: number[];
  probeResults: Record<string, number> | null;
  eoffsetZ: number | null;
  /** The pin as the status reports it; null = not read (never OFF). */
  eoffsetEnabled: boolean | null;
  /** its last switch is not answered: it may still come (statusStore.ts) */
  compUnanswered: boolean;
  compMethod: number | null;  // 0=nearest, 1=linear, 2=cubic
  compGridVersion: number;
  surfacePoints: [number, number, number][] | null;
  compGrid: { x: number[]; y: number[]; zi: number[][]; method: number } | null;
  /** Owner's per-channel load state (App.vue, UI-10): the panel only renders it. */
  surfaceState?: { points: string; pointsError: string | null; grid: string; gridError: string | null };
  surfaceLayerVisible: boolean;
  /** a complete scan's map is there: the compensation may go on */
  mapReady: boolean;
  /** A configured rotary is off zero (backend `rotary_at_zero === false`), so
   *  an ACTIVE surface map is no longer valid for the tool's orientation. Only
   *  used for the live truth label — the gating itself is `surfaceComp`. */
  rotaryTilted: boolean;
  /** The side pane is narrow: the procedure is chosen by App's select in the
   *  tab bar instead of this grid (design wave D3, DR decision). */
  narrow?: boolean;
  /** The machine's linear unit — the unit of every length and feed field. */
  linearUnit: string;
  /** The procedures of the functions switched on (settings split package 3,
   *  App: one list for this grid and the narrow select). */
  views: readonly { id: ProbeView; label: string }[];
  /** The procedure in use stays after its function went off — until left. */
  heldNote: string | null;
}>();

const emit = defineEmits<{
  (e: "abort"): void;
  (e: "simTrip"): void;
  (e: "listProbeMacros"): void;
  /** A form's values by their purpose (settings split package 3, R336) —
   *  every purpose switched on, ONE command (Codex R344 SS-I10). */
  (e: "setParams", sets: Partial<Record<"probe" | "surface", Record<string, number>>>): void;
  (e: "runProbe", payload: { vars: Record<string, number>; macro: string }): void;
  (e: "runSurface", vars: Record<string, number>): void;
  (e: "getProbeResults"): void;
  (e: "getCompGrid"): void;
  (e: "setCompensation", enable: boolean): void;
  (e: "toggleSurfaceLayer", on: boolean): void;
}>();


const can = usePermissions();
const themeMode = inject<Ref<string>>("themeMode", ref("auto"));
const isDev = import.meta.env.DEV;

// ─── Sub-view navigation ──────────────────────────────────────────
// The procedure: a TabNav grid here, App's select in the narrow tab bar
// (v-model:view — one state for both).
const probeView = defineModel<ProbeView>("view", { default: "outside" });
const probeViewLabel = computed(() => PROBE_VIEWS.find(v => v.id === probeView.value)?.label ?? "");
// The surface view with the surface map OFF shows only the compensation —
// its state and its OFF (SS334-02: an active offset is never hidden) — unless
// it is the view in use when the map went off (held whole until left).
const surfaceFull = computed(() => featureShown.surfaceMap.value || props.heldNote !== null);
const compOnlyNote = computed(() => surfaceFull.value ? null
  : props.eoffsetEnabled === true ? "Surface map is off — the compensation is still on: turn it off here"
  : "Surface map is off — the compensation state is not read");

// ─── Reset confirmation (the calibration offset) ─────────────────
const resetAsk = ref(false);
function confirmReset() {
  resetAsk.value = false;
  void calReset();
}

// ─── Grid probe operations ────────────────────────────────────────
type GridOp = {
  id: string;
  label: string;
  macro: string;
  description: string;
};


const outsideGrid: GridOp[] = [
  { id: "bl", label: "BL",  macro: "probe_back_left_top_corner",   description: "Back-left corner" },
  { id: "b",  label: "B",   macro: "probe_back_top_side",          description: "Back edge" },
  { id: "br", label: "BR",  macro: "probe_back_right_top_corner",  description: "Back-right corner" },
  { id: "l",  label: "L",   macro: "probe_left_top_side",          description: "Left edge" },
  { id: "z",  label: "Z",   macro: "probe_z_minus_wco",            description: "Z surface" },
  { id: "r",  label: "R",   macro: "probe_right_top_side",         description: "Right edge" },
  { id: "fl", label: "FL",  macro: "probe_front_left_top_corner",  description: "Front-left corner" },
  { id: "f",  label: "F",   macro: "probe_front_top_side",         description: "Front edge" },
  { id: "fr", label: "FR",  macro: "probe_front_right_top_corner", description: "Front-right corner" },
];

const insideGrid: GridOp[] = [
  { id: "bl", label: "BL",  macro: "probe_back_left_inside_corner",   description: "Back-left inside corner" },
  { id: "b",  label: "B",   macro: "probe_back_top_side",             description: "Back wall" },
  { id: "br", label: "BR",  macro: "probe_back_right_inside_corner",  description: "Back-right inside corner" },
  { id: "l",  label: "L",   macro: "probe_left_top_side",             description: "Left wall" },
  { id: "z",  label: "Z",   macro: "probe_z_minus_wco",               description: "Z surface" },
  { id: "r",  label: "R",   macro: "probe_right_top_side",            description: "Right wall" },
  { id: "fl", label: "FL",  macro: "probe_front_left_inside_corner",  description: "Front-left inside corner" },
  { id: "f",  label: "F",   macro: "probe_front_top_side",            description: "Front wall" },
  { id: "fr", label: "FR",  macro: "probe_front_right_inside_corner", description: "Front-right inside corner" },
];

const bossGrid: GridOp[] = [
  { id: "rb",  label: "Round Boss",     macro: "probe_round_boss",                description: "Probe outside of round feature" },
  { id: "rp",  label: "Round Pocket",   macro: "probe_round_pocket",              description: "Probe inside of round hole (edge start)" },
  { id: "rpc", label: "Round Pocket C", macro: "probe_round_pocket_center_start", description: "Probe inside of round hole (center start)" },
  { id: "xb",  label: "Rect Boss",      macro: "probe_rect_boss",                 description: "Probe outside of rectangular feature" },
  { id: "xp",  label: "Rect Pocket",    macro: "probe_rect_pocket",               description: "Probe inside of rectangular pocket (edge start)" },
  { id: "xpc", label: "Rect Pocket C",  macro: "probe_rect_pocket_center_start",  description: "Probe inside of rectangular pocket (center start)" },
];

const ridgeGrid: GridOp[] = [
  { id: "rx",  label: "Ridge X",    macro: "probe_ridge_x",                description: "Probe ridge in X axis" },
  { id: "vx",  label: "Valley X",   macro: "probe_valley_x",               description: "Probe valley in X axis (edge start)" },
  { id: "vxc", label: "Valley X C", macro: "probe_valley_x_center_start",  description: "Probe valley in X axis (center start)" },
  { id: "ry",  label: "Ridge Y",    macro: "probe_ridge_y",                description: "Probe ridge in Y axis" },
  { id: "vy",  label: "Valley Y",   macro: "probe_valley_y",               description: "Probe valley in Y axis (edge start)" },
  { id: "vyc", label: "Valley Y C", macro: "probe_valley_y_center_start",  description: "Probe valley in Y axis (center start)" },
];

const angleGrid: GridOp[] = [
  { id: "cx+", label: "BL",  macro: "probe_corner_x_plus_edge_angle",  description: "Back-left corner angle" },
  { id: "tb",  label: "B",   macro: "probe_top_back_edge_angle",       description: "Back edge angle" },
  { id: "cy-", label: "BR",  macro: "probe_corner_y_minus_edge_angle", description: "Back-right corner angle" },
  { id: "tl",  label: "L",   macro: "probe_top_left_edge_angle",       description: "Left edge angle" },
  { id: "z",   label: "Z",   macro: "probe_z_minus_wco",              description: "Z surface" },
  { id: "tr",  label: "R",   macro: "probe_top_right_edge_angle",      description: "Right edge angle" },
  { id: "cy+", label: "FL",  macro: "probe_corner_y_plus_edge_angle",  description: "Front-left corner angle" },
  { id: "tf",  label: "F",   macro: "probe_top_front_edge_angle",      description: "Front edge angle" },
  { id: "cx-", label: "FR",  macro: "probe_corner_x_minus_edge_angle", description: "Front-right corner angle" },
];

const activeGridOp = ref<string | null>(null);
const calAxis = ref(0); // 0=avg XY, 1=X only, 2=Y only

// ─── Parameters ───────────────────────────────────────────────────
// Parameter order matches config v0.2 subroutines:
// #1=probe_tool, #2=slow_fr, #3=fast_fr, #4=traverse_fr, #5=max_distance, #6=clearance
// (#7, the calibration offset, is the gateway's: the active record — P5-1 c)
const { autoZero: _fallbackAutoZero, ...PROBE_PARAMS } = PROBE_FALLBACK;
const params = ref({ ...PROBE_PARAMS });

const autoZero = ref(false);
const setRotation = computed({
  get: () => params.value.wcoRotation === 1,
  set: (v: boolean) => { params.value.wcoRotation = v ? 1 : 0; saveParams("wcoRotation"); },
});

/** Set Rotation turns nothing while Auto Zero is off: the routine only measures. */
const rotationWhy = computed(() => autoZero.value ? undefined : "Needs Auto Zero");

// The procedure's own inputs are a form: a probe runs with what it shows,
// under its own gate — this tab's latest values, confirmed or not (BG-19).
// The settings every procedure shares (Settings › Probing) count as the
// server holds them (probeJob.ts, package 5b).
function loadParams() {
  const saved = loadProbeDraft();
  autoZero.value = saved.autoZero;
  const { autoZero: _, ...rest } = saved;
  Object.assign(params.value, rest);
}

/** `field`: the one just entered — a change of its own, the same value too
 *  (P5: an entry repeated after a refusal is a new change). */
function saveParams(field: keyof ProbeDefaults) {
  const view = probeView.value;
  saveProbeDefaults({ [field]: (formNow.value as ProbeDefaults)[field] }, () => pushParams(view));
}
/** The convenience after a saved entry (package 5a): the machine's numbers of
 *  its procedure follow once, with what the SERVER holds — a refused entry
 *  sends nothing, and the next probe writes its own values anyway. */
function pushParams(view: ProbeView) {
  if (!can.value.ready) return;
  const held = loadProbeDefaults();
  const { "3036": _axis, ...vars } = probeJobVars({ view }, held, held);
  if (view === "surface") { if (features.value.surfaceMap) emit("setParams", { surface: vars }); }
  else if (features.value.probing) emit("setParams", { probe: vars });
}

// Re-read when another client changes probe settings
watch(settingsVersion, () => { loadParams(); });

onMounted(() => {
  loadParams();
});

// ─── Status ───────────────────────────────────────────────────────
const probeStatus = computed(() => {
  if (props.probing) return "PROBING";
  if (props.probeTripped) return "TRIPPED";
  return "IDLE";
});

const statusClass = computed(() => {
  if (props.probing) return "probing";
  if (props.probeTripped) return "tripped";
  return "";
});

const probeIndicatorClass = computed(() => {
  if (props.probeInput) return "tripped";
  return "";
});

// ─── Run probe ────────────────────────────────────────────────────
/** The job's values, once, at the press (probeJob.ts) — null: this
 *  connection's settings are not read yet, said at the pressed control; only
 *  a new press starts then. */
function jobVars(routine: string): Record<string, number> | null {
  if (!serverSettingsReady.value) {
    showBtnHint(() => document.querySelector(`[data-probe-op="${routine}"]`), SETTINGS_UNREAD_REASON);
    return null;
  }
  return probeJobVars({ view: probeView.value, routine, calAxis: calAxis.value }, loadProbeDefaults(), formNow.value);
}

function runGridProbe(op: GridOp) {
  if (!can.value.ready || props.probing) return;
  const vars = jobVars(op.macro);
  if (!vars) return;
  activeGridOp.value = op.id;
  emit("runProbe", { vars, macro: op.macro });
}

// The size contract per cell (P4-5): the cell's state and the press's
// admission read the SAME fields; a pocket at 0 says its limited search.
const bossRefusal = computed<Record<string, string | null>>(() =>
  Object.fromEntries(bossGrid.map(op => [op.id, bossPocketRefusal(op.id, params.value as Record<string, unknown>)])));
const bossNote = computed<Record<string, string | null>>(() =>
  Object.fromEntries(bossGrid.map(op => [op.id, bossPocketNote(op.id, params.value as Record<string, unknown>)])));
const bossLabel = (op: GridOp) => bossNote.value[op.id] ? `${op.description} — ${bossNote.value[op.id]}` : op.description;
// The RESTING note under the size fields (Codex R437 MT-I24): while a
// pocket's size is 0 its bounded search is said before any press — one line
// per pocket shape; the boss cells say theirs through their dimmed state.
const pocketNotes = computed(() => [
  bossNote.value.rp ? `Round Pocket: ${bossNote.value.rp}` : null,
  bossNote.value.xp ? `Rect Pocket: ${bossNote.value.xp}` : null,
].filter((t): t is string => !!t));

function runBossProbe(op: GridOp) {
  if (!can.value.ready || props.probing) return;
  const cell = () => document.querySelector(`[data-boss-op="${op.id}"]`);
  const why = bossPocketRefusal(op.id, params.value as Record<string, unknown>);
  if (why) { showBtnHint(cell, why); return; }
  const vars = jobVars(op.macro);
  if (!vars) return;
  const note = bossPocketNote(op.id, params.value as Record<string, unknown>);
  if (note) showBtnHint(cell, note);
  activeGridOp.value = op.id;
  emit("runProbe", { vars, macro: op.macro });
}

function runCalProbe(macro: string) {
  if (!can.value.ready || props.probing) return;
  const vars = jobVars(macro);
  if (vars) emit("runProbe", { vars, macro });
}

function resetCal() {
  if (!can.value.ready || props.probing) return;
  resetAsk.value = true;
}

// ─── Calibration offset and candidate (P5, W3; operator 2026-11-23 O-2/O-4) ──
// The gateway's record and candidate — the same on every client. This
// client's refusal of Apply stays where it began (the block), for its run.
const calRefusal = ref<CalRefusal | null>(null);
const calActive = computed(() => status.value?.probe_calibration ?? null);
const calView = computed(() => calOffsetView(calActive.value, status.value?.cal_candidate ?? null,
  props.linearUnit, calRefusal.value));
const whyOf = (r: { ok?: boolean; error?: unknown } | null): string | null | undefined =>
  !r ? null : r.ok === false ? (typeof r.error === "string" ? r.error : "refused") : undefined;
async function calDecide(kind: "cal_apply" | "cal_discard") {
  const note = calView.value.note;
  if (note?.kind !== "pending") return;
  calRefusal.value = null;
  const why = whyOf(kind === "cal_apply"
    ? await request({ cmd: "cal_apply", run: note.run, value: note.value })
    : await request({ cmd: "cal_discard", run: note.run }));
  if (why !== undefined) calRefusal.value = { kind, run: note.run, why };
}
async function calReset() {
  const rev = calActive.value?.rev ?? null;
  calRefusal.value = null;
  const why = whyOf(await request({ cmd: "cal_reset" }));
  if (why !== undefined) calRefusal.value = { kind: "cal_reset", rev, why };
}

// ─── The inputs against the server, and what the machine holds (P5-2, W1) ──
// The bar is the field's, the line the section's: one fact in one place. The
// line judges exactly what the next job of this procedure sends (probeJob.ts).
const formNow = computed<ProbeDefaults>(() => ({ ...params.value, autoZero: autoZero.value }));
const heldProbe = computed(() => { void settingsVersion.value; return loadProbeDefaults(); });
const states = computed(() => fieldStates("probe", formNow.value, heldProbe.value));
/** A setting of Settings › Probing this tab changed that the server does not hold. */
const settingsOpen = computed(() => {
  void savesVersion.value; void settingsVersion.value;
  const st = fieldStates("probe", loadProbeDraft(), heldProbe.value);
  return [...PROBE_SETTING_KEYS].some(k => st[k]);
});
const sectionLine = computed(() => {
  const view = probeView.value, stored = confirmedSection("probe") !== undefined;
  const acting = Object.entries(states.value).filter(([f]) => actsOnJob(view, f));
  // the procedure's OWN refused input first: its reason stands nowhere else
  const why = acting.map(([f, s]) => s === "refused" ? sectionSave("probe")?.refused(f) : null).find(w => w != null);
  if (why) return { text: `Not saved: ${why}`, refused: true };
  if (settingsOpen.value) return { text: settingsOpenText(stored), refused: false };
  // Angle's line speaks for the eight cells that turn: with both switches on
  // its Z cell alone sends #3031 = 0 (Codex R786 MT-I271)
  const job = { view, calAxis: calAxis.value };
  const own = acting.filter(([f]) => changesJob(job, f, heldProbe.value, formNow.value)).map(([, s]) => s);
  const vars = serverSettingsReady.value ? probeJobVars(job, heldProbe.value, formNow.value) : null;
  return probeSectionLine(sectionRefusal("probe"), probeMachineState(vars,
    valuesSource(stored, own), status.value?.probe_booking));
});

// ─── Surface map ──────────────────────────────────────────────────
function runSurfaceScan() {
  if (!can.value.ready || props.probing) return;
  const vars = jobVars("surface_scan");
  if (vars) emit("runSurface", vars);
}

function refreshSurface() {
  emit("getProbeResults");
  emit("getCompGrid");
}


const METHOD_LABELS: Record<number, string> = { 0: "Nearest", 1: "Linear", 2: "Cubic" };

// The method is a machine choice (Codex R265 F-COMP S2): checked is what
// the status reports — null checks nothing, never Cubic — and a request is
// pending until the status shows it ("Not confirmed" after 5 s).
const fire = useFire();
const METHOD_OPTIONS: ChoiceOption<number>[] = Object.entries(METHOD_LABELS)
  .map(([id, label]) => ({ value: Number(id), label, gate: "compMethod" }));
const methodAct = (m: number) => fire({ cmd: "set_compensation_method", method: m }, "probe");

function onCompToggle(v: boolean | undefined) { if (v !== undefined) emit("setCompensation", v); }


// ─── Inline 3D surface viewer ────────────────────────────────────
const surfaceContainer = ref<HTMLDivElement | null>(null);
const surfaceViewerActive = computed(() =>
  probeView.value === 'surface' && (props.surfacePoints?.length ?? 0) > 0
);

/** Viridis-like colormap (simplified 5-stop) */
function viridis(t: number): [number, number, number] {
  t = Math.max(0, Math.min(1, t));
  const c: [number, number, number][] = [
    [68, 1, 84], [59, 82, 139], [33, 145, 140], [94, 201, 98], [253, 231, 37],
  ];
  const idx = t * (c.length - 1);
  const i = Math.floor(idx);
  const f = idx - i;
  const a = c[Math.min(i, c.length - 1)]!;
  const b = c[Math.min(i + 1, c.length - 1)]!;
  return [
    Math.round(a[0] + (b[0] - a[0]) * f),
    Math.round(a[1] + (b[1] - a[1]) * f),
    Math.round(a[2] + (b[2] - a[2]) * f),
  ];
}


// Persistent surface viewer state — lives for the duration of surfaceViewerActive.
// Splitting setup (renderer/camera/controls) from rebuild (geometry/mesh/labels)
// avoids re-creating the WebGL context on every data update, which was blocking
// the JS main thread for 300ms–1500ms per call on slow hardware (Intel N100).
let _svRenderer: any = null;
let _svScene: any = null;
let _svCamera: any = null;
let _svControls: any = null;
let _svLabels: any[] = [];    // Text objects — disposed on rebuild
let _svItems: any[] = [];     // all scene children added during rebuild
let _svRo: ResizeObserver | null = null;
let _threeCleanup: (() => void) | null = null;
let _renderTimer: ReturnType<typeof setTimeout> | null = null;

function scheduleRender() {
  if (_renderTimer) clearTimeout(_renderTimer);
  _renderTimer = setTimeout(() => {
    _renderTimer = null;
    if (surfaceViewerActive.value && props.surfacePoints?.length) {
      render3DSurface(props.surfacePoints!);
    }
  }, 150);
}

// Render-on-demand (like the main viewer): render once on a data change and on
// OrbitControls 'change' (user interaction), NOT a continuous rAF loop. The old loop
// re-rendered the heavy surface every frame forever — even with the probing tab
// hidden — dropping frames until a browser reload. enableDamping is off, so there's
// no inertia to animate; 'change' covers all camera motion.
function _svRenderOnce() {
  if (!_svRenderer || !_svScene || !_svCamera) return;
  for (const lbl of _svLabels) lbl.quaternion.copy(_svCamera.quaternion);
  _svRenderer.render(_svScene, _svCamera);
}

function render3DSurface(pts: [number, number, number][]) {
  if (!surfaceContainer.value || pts.length < 3) return;
  // Atomic render: scipy comp grid required, no IDW fallback
  const grid = props.compGrid;
  if (!grid || grid.x.length < 2 || grid.y.length < 2) return;

  // Dynamic import Three.js (already bundled, cached after first load)
  Promise.all([
    import("three"),
    import("three/examples/jsm/controls/OrbitControls.js"),
    import("troika-three-text"),
  ]).then(([THREE, { OrbitControls }, { Text }]) => {
      const container = surfaceContainer.value!;
      const style = getComputedStyle(document.documentElement);
      const bgColor = style.getPropertyValue('--bg').trim();
      const fgColor = style.getPropertyValue('--fg').trim();

      // ── One-time setup: create renderer/scene/camera only on first render ─────
      // On subsequent renders (new data, theme change) we reuse the existing
      // context — no WebGL re-initialisation, no shader recompilation.
      if (!_svRenderer) {
        const w = container.clientWidth || 300;
        const h = container.clientHeight || 200;

        _svScene = new THREE.Scene();
        _svCamera = new THREE.PerspectiveCamera(45, w / h, 0.1, 10000);
        _svCamera.up.set(0, 0, 1); // Z-up before OrbitControls construction
        _svRenderer = new THREE.WebGLRenderer({ antialias: true });
        _svRenderer.setSize(w, h);
        container.innerHTML = "";
        container.appendChild(_svRenderer.domElement);

        _svControls = new OrbitControls(_svCamera, _svRenderer.domElement);
        _svControls.enableDamping = false;
        _svControls.rotateSpeed = 0.6;
        _svControls.zoomSpeed = 1.2;
        _svControls.panSpeed = 0.8;
        _svControls.enablePan = true;
        _svControls.screenSpacePanning = true;

        // Render-on-demand: only when the user moves the camera (no rAF loop).
        _svControls.addEventListener("change", _svRenderOnce);

        _svRo = new ResizeObserver(() => {
          const cw = container.clientWidth || 1;
          const ch = container.clientHeight || 1;
          if (cw === 0 || ch === 0) return;
          _svCamera!.aspect = cw / ch;
          _svCamera!.updateProjectionMatrix();
          _svRenderer!.setSize(cw, ch);
          _svRenderOnce();
        });
        _svRo.observe(container);

        _threeCleanup = () => {
          _svControls?.removeEventListener("change", _svRenderOnce);
          _svRo?.disconnect(); _svRo = null;
          for (const lbl of _svLabels) { _svScene?.remove(lbl); lbl.dispose(); }
          _svLabels = [];
          _svItems = [];
          _svRenderer?.dispose(); _svRenderer = null;
          _svScene = null; _svCamera = null; _svControls = null;
          container.innerHTML = "";
        };
      }

      // ── Rebuild: remove previous scene items, build from current data ─────────
      // Remove all data-specific objects (mesh, dots, labels, lights, arrows)
      for (const obj of _svItems) {
        _svScene.remove(obj);
        if (obj.geometry) obj.geometry.dispose();
        if (obj.material) {
          if (Array.isArray(obj.material)) obj.material.forEach((m: any) => m.dispose());
          else obj.material.dispose();
        }
        if (typeof obj.dispose === "function") obj.dispose();  // InstancedMesh.instanceMatrix
      }
      for (const lbl of _svLabels) { _svScene.remove(lbl); lbl.dispose(); }
      _svLabels = [];
      _svItems = [];

      _svScene.background = new THREE.Color(bgColor);

      // Build mesh from scipy-interpolated comp grid (atomic — early return above
      // ensures grid is valid here)
      const nx = grid.x.length, ny = grid.y.length;
      const gxRange = grid.x[nx - 1]! - grid.x[0]!;
      const gyRange = grid.y[ny - 1]! - grid.y[0]!;
      const geom = new THREE.PlaneGeometry(gxRange || 1, gyRange || 1, nx - 1, ny - 1);
      const posArr = geom.attributes.position!;

      // First pass: set XY positions and collect Z values (handle NaN/null from scipy)
      let gridZMin = Infinity, gridZMax = -Infinity;
      for (let iy = 0; iy < ny; iy++) {
        for (let ix = 0; ix < nx; ix++) {
          const vi = iy * nx + ix;
          let z = grid.zi[ix]?.[iy];
          // Complete grid expected — out-of-hull cells are filled server-side now
          // (compensation.py nearest backfill; a95fc7d "no IDW fallback"). A residual
          // null only means a stale/pre-fix grid file → render flat, no main-thread scan.
          if (z == null || !isFinite(z)) z = 0;
          if (z < gridZMin) gridZMin = z;
          if (z > gridZMax) gridZMax = z;
          posArr.setX(vi, grid.x[ix]! - grid.x[0]! - (gxRange / 2));
          posArr.setY(vi, grid.y[iy]! - grid.y[0]! - (gyRange / 2));
          posArr.setZ(vi, z); // raw Z, scaled below
        }
      }

      // Second pass: scale Z for visualization and apply colors
      const gzRange = gridZMax - gridZMin || 0.001;
      const gzScale = Math.min(gxRange || 1, gyRange || 1) * 0.3;
      const colors: number[] = [];
      for (let i = 0; i < posArr.count; i++) {
        const z = posArr.getZ(i);
        const t = (z - gridZMin) / gzRange;
        posArr.setZ(i, t * gzScale);
        const [r, g, b] = viridis(t);
        colors.push(r / 255, g / 255, b / 255);
      }
      geom.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));

      // Bounds for dot/label/arrow placement come from the grid
      const xMin = grid.x[0]!;
      const yMin = grid.y[0]!;
      const xRange = gxRange || 1, yRange = gyRange || 1;
      const zMin = gridZMin, zRange = gzRange;

      geom.computeVertexNormals();
      const mat = new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide });
      const mesh = new THREE.Mesh(geom, mat);
      _svScene.add(mesh);
      _svItems.push(mesh);

      // Measured points as ONE InstancedMesh (same fix as the main viewer, F7):
      // one draw call instead of N scene meshes. With dense maps (the 5000-point
      // test grid) per-point meshes made rotate/zoom visibly choppy here while
      // the main viewer stayed fluent.
      const dotGeom = new THREE.SphereGeometry(Math.min(xRange, yRange) * 0.015, 8, 8);
      const dotMat = new THREE.MeshBasicMaterial({ color: 0xff3333 });
      const zScale = Math.min(xRange, yRange) * 0.3;
      const labelFs = Math.max(xRange, yRange) * 0.03;
      const dots = new THREE.InstancedMesh(dotGeom, dotMat, pts.length);
      const _m = new THREE.Matrix4();
      for (let i = 0; i < pts.length; i++) {
        const p = pts[i]!;
        _m.makeTranslation(p[0] - xMin - xRange / 2, p[1] - yMin - yRange / 2,
                           (p[2] - zMin) / zRange * zScale);
        dots.setMatrixAt(i, _m);
      }
      dots.instanceMatrix.needsUpdate = true;
      _svScene.add(dots);
      _svItems.push(dots);

      // Z-value labels: each is a separate GPU text object (own draw call) AND is
      // billboarded per rendered frame — thousands are both unreadable and the
      // dominant rotate/zoom cost. Real probe maps are tens-to-hundreds of points;
      // past the threshold the numbers are visual noise, so skip them (loudly).
      const LABELS_MAX = 250;
      if (pts.length <= LABELS_MAX) {
        for (const p of pts) {
          const sx = p[0] - xMin - xRange / 2;
          const sy = p[1] - yMin - yRange / 2;
          const sz = (p[2] - zMin) / zRange * zScale;
          const lbl = new Text();
          lbl.font = LABEL_FONT_URL;
          lbl.text = p[2].toFixed(3);
          lbl.fontSize = labelFs;
          lbl.color = fgColor;
          lbl.anchorX = "center";
          lbl.anchorY = "middle";
          lbl.outlineWidth = "4%";
          lbl.outlineColor = bgColor;
          lbl.depthWrite = false;
          lbl.position.set(sx, sy, sz + zScale * 0.08 + Math.min(xRange, yRange) * 0.025);
          lbl.sync(_svRenderOnce);   // on-demand render: repaint once the glyphs exist
          _svScene.add(lbl);
          _svLabels.push(lbl);
        }
      } else {
        console.info(`[surface] ${pts.length} probe points > ${LABELS_MAX} — per-point Z labels hidden for readability/performance`);
      }

      // Lighting
      const ambient = new THREE.AmbientLight(0xffffff, 0.5);
      const dirLight = new THREE.DirectionalLight(0xffffff, 0.8);
      dirLight.position.set(1, 1, 2);
      _svScene.add(ambient);
      _svScene.add(dirLight);
      _svItems.push(ambient, dirLight);

      // X/Y/Z axis arrows with labels
      const arrowLen = Math.max(xRange, yRange) * 0.18;
      const arrowOrigin = new THREE.Vector3(-xRange / 2 - arrowLen * 0.3, -yRange / 2 - arrowLen * 0.3, 0);
      const xArrow = new THREE.ArrowHelper(new THREE.Vector3(1, 0, 0), arrowOrigin, arrowLen, AXIS_HEX.x, arrowLen * 0.15, arrowLen * 0.08);
      const yArrow = new THREE.ArrowHelper(new THREE.Vector3(0, 1, 0), arrowOrigin, arrowLen, AXIS_HEX.y, arrowLen * 0.15, arrowLen * 0.08);
      const zArrow = new THREE.ArrowHelper(new THREE.Vector3(0, 0, 1), arrowOrigin, arrowLen, AXIS_HEX.z, arrowLen * 0.15, arrowLen * 0.08);
      _svScene.add(xArrow, yArrow, zArrow);
      _svItems.push(xArrow, yArrow, zArrow);

      const axisFs = arrowLen * 0.35;
      for (const [text, color, offset] of [
        ["X", AXIS_CSS.x, new THREE.Vector3(arrowLen * 1.15, 0, 0)],
        ["Y", AXIS_CSS.y, new THREE.Vector3(0, arrowLen * 1.15, 0)],
        ["Z", AXIS_CSS.z, new THREE.Vector3(0, 0, arrowLen * 1.15)],
      ] as [string, string, InstanceType<typeof THREE.Vector3>][]) {
        const lbl = new Text();
        lbl.font = LABEL_FONT_URL;
        lbl.text = text;
        lbl.fontSize = axisFs;
        lbl.color = color;
        lbl.anchorX = "center";
        lbl.anchorY = "middle";
        lbl.outlineWidth = "4%";
        lbl.outlineColor = bgColor;
        lbl.depthWrite = false;
        lbl.position.copy(arrowOrigin).add(offset);
        lbl.sync(_svRenderOnce);
        _svScene.add(lbl);
        _svLabels.push(lbl);
      }

      // Zoom to fit — compute bounding box of all scene objects
      const box = new THREE.Box3().setFromObject(_svScene);
      const center = box.getCenter(new THREE.Vector3());
      const sphere = box.getBoundingSphere(new THREE.Sphere());
      const fov = _svCamera.fov * (Math.PI / 180);
      const dist = sphere.radius / Math.sin(fov / 2) * 1.1;
      const dir = new THREE.Vector3(1, -1, 1).normalize();
      _svCamera.position.copy(center).addScaledVector(dir, dist);
      _svControls.target.copy(center);
      _svControls.update();
      _svRenderOnce();  // render-on-demand: paint the new data once
    });
}

// Auto-fetch probe results when entering surface tab
watch(probeView, (view) => {
  if (view === 'surface' && !props.surfacePoints?.length) {
    emit('getProbeResults');
  }
});

// Render inline viewer when active (surface tab + points exist).
// scheduleRender() debounces all triggers into a single 150ms-delayed render,
// preventing double WebGL-context creation (tab-switch + compGrid reply) that
// would block the JS main thread for 600ms–3s and miss client heartbeats.
watch(surfaceViewerActive, (active) => {
  if (active) {
    emit("getCompGrid");
    scheduleRender();
  } else {
    if (_renderTimer) { clearTimeout(_renderTimer); _renderTimer = null; }
    if (_threeCleanup) { _threeCleanup(); _threeCleanup = null; }
  }
});

// Re-render when comp grid arrives while viewer is active
watch(() => props.compGrid, () => {
  if (surfaceViewerActive.value) scheduleRender();
});

// Re-render when surface points arrive (first visit or new scan)
watch(() => props.surfacePoints, (pts) => {
  if (surfaceViewerActive.value && pts?.length) scheduleRender();
});

// Re-render when theme changes while viewer is active
watch(themeMode, () => {
  if (surfaceViewerActive.value) scheduleRender();
});

// Fetch grid when compensation.py increments the version counter (loadMap done)
watch(() => props.compGridVersion, (ver, prev) => {
  if (ver !== prev) emit("getCompGrid");
});

onUnmounted(() => {
  if (_threeCleanup) { _threeCleanup(); _threeCleanup = null; }
});

// fmt → fmtNum imported from format.ts

function fmtR(key: string): string {
  return fmtNum(props.probeResults?.[key]);
}
</script>

<template>
  <div class="probePanelWrap stack-tight">
    <!-- The procedure grid (pinned, four columns — design wave D3) -->
    <TabNav v-if="!narrow" v-model="probeView" :tabs="views" label="Probing procedure" id-base="probe" :columns="4" />
    <div v-if="heldNote" class="statusNote warn" role="status">{{ heldNote }}</div>

    <div class="stack-sections probePanel scroll-thin fade-scroll" role="tabpanel" :id="tabIds('probe', probeView).panel"
         :aria-labelledby="narrow ? undefined : tabIds('probe', probeView).tab" :aria-label="narrow ? probeViewLabel : undefined">
    <!-- Control bar: a switch stands only where it acts (probeViews.ts) -->
    <div class="controlBar actionGroup">
      <MachineToggle v-if="PROBE_SWITCHES[probeView].autoZero" gate="probeParam" v-model="autoZero" label="Auto Zero" @update:model-value="saveParams('autoZero')" />
      <MachineToggle v-if="PROBE_SWITCHES[probeView].setRotation" gate="probeParam" v-model="setRotation" label="Set Rotation"
                     :disabled="!!rotationWhy" :reason="rotationWhy" />
      <div class="controlBarRight">
        <div class="row-tight">
          <span class="statusDot" :class="probeIndicatorClass"></span>
          <span class="label-muted md">Probe</span>
        </div>
        <div class="row-tight">
          <span class="statusDot" :class="statusClass"></span>
          <span class="label-muted md mono">{{ probeStatus }}</span>
        </div>
        <MachineBtn v-if="isDev" type="simTrip" @click="emit('simTrip')">Sim Trip</MachineBtn>
        <MachineBtn type="abort" @click="emit('abort')" />
      </div>
    </div>

    <!-- ═══ OUTSIDE CORNERS VIEW ═══ -->
    <template v-if="probeView === 'outside'">
      <div class="gridSection stack-sections">
      <div class="stack-controls">
        <div class="sub">Probe Operation</div>
        <div class="gridWrap">
          <MachineBtn
            v-for="op in outsideGrid"
            :key="op.id"
            type="probeCell"
            :data-probe-op="op.macro"
            class="gridCell"
            :class="{ probing: probing && activeGridOp === op.id }"
            :title="op.description"
            :aria-label="op.description"
            @click="runGridProbe(op)"
          >
            <CornerGlyph mode="outside" :corner="op.id" />
          </MachineBtn>
        </div>
      </div>
      </div>
    </template>

    <!-- ═══ INSIDE CORNERS VIEW ═══ -->
    <template v-else-if="probeView === 'inside'">
      <div class="gridSection stack-sections">
      <div class="stack-controls">
        <div class="sub">Probe Operation</div>
        <div class="gridWrap">
          <MachineBtn
            v-for="op in insideGrid"
            :key="op.id"
            type="probeCell"
            :data-probe-op="op.macro"
            class="gridCell"
            :class="{ probing: probing && activeGridOp === op.id }"
            :title="op.description"
            :aria-label="op.description"
            @click="runGridProbe(op)"
          >
            <CornerGlyph mode="inside" :corner="op.id" />
          </MachineBtn>
        </div>
      </div>
      </div>
    </template>

    <!-- ═══ BOSS / POCKET VIEW ═══ -->
    <template v-else-if="probeView === 'boss'">
      <div class="gridSection stack-sections">
      <div class="stack-controls">
        <div class="sub">Probe Operation</div>
        <div class="gridWrap bossGrid">
          <MachineBtn
            v-for="op in bossGrid"
            :key="op.id"
            type="probeCell"
            :data-probe-op="op.macro"
            class="gridCell"
            :class="{ probing: probing && activeGridOp === op.id }"
            :disabled="!!bossRefusal[op.id]"
            :reason="bossRefusal[op.id] ?? undefined"
            :title="bossLabel(op)"
            :aria-label="bossLabel(op)"
            :data-boss-op="op.id"
            @click="runBossProbe(op)"
          >
            <!-- Round Boss: solid circle workpiece, probe at CENTER, arrows inward tips at surface -->
            <svg v-if="op.id === 'rb'" viewBox="0 0 80 80" class="gridIcon">
              <circle cx="40" cy="40" r="22" class="workpiece" />
              <polygon points="40,18 35,9 45,9" class="arrowHead" />
              <polygon points="40,62 35,71 45,71" class="arrowHead" />
              <polygon points="18,40 9,35 9,45" class="arrowHead" />
              <polygon points="62,40 71,35 71,45" class="arrowHead" />
              <circle cx="40" cy="40" r="8" class="crosshair" />
              <circle cx="40" cy="40" r="4" class="probeTip" />
            </svg>
            <!-- Round Pocket: ring workpiece, probe OUTSIDE left, arrows outward tips at walls -->
            <svg v-else-if="op.id === 'rp'" viewBox="0 0 80 80" class="gridIcon">
              <path d="M0 0H80V80H0Z M40 18a22 22 0 1 0 0 44a22 22 0 1 0 0-44Z" fill-rule="evenodd" class="workpiece" />
              <circle cx="5" cy="40" r="3" class="probeTip" />
              <polygon points="40,18 35,27 45,27" class="arrowHead" />
              <polygon points="40,62 35,53 45,53" class="arrowHead" />
              <polygon points="18,40 27,35 27,45" class="arrowHead" />
              <polygon points="62,40 53,35 53,45" class="arrowHead" />
              <circle cx="40" cy="40" r="2.5" class="crosshair" />
            </svg>
            <!-- Round Pocket Center Start: ring workpiece, probe at CENTER, arrows outward tips at walls -->
            <svg v-else-if="op.id === 'rpc'" viewBox="0 0 80 80" class="gridIcon">
              <path d="M0 0H80V80H0Z M40 18a22 22 0 1 0 0 44a22 22 0 1 0 0-44Z" fill-rule="evenodd" class="workpiece" />
              <polygon points="40,18 35,27 45,27" class="arrowHead" />
              <polygon points="40,62 35,53 45,53" class="arrowHead" />
              <polygon points="18,40 27,35 27,45" class="arrowHead" />
              <polygon points="62,40 53,35 53,45" class="arrowHead" />
              <circle cx="40" cy="40" r="8" class="crosshair" />
              <circle cx="40" cy="40" r="4" class="probeTip" />
            </svg>
            <!-- Rect Boss: solid rect workpiece, probe at CENTER, arrows inward -->
            <svg v-else-if="op.id === 'xb'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="15" y="15" width="50" height="50" rx="2" class="workpiece" />
              <polygon points="40,15 35,6 45,6" class="arrowHead" />
              <polygon points="40,65 35,74 45,74" class="arrowHead" />
              <polygon points="15,40 6,35 6,45" class="arrowHead" />
              <polygon points="65,40 74,35 74,45" class="arrowHead" />
              <circle cx="40" cy="40" r="8" class="crosshair" />
              <circle cx="40" cy="40" r="4" class="probeTip" />
            </svg>
            <!-- Rect Pocket: ring workpiece (rect hole), probe OUTSIDE left, arrows outward tips at walls -->
            <svg v-else-if="op.id === 'xp'" viewBox="0 0 80 80" class="gridIcon">
              <path d="M0 0H80V80H0Z M15 15H65V65H15Z" fill-rule="evenodd" class="workpiece" />
              <circle cx="5" cy="40" r="3" class="probeTip" />
              <polygon points="40,15 35,24 45,24" class="arrowHead" />
              <polygon points="40,65 35,56 45,56" class="arrowHead" />
              <polygon points="15,40 24,35 24,45" class="arrowHead" />
              <polygon points="65,40 56,35 56,45" class="arrowHead" />
              <circle cx="40" cy="40" r="2.5" class="crosshair" />
            </svg>
            <!-- Rect Pocket Center Start: ring workpiece (rect hole), probe at CENTER, arrows outward tips at walls -->
            <svg v-else-if="op.id === 'xpc'" viewBox="0 0 80 80" class="gridIcon">
              <path d="M0 0H80V80H0Z M15 15H65V65H15Z" fill-rule="evenodd" class="workpiece" />
              <polygon points="40,15 35,24 45,24" class="arrowHead" />
              <polygon points="40,65 35,56 45,56" class="arrowHead" />
              <polygon points="15,40 24,35 24,45" class="arrowHead" />
              <polygon points="65,40 56,35 56,45" class="arrowHead" />
              <circle cx="40" cy="40" r="8" class="crosshair" />
              <circle cx="40" cy="40" r="4" class="probeTip" />
            </svg>
          </MachineBtn>
        </div>
      </div>

      <!-- Rough feature sizes (FormField, one row under the grid) -->
      <div class="inlineParams">
        <FormField v-for="f in PROBE_HINT_FIELDS.boss" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" inline :state="states[f.key]">
          <template #default="{ input }">
            <MachineInput v-bind="input" gate="probeParam" type="number" v-model.number="params[f.key]"
                          :min="f.min" :max="f.max" :integer="f.integer" @change="saveParams(f.key)" />
          </template>
          <template #help>{{ f.help }}</template>
        </FormField>
      </div>
      <div v-if="pocketNotes.length" class="settingDesc stack-micro"><span v-for="n in pocketNotes" :key="n">{{ n }}</span></div>
      </div>
    </template>

    <!-- ═══ EDGE ANGLE VIEW ═══ -->
    <template v-else-if="probeView === 'angle'">
      <div class="gridSection stack-sections">
      <div class="stack-controls">
        <div class="sub">Probe Operation</div>
        <div class="gridWrap angleGrid">
          <MachineBtn
            v-for="op in angleGrid"
            :key="op.id"
            type="probeCell"
            :data-probe-op="op.macro"
            class="gridCell"
            :class="{ probing: probing && activeGridOp === op.id }"
            :title="op.description"
            :aria-label="op.description"
            @click="runGridProbe(op)"
          >
            <!-- Top Front (F): 56×56 square, arrows ↑ from below, crosshair on bottom edge -->
            <svg v-if="op.id === 'tf'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="12" y="2" width="56" height="56" class="workpiece" transform="rotate(-4, 40, 30)" />
              <circle cx="30" cy="38" r="4" class="probeTip" />
              <polygon points="30,58 25,69 35,69" class="arrowHead" />
              <polygon points="52,58 47,69 57,69" class="arrowHead" />
              <circle cx="30" cy="58" r="2.5" class="crosshair" />
            </svg>
            <!-- Top Back (B): 56×56 square, arrows ↓ from above, crosshair on top edge -->
            <svg v-else-if="op.id === 'tb'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="12" y="22" width="56" height="56" class="workpiece" transform="rotate(-4, 40, 50)" />
              <circle cx="50" cy="42" r="4" class="probeTip" />
              <polygon points="50,22 45,11 55,11" class="arrowHead" />
              <polygon points="28,22 23,11 33,11" class="arrowHead" />
              <circle cx="50" cy="22" r="2.5" class="crosshair" />
            </svg>
            <!-- Top Left (L): 56×56 square, arrows → from left, crosshair on left edge -->
            <svg v-else-if="op.id === 'tl'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="22" y="12" width="56" height="56" class="workpiece" transform="rotate(-4, 50, 40)" />
              <circle cx="42" cy="30" r="4" class="probeTip" />
              <polygon points="22,30 11,25 11,35" class="arrowHead" />
              <polygon points="22,52 11,47 11,57" class="arrowHead" />
              <circle cx="22" cy="30" r="2.5" class="crosshair" />
            </svg>
            <!-- Top Right (R): 56×56 square, arrows ← from right, crosshair on right edge -->
            <svg v-else-if="op.id === 'tr'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="2" y="12" width="56" height="56" class="workpiece" transform="rotate(-4, 30, 40)" />
              <circle cx="38" cy="50" r="4" class="probeTip" />
              <polygon points="58,50 69,45 69,55" class="arrowHead" />
              <polygon points="58,28 69,23 69,33" class="arrowHead" />
              <circle cx="58" cy="50" r="2.5" class="crosshair" />
            </svg>
            <!-- Z surface: rotated workpiece centered, crosshair+probe center -->
            <svg v-else-if="op.id === 'z'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="10" y="10" width="60" height="60" class="workpiece" transform="rotate(-4, 40, 40)" />
              <circle cx="40" cy="40" r="9" class="crosshair" />
              <circle cx="40" cy="40" r="5" class="probeTip" />
              <text x="40" y="60" class="gridZLabel">Z</text>
            </svg>
            <!-- Corner X+ (BL): 1×↓ + 2×→, two arrows cross at probe dot -->
            <svg v-else-if="op.id === 'cx+'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="22" y="22" width="56" height="56" class="workpiece" transform="rotate(-4, 50, 50)" />
              <circle cx="42" cy="42" r="4" class="probeTip" />
              <polygon points="42,22 37,11 47,11" class="arrowHead" />
              <polygon points="22,42 11,37 11,47" class="arrowHead" />
              <polygon points="22,64 11,59 11,69" class="arrowHead" />
              <circle cx="22" cy="22" r="2.5" class="crosshair" transform="rotate(-4, 50, 50)" />
            </svg>
            <!-- Corner X− (FR): 1×↑ + 2×←, two arrows cross at probe dot -->
            <svg v-else-if="op.id === 'cx-'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="2" y="2" width="56" height="56" class="workpiece" transform="rotate(-4, 30, 30)" />
              <circle cx="38" cy="38" r="4" class="probeTip" />
              <polygon points="38,58 33,69 43,69" class="arrowHead" />
              <polygon points="58,38 69,33 69,43" class="arrowHead" />
              <polygon points="58,16 69,11 69,21" class="arrowHead" />
              <circle cx="58" cy="58" r="2.5" class="crosshair" transform="rotate(-4, 30, 30)" />
            </svg>
            <!-- Corner Y+ (FL): 1×→ + 2×↑, two arrows cross at probe dot -->
            <svg v-else-if="op.id === 'cy+'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="22" y="2" width="56" height="56" class="workpiece" transform="rotate(-4, 50, 30)" />
              <circle cx="42" cy="38" r="4" class="probeTip" />
              <polygon points="22,38 11,33 11,43" class="arrowHead" />
              <polygon points="42,58 37,69 47,69" class="arrowHead" />
              <polygon points="64,58 59,69 69,69" class="arrowHead" />
              <circle cx="22" cy="58" r="2.5" class="crosshair" transform="rotate(-4, 50, 30)" />
            </svg>
            <!-- Corner Y− (BR): 1×← + 2×↓, two arrows cross at probe dot -->
            <svg v-else-if="op.id === 'cy-'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="2" y="22" width="56" height="56" class="workpiece" transform="rotate(-4, 30, 50)" />
              <circle cx="38" cy="42" r="4" class="probeTip" />
              <polygon points="58,42 69,37 69,47" class="arrowHead" />
              <polygon points="38,22 33,11 43,11" class="arrowHead" />
              <polygon points="16,22 11,11 21,11" class="arrowHead" />
              <circle cx="58" cy="22" r="2.5" class="crosshair" transform="rotate(-4, 30, 50)" />
            </svg>
          </MachineBtn>
        </div>
      </div>

      <!-- Rough feature sizes (FormField, one row under the grid) -->
      <div class="inlineParams">
        <FormField v-for="f in PROBE_HINT_FIELDS.angle" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" inline :state="states[f.key]">
          <template #default="{ input }">
            <MachineInput v-bind="input" gate="probeParam" type="number" v-model.number="params[f.key]"
                          :min="f.min" :max="f.max" :integer="f.integer" @change="saveParams(f.key)" />
          </template>
          <template #help>{{ f.help }}</template>
        </FormField>
      </div>
      </div>
    </template>

    <!-- ═══ CALIBRATE VIEW ═══ -->
    <template v-else-if="probeView === 'cal'">
      <div class="gridSection calSection stack-controls">
      <!-- The two cell rows and their sizes in ONE grid: the sizes share one
           label / "?" / field / unit column across both rows (subgrid),
           each set centred on its row of cells. -->
      <div class="calGrid">
      <!-- Round calibration: buttons + diameter -->
          <div class="calBtnPair">
            <div class="stack-micro">
              <MachineBtn type="probeCell" class="gridCell" data-probe-op="probe_cal_round_pocket" title="Round hole — edge start" aria-label="Round hole — edge start" @click="runCalProbe('probe_cal_round_pocket')">
                <svg viewBox="0 0 80 80" class="gridIcon">
                  <path d="M0 0H80V80H0Z M40 18a22 22 0 1 0 0 44a22 22 0 1 0 0-44Z" fill-rule="evenodd" class="workpiece" />
                  <circle cx="5" cy="40" r="3" class="probeTip" />
                  <polygon points="40,18 35,27 45,27" class="arrowHead" />
                  <polygon points="40,62 35,53 45,53" class="arrowHead" />
                  <polygon points="18,40 27,35 27,45" class="arrowHead" />
                  <polygon points="62,40 53,35 53,45" class="arrowHead" />
                  <circle cx="40" cy="40" r="2.5" class="crosshair" />
                </svg>
              </MachineBtn>
              <span class="label-muted calCaption" aria-hidden="true">Round hole<br />edge start</span>
            </div>
            <div class="stack-micro">
              <MachineBtn type="probeCell" class="gridCell" data-probe-op="probe_cal_round_boss" title="Round boss — above centre" aria-label="Round boss — above centre" @click="runCalProbe('probe_cal_round_boss')">
                <svg viewBox="0 0 80 80" class="gridIcon">
                  <circle cx="40" cy="40" r="22" class="workpiece" />
                  <polygon points="40,18 35,9 45,9" class="arrowHead" />
                  <polygon points="40,62 35,71 45,71" class="arrowHead" />
                  <polygon points="18,40 9,35 9,45" class="arrowHead" />
                  <polygon points="62,40 71,35 71,45" class="arrowHead" />
                  <circle cx="40" cy="40" r="8" class="crosshair" />
                  <circle cx="40" cy="40" r="4" class="probeTip" />
                </svg>
              </MachineBtn>
              <span class="label-muted calCaption" aria-hidden="true">Round boss<br />above centre</span>
            </div>
          </div>
          <div class="calParamStacked">
            <FormField v-for="f in [CAL_ROUND_FIELD]" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" inline :state="states[f.key]">
              <template #default="{ input }">
                <MachineInput v-bind="input" gate="probeParam" type="number" v-model.number="params[f.key]"
                              :min="f.min" :max="f.max" :integer="f.integer" @change="saveParams(f.key)" />
              </template>
              <template #help>{{ f.help }}</template>
            </FormField>
          </div>

      <!-- Rect calibration: buttons + x/y width -->
          <div class="calBtnPair">
            <div class="stack-micro">
              <MachineBtn type="probeCell" class="gridCell" data-probe-op="probe_cal_square_pocket" title="Rect pocket — edge start" aria-label="Rect pocket — edge start" @click="runCalProbe('probe_cal_square_pocket')">
                <svg viewBox="0 0 80 80" class="gridIcon">
                  <path d="M0 0H80V80H0Z M15 15H65V65H15Z" fill-rule="evenodd" class="workpiece" />
                  <circle cx="5" cy="40" r="3" class="probeTip" />
                  <polygon points="40,15 35,24 45,24" class="arrowHead" />
                  <polygon points="40,65 35,56 45,56" class="arrowHead" />
                  <polygon points="15,40 24,35 24,45" class="arrowHead" />
                  <polygon points="65,40 56,35 56,45" class="arrowHead" />
                  <circle cx="40" cy="40" r="2.5" class="crosshair" />
                </svg>
              </MachineBtn>
              <span class="label-muted calCaption" aria-hidden="true">Rect pocket<br />edge start</span>
            </div>
            <div class="stack-micro">
              <MachineBtn type="probeCell" class="gridCell" data-probe-op="probe_cal_square_boss" title="Rect boss — above centre" aria-label="Rect boss — above centre" @click="runCalProbe('probe_cal_square_boss')">
                <svg viewBox="0 0 80 80" class="gridIcon">
                  <rect x="15" y="15" width="50" height="50" class="workpiece" />
                  <polygon points="40,15 35,6 45,6" class="arrowHead" />
                  <polygon points="40,65 35,74 45,74" class="arrowHead" />
                  <polygon points="15,40 6,35 6,45" class="arrowHead" />
                  <polygon points="65,40 74,35 74,45" class="arrowHead" />
                  <circle cx="40" cy="40" r="8" class="crosshair" />
                  <circle cx="40" cy="40" r="4" class="probeTip" />
                </svg>
              </MachineBtn>
              <span class="label-muted calCaption" aria-hidden="true">Rect boss<br />above centre</span>
            </div>
          </div>
          <div class="calParamStacked calParamPair">
            <FormField v-for="f in CAL_RECT_FIELDS" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" inline :state="states[f.key]">
              <template #default="{ input }">
                <MachineInput v-bind="input" gate="probeParam" type="number" v-model.number="params[f.key]"
                              :min="f.min" :max="f.max" :integer="f.integer" @change="saveParams(f.key)" />
              </template>
              <template #help>{{ f.help }}</template>
            </FormField>
          </div>
      </div>

      <!-- Calibrate On, and directly under it the calibration offset (W3,
           operator O-4: inside the cells' box): the active value, what the
           machine holds of it, Reset; a candidate with Apply / Discard. -->
      <div class="stack-micro">
        <div class="row-controls">
          <span id="probeCalAxisLabel" class="sub">Calibrate On</span>
          <div class="radioGroup inline" role="radiogroup" aria-labelledby="probeCalAxisLabel">
            <label><MachineRadio gate="probeParam" name="calAxis" :value="0" v-model.number="calAxis" /> Avg XY</label>
            <label><MachineRadio gate="probeParam" name="calAxis" :value="1" v-model.number="calAxis" /> X Error</label>
            <label><MachineRadio gate="probeParam" name="calAxis" :value="2" v-model.number="calAxis" /> Y Error</label>
          </div>
        </div>
        <div class="statusNote" data-cal="active">
          <span>Calibration offset <strong class="mono">{{ calView.value }}</strong><template v-if="calView.resetRefusal ?? calView.machine"><span
            class="calDot" aria-hidden="true"> · </span><span class="calPart" :class="calView.resetRefusal ? 'text-danger' : 'text-muted'">{{
            calView.resetRefusal ?? calView.machine }}</span></template></span>
          <MachineBtn type="probeReset" aria-label="Reset Calibration" @click="resetCal">Reset</MachineBtn>
        </div>
        <div v-if="calView.note?.kind === 'pending'" class="statusNote warn" role="status" data-cal="candidate">
          <!-- one row in every case (operator 2026-11-24): an Apply the gateway
               could not carry out says so in the row's second part, never in a
               bar of its own; "not armed" never gets here — the buttons are
               closed by their gate and say it on a press -->
          <span>{{ calView.note.lead }}<span class="calDot" aria-hidden="true"> · </span><span class="calPart"
            :class="{ 'text-danger': calView.refusal }" data-cal="detail">{{ calView.refusal ?? calView.note.detail }}</span></span>
          <div class="row-tight">
            <MachineBtn type="calApply" @click="calDecide('cal_apply')">Apply</MachineBtn>
            <MachineBtn type="calDiscard" @click="calDecide('cal_discard')">Discard</MachineBtn>
          </div>
        </div>
        <div v-if="calView.note && calView.note.kind !== 'pending'" class="statusNote" data-cal="outcome"
             :class="{ ok: calView.note.kind === 'applied', warn: calView.note.kind === 'stale' }" role="status">
          <span>{{ calView.note.text }}</span>
        </div>
      </div>
      </div>
    </template>

    <!-- ═══ RIDGE / VALLEY VIEW ═══ -->
    <template v-else-if="probeView === 'ridge'">
      <div class="gridSection stack-sections">
      <div class="stack-controls">
        <div class="sub">Probe Operation</div>
        <div class="gridWrap bossGrid">
          <MachineBtn
            v-for="op in ridgeGrid"
            :key="op.id"
            type="probeCell"
            :data-probe-op="op.macro"
            class="gridCell"
            :class="{ probing: probing && activeGridOp === op.id }"
            :title="op.description"
            :aria-label="op.description"
            @click="runGridProbe(op)"
          >
            <!-- Ridge X: vertical bar, 2 horizontal arrows inward, probe+crosshair at center -->
            <svg v-if="op.id === 'rx'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="25" y="0" width="30" height="80" class="workpiece" />
              <polygon points="25,40 16,35 16,45" class="arrowHead" />
              <polygon points="55,40 64,35 64,45" class="arrowHead" />
              <circle cx="40" cy="40" r="8" class="crosshair" />
              <circle cx="40" cy="40" r="4" class="probeTip" />
            </svg>
            <!-- Ridge Y: horizontal bar, 2 vertical arrows inward, probe+crosshair at center -->
            <svg v-else-if="op.id === 'ry'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="0" y="25" width="80" height="30" class="workpiece" />
              <polygon points="40,25 35,16 45,16" class="arrowHead" />
              <polygon points="40,55 35,64 45,64" class="arrowHead" />
              <circle cx="40" cy="40" r="8" class="crosshair" />
              <circle cx="40" cy="40" r="4" class="probeTip" />
            </svg>
            <!-- Valley X: two vertical walls, 2 horizontal arrows outward, probe dot outside left -->
            <svg v-else-if="op.id === 'vx'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="0" y="0" width="20" height="80" class="workpiece" />
              <rect x="60" y="0" width="20" height="80" class="workpiece" />
              <polygon points="20,40 29,35 29,45" class="arrowHead" />
              <polygon points="60,40 51,35 51,45" class="arrowHead" />
              <circle cx="5" cy="40" r="3" class="probeTip" />
              <circle cx="40" cy="40" r="2.5" class="crosshair" />
            </svg>
            <!-- Valley Y: two horizontal walls, 2 vertical arrows outward, probe dot outside top -->
            <svg v-else-if="op.id === 'vy'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="0" y="0" width="80" height="20" class="workpiece" />
              <rect x="0" y="60" width="80" height="20" class="workpiece" />
              <polygon points="40,20 35,29 45,29" class="arrowHead" />
              <polygon points="40,60 35,51 45,51" class="arrowHead" />
              <circle cx="40" cy="5" r="3" class="probeTip" />
              <circle cx="40" cy="40" r="2.5" class="crosshair" />
            </svg>
            <!-- Valley X Center: two vertical walls, 2 horizontal arrows outward, probe+crosshair at center -->
            <svg v-else-if="op.id === 'vxc'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="0" y="0" width="20" height="80" class="workpiece" />
              <rect x="60" y="0" width="20" height="80" class="workpiece" />
              <polygon points="20,40 29,35 29,45" class="arrowHead" />
              <polygon points="60,40 51,35 51,45" class="arrowHead" />
              <circle cx="40" cy="40" r="8" class="crosshair" />
              <circle cx="40" cy="40" r="4" class="probeTip" />
            </svg>
            <!-- Valley Y Center: two horizontal walls, 2 vertical arrows outward, probe+crosshair at center -->
            <svg v-else-if="op.id === 'vyc'" viewBox="0 0 80 80" class="gridIcon">
              <rect x="0" y="0" width="80" height="20" class="workpiece" />
              <rect x="0" y="60" width="80" height="20" class="workpiece" />
              <polygon points="40,20 35,29 45,29" class="arrowHead" />
              <polygon points="40,60 35,51 45,51" class="arrowHead" />
              <circle cx="40" cy="40" r="8" class="crosshair" />
              <circle cx="40" cy="40" r="4" class="probeTip" />
            </svg>
          </MachineBtn>
        </div>
      </div>

      <!-- Rough feature sizes (FormField, one row under the grid) -->
      <div class="inlineParams">
        <FormField v-for="f in PROBE_HINT_FIELDS.ridge" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" inline :state="states[f.key]">
          <template #default="{ input }">
            <MachineInput v-bind="input" gate="probeParam" type="number" v-model.number="params[f.key]"
                          :min="f.min" :max="f.max" :integer="f.integer" @change="saveParams(f.key)" />
          </template>
          <template #help>{{ f.help }}</template>
        </FormField>
      </div>
      </div>
    </template>

    <!-- ─── Surface Map ─── -->
    <template v-else-if="probeView === 'surface'">
      <div v-if="compOnlyNote" class="statusNote warn" role="status">{{ compOnlyNote }}</div>
      <div v-if="surfaceFull" class="formGrid">
        <div class="sub">Scan Grid</div>
        <FormField v-for="f in SCAN_FIELDS" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" :state="states[f.key]">
          <template #default="{ input }">
            <MachineInput v-bind="input" gate="scanParam" type="number" v-model.number="params[f.key]"
                          :min="f.min" :max="f.max" :integer="f.integer" @change="saveParams(f.key)" />
          </template>
          <template #help>{{ f.help }}</template>
        </FormField>
      </div>

      <div v-if="surfaceFull" class="sep"></div>

      <div class="row-sections">
        <div v-if="surfaceFull" ref="surfaceContainer" class="surface3d no-drag-scroll">
          <!-- State, not silence (UI-10): loading, nothing recorded yet, or a
               failure with its reason and a retry — never a toast for an
               absent file. -->
          <div v-if="!surfacePoints?.length && surfaceState?.points === 'loading'" class="emptyState loading">Loading surface map…</div>
          <div v-else-if="surfaceState?.points === 'error'" class="statusNote error surfaceError" role="alert">
            <span>Surface points: {{ surfaceState.pointsError }}</span>
            <MachineBtn type="retry" @click="emit('getProbeResults')">Retry</MachineBtn>
          </div>
          <div v-else-if="!surfacePoints?.length" class="emptyState">No surface map recorded yet</div>
        </div>
        <div class="compPanel stack-controls">
          <template v-if="surfaceFull">
          <MachineBtn type="surfaceScan" data-probe-op="surface_scan" @click="runSurfaceScan">Start Scan</MachineBtn>
          <MachineBtn type="surfaceRefresh" @click="refreshSurface"
                      :title="surfaceState?.points === 'loading' || surfaceState?.grid === 'loading' ? 'Loading…' : 'Reload the recorded points and the compensation grid'">
            {{ surfaceState?.points === 'loading' || surfaceState?.grid === 'loading' ? 'Loading…' : 'Reload Data' }}
          </MachineBtn>
          <div v-if="surfaceState?.grid === 'error'" class="statusNote error" role="alert">
            <span>Grid: {{ surfaceState.gridError }}</span>
            <MachineBtn type="retry" @click="emit('getCompGrid')">Retry</MachineBtn>
          </div>
          <div v-else-if="surfaceState?.grid === 'empty'" class="emptyState">No compensation grid yet</div>
          <div class="sep"></div>
          </template>
          <div class="row-tight">
            <span class="compDot" :class="{ on: eoffsetEnabled === true }"></span>
            <span>Compensation: <b class="stable-width"><span :class="{ alt: eoffsetEnabled !== true }">ON</span><span :class="{ alt: eoffsetEnabled !== false }">OFF</span><span :class="{ alt: eoffsetEnabled !== null }">{{ NO_VALUE }}</span></b></span>
          </div>
          <span v-if="eoffsetZ != null" class="text-muted mono">Z: {{ fmtNum(eoffsetZ, 4) }}</span>
          <template v-if="surfaceFull">
          <div class="sep"></div>
          <div class="sub">Method</div>
          <ChoiceGroup label="Compensation method" :options="METHOD_OPTIONS" :modelValue="compMethod" :act="methodAct" />
          <div class="sep"></div>
          <!-- The layer is THIS device's viewer setting: greyed until the
               device is saved (M8) -->
          <Gate :open="deviceState === 'saved'" :reason="deviceSettingsBlock()">
            <MachineToggle gate="viewerSetting" :modelValue="surfaceLayerVisible"
              @update:modelValue="emit('toggleSurfaceLayer', $event!)" label="Show Surface" />
          </Gate>
          </template>
          <div class="sep"></div>
          <!-- Tighter permission than the catalog gate, the case CLAUDE.md
               allows: turning comp OFF stays available under `ready` (the safe
               direction), but turning it ON needs `surfaceComp` — every rotary
               parked at zero. Both classes are backend-derived; this only
               chooses which one applies to which direction. -->
          <MachineToggle gate="compToggle" :modelValue="eoffsetEnabled === true"
            :disabled="probing || (eoffsetEnabled !== true && (!can.surfaceComp || !surfaceFull || !mapReady))"
            @update:modelValue="onCompToggle" label="Enable Compensation" />
          <div v-if="compUnanswered" class="statusNote warn row-controls" role="status">
            <span>Compensation does not answer</span>
            <MachineBtn type="compOff" @click="emit('setCompensation', false)">Switch Off</MachineBtn>
          </div>
          <div v-if="surfaceFull && !mapReady && surfacePoints?.length" class="statusNote warn">No complete map — scan first</div>
          <div v-if="eoffsetEnabled === true && rotaryTilted" class="statusNote warn" role="alert">
            Compensation active with a rotary off zero — the Z shim does not
            tilt with the tool and is no longer valid for this orientation.
          </div>
        </div>
      </div>

    </template>

    <template v-if="probeView !== 'surface' || surfaceFull">
    <div class="sep"></div>

    <!-- What the next probe runs with: the shared settings live in Settings ›
         Probing (operator 2026-12-20) -->
    <div class="stack-tight">
      <div class="sub textWithHelp">Probe Values<HelpIcon label="Probe Values">Probe tool, feeds and travel are in Settings › Probing — a probe runs with them as saved there.</HelpIcon></div>
      <div class="sectionLine" :class="{ refused: sectionLine.refused }" :title="sectionLine.text" role="status"
           data-section-line="probe">{{ sectionLine.text }}</div>
    </div>
    <div class="sep"></div>

    <!-- Probe Results (shared across all probe views) -->
    <div class="stack-controls">
      <div class="sub">Probe Results</div>
      <div class="probeResultsGrid">
        <div class="prCell"><span class="label">X-</span><span class="prVal">{{ fmtR("x_minus") }}</span></div>
        <div class="prCell"><span class="label">X+</span><span class="prVal">{{ fmtR("x_plus") }}</span></div>
        <div class="prCell"><span class="label">X Width</span><span class="prVal">{{ fmtR("x_width") }}</span></div>

        <div class="prCell"><span class="label">Y-</span><span class="prVal">{{ fmtR("y_minus") }}</span></div>
        <div class="prCell"><span class="label">Y+</span><span class="prVal">{{ fmtR("y_plus") }}</span></div>
        <div class="prCell"><span class="label">Y Width</span><span class="prVal">{{ fmtR("y_width") }}</span></div>

        <div class="prCell"><span class="label">Z-</span><span class="prVal">{{ fmtR("z_minus") }}</span></div>
        <div class="prCell"><span class="label">Diam</span><span class="prVal">{{ fmtR("diameter") }}</span></div>
        <div class="prCell"><span class="label">X Center</span><span class="prVal">{{ fmtR("x_center") }}</span></div>

        <div class="prCell"><span class="label">Edge Delta</span><span class="prVal">{{ fmtR("edge_delta") }}</span></div>
        <div class="prCell"><span class="label">Edge Angle</span><span class="prVal">{{ fmtR("edge_angle") }}</span></div>
        <div class="prCell"><span class="label">Y Center</span><span class="prVal">{{ fmtR("y_center") }}</span></div>
      </div>
    </div>
    </template>

  </div>

  <!-- Reset confirmation dialog -->
  <!-- The question names its object (N43); Cancel sits outside the action's
       own gate, so the dialog always closes (N42: danger + the old gate). -->
  <DialogFrame v-if="resetAsk" kind="confirm" danger title="Reset probe calibration?" @close="resetAsk = false">
    <div class="dialogBody">Zeroes the probe tip calibration offset; every later probe measurement uses it. This cannot be undone.</div>
    <template #actions>
      <MachineBtn type="dialogCancel" @click="resetAsk = false">Cancel</MachineBtn>
      <!-- The action's own gate, the one its button has (N65): a confirm
           looser than its button (ready / safety) let a Reset through that
           the button would no longer offer. -->
      <Gate gate="probe" class="row-controls">
        <MachineBtn type="dialogDanger" @click="confirmReset">Reset</MachineBtn>
      </Gate>
    </template>
  </DialogFrame>

  </div>
</template>

<style scoped>
.probePanelWrap {
  height: 100%;
}
.probePanel {
  overflow-y: auto;
  flex: 1;
  min-height: 0;
  position: relative;
}

/* Control bar (horizontal, between tabs and grid) */
.controlBar {
  display: flex;
  align-items: center;
  gap: var(--gap-controls);
  padding: var(--gap-controls) 0;
}

.controlBarRight {
  display: flex;
  align-items: center;
  gap: var(--gap-controls);
  margin-left: auto;
}

/* .section — uses stack-controls utility */

/* Fixed-height section so grid + params don't shift when switching tabs
   (operator, D1 live look: the parameters must not jump between the grid
   sub-tabs). `flex: none` — a flex child of the scroller is never shrunk
   below it (the Angle tab's Edge Width row then lay on the separator). The
   layout sweep's overflowing-box / crosses-separator checks hold it. */
.gridSection {
  height: 360px;
  flex: none;
}
/* Touch: the 44 px hint field under the Angle grid needs 367 px (design
   wave D4, operator decision 2026-09-26: 44 px touch controls). */
html.touch-device .gridSection { height: 368px; }

/* Grids (centered). The width comes from the pane (`width: 100%` up to
   286 px), never from the glyphs: Firefox 159 sizes a glyph's percentage-wide
   SVG at zero in the grid's content width, and the shrink-to-fit grid fell
   to its cells' padding — "nur 9 Punkte" (operator 2026-11-02). 286 px is the
   width the glyphs gave it before: three 90 px cells (the 80 px glyph, 4 px
   padding, 1 px border) and two gaps — at the old 294 px cap the cells grew
   2.7 px and the Angle tab ran 2.5–6.5 px past its fixed section. */
.gridWrap {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  /* --gap-controls: neighboring cells launch different probe cycles —
     a mis-tap approaches the workpiece from the wrong side */
  gap: var(--gap-controls);
  width: 100%;
  max-width: 286px;
  margin: 0 auto;
}

.gridWrap.bossGrid {
  grid-template-columns: repeat(3, 1fr);
}

.gridWrap.angleGrid {
  grid-template-columns: repeat(3, 1fr);
}

/* Calibration rows */
/* .calSection — uses stack-tight utility */

/* .calRow — replaced by row-sections utility (same shape) */

.calBtnPair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--gap-tight);
  width: calc(2 * var(--cal-cell) + var(--gap-tight));
  flex-shrink: 0;
}

/* A calibration cell's caption names its piece and where its routine starts
   (machine day F28, P4-4): the global caption class, two lines centred under
   the cell — "Round boss" / "above centre", the words of its name. The pair
   rows carry no heading (the caption names the shape) and the cells are
   84 px: the view stays inside the procedures' shared box (.gridSection
   360 / 368 px — measured: headings with two-line captions under 96 px cells
   ran 39 / 52 px over; with headings two lines would need cells of 70 px). */
.calCaption {
  text-align: center;
}

/* The calibration view (operator 2026-11-23, P5): the sizes stand centred on
   their ROW OF CELLS, not on the cells with their captions ("sonst
   zusammengewürfelt") — the Diameter field on the Round cells, X / Y Width as
   a group on the Rect cells: the field column takes the cell's height and
   centres in it (.calParamPair: two touch fields overhang it). The box grows here
   only (min-height): the calibration offset sits inside it under Calibrate
   On (O-4); the cells keep their place at its top in every procedure. Where
   the pane cannot hold cells and sizes side by side (the narrow pane at
   150 %: 356 CSS px of content in 272 — the box ran out sideways), the sizes
   go under the cells. */
.gridSection.calSection {
  --cal-cell: 84px;
  height: auto;
  min-height: 360px;
  container-type: inline-size;
}
html.touch-device .gridSection.calSection { height: auto; min-height: 368px; }
/* The cells in the first column; the sizes of BOTH rows share the next four
   (label, "?", field, unit) through a subgrid, so Diameter and X / Y Width
   stand in one column whatever their labels' widths. */
.calGrid {
  display: grid;
  grid-template-columns: repeat(5, max-content);
  column-gap: var(--gap-section);
  row-gap: var(--gap-controls);
  align-items: start;
}
.calGrid > .calBtnPair { grid-column: 1; }
.calParamStacked {
  grid-column: 2 / -1;
  display: grid;
  grid-template-columns: subgrid;
  column-gap: var(--gap-tight);
  row-gap: var(--gap-tight);
  height: var(--cal-cell);
  align-content: center;
}
/* Two touch fields (44 px each) are higher than a cell: the pair's own box
   holds them and overhangs the cells' row evenly, so its middle is the cells'. */
.calParamPair {
  --pair-h: max(var(--cal-cell), calc(2 * var(--control-h) + var(--gap-tight)));
  height: var(--pair-h);
  margin-block-start: calc((var(--cal-cell) - var(--pair-h)) / 2);
}
/* Its field keeps the inline field's own start margin (style.css
   `.formField.inline > .inputField`): without it the subgrid's 2 px gap was
   all that stood between the "?" and the field (operator 2026-12-13, the
   audit's help-crowded) — now 6 px, as under every probe grid. */
.calParamStacked > .formField.inline {
  display: grid;
  grid-template-columns: subgrid;
  grid-column: 1 / -1;
  align-items: center;
}
/* the "?" keeps its one gap after the label, whichever label is the longest */
.calParamStacked :deep(.formLabel) { justify-self: end; }
@container (max-width: 380px) {
  .calGrid { grid-template-columns: max-content; }
  .calParamStacked {
    grid-column: 1;
    grid-template-columns: repeat(4, max-content);
    height: auto;
    margin-block-start: 0;
  }
  /* "Calibrate On" over its choices, not broken into two lines beside them */
  .calSection .row-controls { flex-direction: column; align-items: flex-start; }
  /* A two-part line breaks between its parts, never after a dangling "·" */
  .calDot { display: none; }
  .calPart { display: block; }
}




/* Inline params (single horizontal row) */
.inlineParams {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--gap-controls);
  flex-wrap: wrap;
}



/* Calibration layout */


/* The cell's SLOT only (square in its grid column); its interior is the
   catalog's `probeCell` size — a class on a MachineBtn lands on the .btnTip
   wrapper while the cell is dimmed, and interior styling there shrank and
   distorted the cells (design wave D1 live look). */
.gridCell {
  aspect-ratio: 1;
}

.gridCell.probing {
  background: color-mix(in oklab, var(--warn) var(--tint-fill), var(--button-bg));
  border-color: color-mix(in oklab, var(--warn) var(--tint-heavy), var(--border));
}





/* Probe results (PB-style 3×4 grid) */
.probeResultsGrid {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: var(--gap-tight);
}

.prCell {
  display: flex;
  flex-direction: column;
  padding: 4px 6px;
  border-radius: var(--radius-md);
  background: color-mix(in oklab, var(--fg) 5%, var(--bg));   /* the code-box tint, as DebugTab's */
  border: 1px solid var(--border);
}


.prVal {
  font-size: var(--fs-md);
  font-variant-numeric: tabular-nums;
  font-weight: var(--fw-semibold);
}

/* ─── Surface Map ─── */
.compPanel {
  flex-shrink: 0;
  min-width: 140px;
}
.compDot {
  width: 8px;
  height: 8px;
  border-radius: var(--radius-round);
  background: var(--border);
  flex-shrink: 0;
}
.compDot.on {
  background: var(--ok);
  box-shadow: 0 0 6px var(--ok);
}
.surface3d {
  flex: 1;
  min-width: 0;
  height: 350px;
  border-radius: var(--radius-lg);
  overflow: hidden;
  touch-action: none;
  position: relative;
}


/* Surface-map error notice inside the 3D box: layout only. */
.surfaceError {
  align-items: flex-start;
}
</style>
