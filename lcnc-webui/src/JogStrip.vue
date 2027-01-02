<script setup lang="ts">
import { usePermissionReasons } from "./permissions";
import { computed, inject, ref, watch, nextTick, onMounted, onUnmounted, type Ref, type Component } from "vue";
import { send } from "./lcncWs";
import { usePermissions } from "./permissions";
import { INPUT_DEFS } from "./machineControls";
import { registerJog, activeJogKeys, forceStopAllJogs, forceStopJog, jogKeyFor } from "./useJogPointers";
import { endGesture, type JogGesture } from "./jogGesture";
import { beginLease, endAllLeases, endLease, sendLeased } from "./jogLease";
import { showBtnHint } from "./btnHint";
import { useAxes } from "./useAxes";
import MachineBtn from "./MachineBtn.vue";
import MachineSelect from "./MachineSelect.vue";
import ChoiceGroup from "./ChoiceGroup.vue";
import type { ChoiceOption } from "./choiceGroup";
import HelpIcon from "./HelpIcon.vue";
import { TASK_MODE_MANUAL, TASK_MODE_AUTO, TASK_MODE_MDI } from "./lcnc";
import { jointJogActive, jogAxisJoint, jogDirectionRefusal, turnRefusal, jogDiagonalRefusalSl, jointJogHelp, jointJogNote, isMoveOffDirection,
  type JointJog, type LimitStateEntry, type MoveOffState } from "./jointJog";
import {
  ArrowUp, ArrowDown, ArrowLeft, ArrowRight,
  ArrowUpLeft, ArrowUpRight, ArrowDownLeft, ArrowDownRight,
  Square,
} from "lucide-vue-next";


const props = defineProps<{
  /** Whether the strip layout shows this section. A prop, never a `v-show` on
   *  the component: Vue re-renders a component with a directive on every
   *  update of its parent, unchanged props or not (order 12, 2026-12-29). */
  shown: boolean;
  /** Send a task-mode / kinematics-frame choice; its req_id (fire()) — the
   *  group correlates the reply with its option (Codex R25 OP-I04). */
  modeAct: (mode: number, again: boolean) => string | null;
  frameAct: (type: number) => string | null;
  axes: string[];
  /** The jog speeds the pad jogs with (units / s) — set in Speeds. */
  jogVel: number;
  angularJogVel: number;
  linearUnit: string;
  jogIncrement: number;
  iniIncrements: number[] | null;
  jogDisabled: boolean;
  taskMode: number;
  /** Task holds an error (status.controller_error); null: not read. */
  controllerError: boolean | null;
  /** Jogging before homing (package E, BG-07): viewer_init's declaration and
   *  whether every joint is homed — before homing a closed axis is dimmed
   *  with its reason and the head states the joint jog and its cap. */
  jointJog?: JointJog | null;
  homed?: boolean;
  /** SL: the soft-limit states ([] none, null unknown) and the move-off record */
  limitState?: LimitStateEntry[] | null;
  moveOff?: MoveOffState | null;
  /** why no rotary axis turns, in the gateway's words; null: nothing stands against it */
  tiltRefusal?: string | null;
  // Jog-frame selector (switchable-kins machines only; industry convention
  // — Heidenhain 3D-ROT manual setting, Siemens WCS/MCS softkey — is an
  // EXPLICIT operator choice of jog frame, prominently indicated).
  // null kinsType = machine can't switch: selector hidden entirely.
  // kinsType is the RAW switchkins pin; kinsMode is the FRAME it means on
  // this kins family (App.kinsMode) — the radios show and emit frames,
  // because the raw numbers differ per family (R-01).
  kinsType?: number | null;
  kinsMode?: number | null;
  // The TWP remap stack exists on this machine (App twpCapable, twin of the
  // gateway's _twp_capable): only then is Plane a frame at all. A TCP
  // trunnion is switchable (Machine/TCP) without any plane (TWP-08b).
  twpCapable?: boolean;
  twpDefined?: boolean | null;
  // Head solve stale (table moved since the last orient): the Plane frame's
  // Z is then NOT the face normal — say so where the operator picks it.
  twpStale?: boolean;
  // A head solve exists this session (G53.x / Orient ran): the Plane frame
  // is only OFFERED then — a bare M430 before any orient jogs on whatever
  // frame the kins pins last held (the stale-pin trap).
  twpOriented?: boolean;
  /** Display-only known upright state; never changes the Plane radio gate. */
  twpHeadUpright?: boolean;
  twpUprightUnread?: boolean;
  /** Positive live TELEOP + active Plane frame; display only. */
  twpJogPlane?: boolean;
}>();

const emit = defineEmits<{
  (e: "update:jogIncrement", v: number): void;
  /** Another jog page is shown: a jog still running stops, as on a tab. */
  (e: "navigate"): void;
}>();

const can = usePermissions();
// Plane radio title (U-06): the gate's own reason while it is closed —
// the same sentence the gateway would deny set_kins_mode with — else the
// frame's description; a tap on the disabled radio's label puts the reason
// in the message center (touch has no hover).
const reasons = usePermissionReasons();
const planeTitle = computed(() => {
  if (!can.value.planeFrame && reasons.value.planeFrame) return reasons.value.planeFrame;
  if (!props.twpOriented) {
    return props.twpDefined
      ? "Head not aligned with the plane — press Orient"
      : "No plane defined — Capture one or run G68.2";
  }
  // Enabled: a short hover name — the frames are explained ONCE, in the
  // Kinematics Frame help (design wave D1, UI-N33); the stale case keeps
  // its one-line warning.
  return props.twpStale
    ? "Plane is stale — the table moved since the last orient: press Orient"
    : "TOOL kinematics — jog in the tilted work plane";
});
// ─── Choice groups (operator point P7, Codex R21–R24) ──────────
// Mode, frame and step used to be vertical radio lists — 18 px rows on the
// desktop (below WCAG 2.5.8's 24 px) in two columns. Now connected rows:
// task mode and kinematics frame send machine commands — radios in a
// toolbar, MANUAL activation, the checked option the confirmed state; the
// step increment is local — a plain radio group (the arrows choose).
const modeOptions = computed<ChoiceOption<number>[]>(() => [
  // Manual ends a controller error, from every mode: amber while it stands,
  // and to be chosen once more in Manual itself (3b-2 A)
  { value: TASK_MODE_MANUAL, label: "Manual", gate: "modeManual",
    attention: props.controllerError === true, again: props.controllerError,
    title: props.controllerError === true ? "Clears the controller error" : undefined },
  { value: TASK_MODE_MDI, label: "MDI", gate: "modeCoord" },
  { value: TASK_MODE_AUTO, label: "Auto", gate: "modeCoord" },
]);
const frameOptions = computed<ChoiceOption<number>[]>(() => [
  { value: 0, label: "Machine", gate: "jogFrame", title: "Identity kinematics — jog along machine axes" },
  { value: 1, label: "TCP", gate: "jogFrame", title: "TCP kinematics — jog in the work frame" },
  ...(props.twpCapable ? [{ value: 2, label: "Plane", gate: "planeFrame" as const, title: planeTitle.value }] : []),
]);
// The plane's state has a RESERVED line under the frame (never a longer
// option label that moves the row): stale, not aligned, none defined.
const planeNote = computed(() => {
  if (!props.twpCapable) return "";
  if (props.twpHeadUpright) return "Plane · head upright";
  if (props.twpUprightUnread) return "Plane · G54 not read";
  if (props.twpStale) return "Plane stale — press Orient";
  if (!props.twpOriented) return props.twpDefined ? "Plane: head not aligned — Orient" : "Plane: none defined";
  return props.twpJogPlane ? "XYZ follow the plane" : "";
});

const isDisabled = computed(() => !can.value[INPUT_DEFS.jogWheel.gate] || props.jogDisabled);

const isPortrait = inject<Ref<boolean>>("isPortrait", ref(false));

// ─── Axis groups from the shared source (WS-D) ─────────────
// X/Y/Z indices are resolved BY LETTER: the old code hardcoded X=0/Y=1 in
// the pad and Z=2 in the Z column, which jogs the wrong joint on any
// machine whose axes aren't XYZ-first (e.g. lathe ["X","Z"]).
const { abc: abcAxes, uvw: uvwAxes, find: findAxis } = useAxes(computed(() => props.axes));
const xAxis = computed(() => findAxis("X"));
const yAxis = computed(() => findAxis("Y"));
const zAxis = computed(() => findAxis("Z"));
const hasXyPad = computed(() => xAxis.value != null && yAxis.value != null);

const incrementOptions = computed<{ label: string; value: number }[]>(() => {
  if (props.iniIncrements && props.iniIncrements.length > 0) {
    return [
      { label: "Cont", value: 0 },
      ...props.iniIncrements.map(v => ({ label: String(v), value: v })),
    ];
  }
  if (props.linearUnit === "in") {
    return [
      { label: "Cont", value: 0 },
      { label: ".0001", value: 0.0001 },
      { label: ".001", value: 0.001 },
      { label: ".01", value: 0.01 },
      { label: ".1", value: 0.1 },
    ];
  }
  return [
    { label: "Cont", value: 0 },
    { label: ".001", value: 0.001 },
    { label: ".01", value: 0.01 },
    { label: ".1", value: 0.1 },
    { label: "1", value: 1.0 },
  ];
});

// The step increment is a DIRECT choice with at most STEP_ROW_MAX options
// (Codex R22 OP22-04, R25 answer 3), in the fewest rows that fit: one row,
// else two (a grid), else a labelled select (six long values are 404 px).
// The width is what the column's other groups (mode, frame) take — so the
// strip never grows past its budget, by construction — in portrait the
// column's; two rows must also fit the column's height (landscape: the
// strip's 264 px). The measures are invisible, inert sizers that are always
// there — the choice cannot flip-flop with its own size; it re-measures on
// its labels, the loaded font and the column's size.
const STEP_ROW_MAX = 6;
const stepOptions = computed<ChoiceOption<number>[]>(() =>
  incrementOptions.value.map(o => ({ value: o.value, label: o.label, gate: "jogIncrement" as const })));
const stepGridCols = computed(() => Math.ceil(stepOptions.value.length / 2));
const stepSizer = ref<HTMLElement | null>(null);
const stepGridSizer = ref<HTMLElement | null>(null);
const stepBlock = ref<HTMLElement | null>(null);
const choiceCol = ref<HTMLElement | null>(null);
type StepLayout = "row" | "grid" | "select";
const stepLayout = ref<StepLayout>("select");
// A display change never re-reads an activation in progress (Codex R25
// OP-I01): while a pointer or Enter/Space is down in the step block, a
// change waits for its release. The FOCUS the block held survives every
// change of its DOM — the layout, the option set, the selection (R26: a new
// INI list without the focused option removed its button in the same
// layout): owned from a focusin until the focus moves elsewhere or a pointer
// goes down outside, and put back on the step's control in the post flush
// of the change — the same task as the removal, no key can reach the window
// (and jog) between.
let stepHeld = false, stepDeferred = false, stepOwnsFocus = false;
function measureStep() {
  const row = stepSizer.value, grid = stepGridSizer.value, col = choiceCol.value;
  if (!row || !grid || !col) return;
  const others = [...col.querySelectorAll<HTMLElement>(".choiceBlock:not(.stepBlock) .choiceRow")].map(r => r.offsetWidth);
  const width = isPortrait.value ? col.clientWidth : Math.max(0, ...others);
  let next: StepLayout = "select";
  if (stepOptions.value.length <= STEP_ROW_MAX) {
    if (row.offsetWidth <= width) next = "row";
    else if (grid.offsetWidth <= width && (isPortrait.value || stepGridFitsHeight(col, grid.offsetHeight))) next = "grid";
  }
  if (next === stepLayout.value) return;
  if (stepHeld) { stepDeferred = true; return; }
  stepLayout.value = next;   // row ↔ grid is one group; the focus rule below covers the rest
}
/** Two rows fit the column: its content grows by the grid's extra height. */
function stepGridFitsHeight(col: HTMLElement, gridH: number): boolean {
  const kids = [...col.children] as HTMLElement[];
  const first = kids[0], last = kids[kids.length - 1];
  const control = stepBlock.value?.querySelector<HTMLElement>(".choiceGroup, select");
  if (!first || !last || !control) return false;
  const content = last.offsetTop + last.offsetHeight - first.offsetTop;
  return content + gridH - control.offsetHeight <= col.clientHeight + 0.5;
}
function onStepFocusin() { stepOwnsFocus = true; }
function onStepFocusout(e: FocusEvent) {
  const to = e.relatedTarget as Node | null;
  if (to && !stepBlock.value?.contains(to)) stepOwnsFocus = false;   // moved on (Tab, a dialog)
}
function onDocPointerdown(e: PointerEvent) {
  if (!stepBlock.value?.contains(e.target as Node)) stepOwnsFocus = false;
}
watch([stepOptions, stepLayout, () => props.jogIncrement], () => {
  if (stepOwnsFocus && !stepBlock.value?.contains(document.activeElement)) focusStep();
}, { flush: "post" });
// A step the INI no longer offers is not kept invisibly (Codex R26
// OP-I01): the selection falls back LOCALLY to the largest offered step not
// above it — Cont (hold to move) when none is — never a bigger step, and no
// machine command.
watch(incrementOptions, opts => {
  const values = opts.map(o => o.value);
  if (values.includes(props.jogIncrement)) return;
  emit("update:jogIncrement", Math.max(0, ...values.filter(v => v <= props.jogIncrement)));
}, { immediate: true });
/** The step's control takes the focus back — the checked option (the
 *  group's stop) or the select; if it cannot (a closed gate), the block
 *  holds it — never the document body, where an arrow key jogs. */
function focusStep() {
  const blk = stepBlock.value;
  if (!blk) return;
  blk.querySelector<HTMLElement>('select, [role="radio"][tabindex="0"]')?.focus();
  if (!blk.contains(document.activeElement)) blk.focus();
}
const STEP_NAV = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"]);
function onStepKeydown(e: KeyboardEvent) {
  if (e.key === " " || e.key === "Enter") stepHeld = true;
  // The block itself holding focus (the fallback above): a navigation key
  // stays local — the shortcut map returns on defaultPrevented.
  if (e.target === e.currentTarget && STEP_NAV.has(e.key)) e.preventDefault();
}
function holdStep() { stepHeld = true; }
function releaseStep() {
  if (!stepHeld) return;
  stepHeld = false;
  if (stepDeferred) { stepDeferred = false; measureStep(); }
}
let stepRo: ResizeObserver | null = null;
onMounted(() => {
  measureStep();
  void document.fonts?.ready.then(measureStep);
  stepRo = new ResizeObserver(measureStep);
  if (choiceCol.value) stepRo.observe(choiceCol.value);
  if (stepSizer.value) stepRo.observe(stepSizer.value);
  if (stepGridSizer.value) stepRo.observe(stepGridSizer.value);
  window.addEventListener("pointerup", releaseStep, true);
  window.addEventListener("pointercancel", releaseStep, true);
  window.addEventListener("keyup", releaseStep, true);
  window.addEventListener("blur", releaseStep);
  document.addEventListener("pointerdown", onDocPointerdown, true);
});
onUnmounted(() => {
  stepRo?.disconnect();
  window.removeEventListener("pointerup", releaseStep, true);
  window.removeEventListener("pointercancel", releaseStep, true);
  window.removeEventListener("keyup", releaseStep, true);
  window.removeEventListener("blur", releaseStep);
  document.removeEventListener("pointerdown", onDocPointerdown, true);
});
watch([stepOptions, isPortrait, () => props.kinsType, () => props.twpCapable], () => nextTick(measureStep));

// ─── Pages (operator 2026-12-20 / 26) ───────────────────────
// One page per axis GROUP the machine has: X Y Z, the rotary axes, U V W —
// at most six buttons and Stop on each, and never degrees beside
// millimetres. A machine with X Y Z alone has none. Keyboard and gamepad
// jog every axis, whichever page is shown. All pages lie in ONE place (the
// CSS: one grid cell, the hidden ones keep their size), so turning one
// moves nothing. A machine without the X/Y pad keeps its axes side by side.
type JogPage = "xyz" | "abc" | "uvw";
const extraGroups = computed(() => ([["abc", abcAxes.value], ["uvw", uvwAxes.value]] as const).filter(g => g[1].length > 0));
const paged = computed(() => hasXyPad.value && extraGroups.value.length > 0);
const chosenPage = ref<JogPage>("xyz");
const page = computed<JogPage>(() => (paged.value && extraGroups.value.some(g => g[0] === chosenPage.value) ? chosenPage.value : "xyz"));
const pageOptions = computed<ChoiceOption<JogPage>[]>(() => [
  { value: "xyz", label: zAxis.value ? "X Y Z" : "X Y", gate: "jogPage" },
  ...extraGroups.value.map(([value, axes]) => ({ value, label: axes.map(a => a.letter).join(" "), gate: "jogPage" as const })),
]);
// The pages' choice makes the head a control's height: the blocks beside the
// buttons give that back, or the step's two rows no longer fit (touch, landscape).
const blockGap = computed(() => (paged.value ? "stack-micro" : "stack-tight"));
// A page that changes stops a running jog, turned by hand or gone with its
// group (another machine; Codex R838 MT-I344) — and a group that went is no
// longer chosen: were it to come back, X Y Z stays.
watch(page, now => { chosenPage.value = now; emit("navigate"); });
function turnPage(v: JogPage) { chosenPage.value = v; }
const pagesRef = ref<HTMLElement>();

// ─── XY grid square sizing (aspect-ratio unreliable in flex) ──
// Measures the PARENT row (.jogBtns) and applies the same value to both
// wrap dimensions. Observing the parent keeps the loop sound: the wrap's
// inline size can never feed back into the measurement, and a stale or
// dropped RO tick (Firefox defers notifications under same-frame layout
// shifts) still yields a square pad — a size error stays a size error
// instead of becoming uneven gaps / Z-column misalignment.
const jogBtnsRef = ref<HTMLElement>();
const xySize = ref(0);

const ro = new ResizeObserver(entries => {
  if (isPortrait.value) return; // CSS aspect-ratio handles square sizing in portrait
  for (const e of entries) xySize.value = e.contentRect.height;
});
onMounted(() => { if (jogBtnsRef.value) ro.observe(jogBtnsRef.value); });
onUnmounted(() => ro.disconnect());

// Reset inline size when switching to portrait so CSS aspect-ratio takes over
watch(isPortrait, (p) => { if (p) xySize.value = 0; });

// ─── Jog logic (press-and-hold) ─────────────────────────────
interface JogDef {
  label: string;
  shortLabel: string;
  dir_class: string;
  icon: Component;
  axis: number;
  dir: 1 | -1;
  axis2?: number;
  dir2?: 1 | -1;
}

const xyBtns = computed<JogDef[]>(() => {
  const xi = xAxis.value?.index ?? -1;
  const yi = yAxis.value?.index ?? -1;
  return [
    { label: "X-Y+", shortLabel: "",     icon: ArrowUpLeft,    axis: xi, dir: -1, axis2: yi, dir2: 1, dir_class: "" },
    { label: "Y+",   shortLabel: "Y+",   icon: ArrowUp,        axis: yi, dir: 1, dir_class: "jogV" },
    { label: "X+Y+", shortLabel: "",     icon: ArrowUpRight,   axis: xi, dir: 1, axis2: yi, dir2: 1, dir_class: "" },
    { label: "X-",   shortLabel: "X-",   icon: ArrowLeft,      axis: xi, dir: -1, dir_class: "jogH" },
    { label: "Jog Stop", shortLabel: "Stop", icon: Square,      axis: -1, dir: 1, dir_class: "" },
    { label: "X+",   shortLabel: "X+",   icon: ArrowRight,     axis: xi, dir: 1, dir_class: "jogH" },
    { label: "X-Y-", shortLabel: "",     icon: ArrowDownLeft,  axis: xi, dir: -1, axis2: yi, dir2: -1, dir_class: "" },
    { label: "Y-",   shortLabel: "Y-",   icon: ArrowDown,      axis: yi, dir: -1, dir_class: "jogV" },
    { label: "X+Y-", shortLabel: "",     icon: ArrowDownRight, axis: xi, dir: 1, axis2: yi, dir2: -1, dir_class: "" },
  ];
});

// Before homing (package E): an axis the machine closes (a gantry letter) is
// dimmed with its reason; the buttons keep their axis letters and mark the
// joint they move in their corner (package F, operator 2026-10-28 — in the
// label, "J2·Z+" widened the Z and rotary buttons; AXIS and gmoccapy name
// the joints by number too).
const jointOn = computed(() => jointJogActive(props.jointJog, !!props.homed));
// A diagonal moves two joints at once — closed before homing (package F);
// every direction button jogs in amber then (the warn variant — red stays
// the stops').
function padRefusal(btn: JogDef): string | undefined {
  if (btn.axis >= 0 && activeJogKeys.has(btn.label)) return undefined;   // held: see heldAxisRefusal
  return axisRefusal(btn.axis, btn.dir)
    ?? (btn.axis2 != null && btn.dir2 != null ? axisRefusal(btn.axis2, btn.dir2) : undefined)
    ?? (btn.axis2 != null
      ? jogDiagonalRefusalSl(props.jointJog, !!props.homed, props.limitState, props.moveOff) ?? undefined
      : undefined);
}
const jogVariant = computed(() => (jointOn.value ? "warn" as const : undefined));
// The move-off's one admitted direction jogs in amber too (M6): the button
// that moves the axis back inside its limits while a soft-limit state stands
function dirVariant(axis: number, sign: number): "warn" | undefined {
  return jointOn.value || isMoveOffDirection(props.limitState, axis, sign) ? "warn" : undefined;
}
function jointMark(index: number | undefined): number | null {
  return index == null || index < 0 ? null : jogAxisJoint(props.jointJog, !!props.homed, index);
}
// The mark is for sight (aria-hidden); assistive technology hears the joint
// as the button's description (Codex R222 BG-37) — the name stays the axis.
function jointDescription(index: number | undefined, index2?: number): string | undefined {
  const j = index2 == null ? jointMark(index) : null;
  return j == null ? undefined : `Joint ${j}`;
}
// The diagonals show an arrow only: their accessible name says the move
// ("Jog X+ Y+"; Codex R219 note, leftovers package) — the straight buttons
// are named by their own text.
function jogName(btn: JogDef): string {
  return `Jog ${btn.label.replace(/([+-])(?=[A-Z])/, "$1 ")}`;
}
// ONE rule per button, its direction included (before homing package E's
// axis rule, homed the soft-limit rule — SL plan v1–v5)
function axisRefusal(index: number | undefined, dir: number): string | undefined {
  if (index == null || index < 0) return undefined;
  return jogDirectionRefusal(props.jointJog, !!props.homed, props.limitState, props.moveOff, index, dir)
    ?? turnRefusal(props.axes, index, props.tiltRefusal) ?? undefined;
}
// A HELD button stays live for its whole press (Codex R545 MT-I75): a
// refusal published during the press (the move-off record the press itself
// started) would disable it — a disabled <button> swallows pointer events and
// MachineBtn moves it into its .btnTip wrapper — so the press's captured
// pointermove (the slide-off stop) never arrived. The press starts nothing
// new (the start returns while its key is held); the refusal shows from its
// release on.
function heldAxisRefusal(index: number | undefined, dir: number): string | undefined {
  if (index != null && index >= 0 && activeJogKeys.has(`${props.axes[index]}${dir > 0 ? "+" : "-"}`)) return undefined;
  return axisRefusal(index, dir);
}
// The focus of a jog key or of the pages' choice stays in this block when the
// element goes: closed (the gate, a limit), hidden with its page, or removed
// with its group (Codex R838 MT-I343). On the document's body an arrow jogs.
const keysClosed = computed(() => [can.value.jog, ...xyBtns.value.map(padRefusal),
  ...props.axes.flatMap((_, i) => [heldAxisRefusal(i, 1), heldAxisRefusal(i, -1)])].join("|"));
watch([page, pageOptions, keysClosed], () => {
  const strip = pagesRef.value?.closest(".stripSection"), was = document.activeElement;
  if (!strip || !was?.closest(".jogPages, .pageChoice") || !strip.contains(was)) return;
  void nextTick(() => {
    if (was.isConnected && !was.matches(":disabled") && !was.closest(".pageOff")) return;   // still there
    const now = document.activeElement;
    if (now && now !== document.body && now !== was) return;                                 // moved on
    const choice = strip.querySelector<HTMLElement>('.pageChoice [role="radio"][tabindex="0"]');
    // without pages the step's block, not its option: arrows still coming choose no step
    (choice ?? stepBlock.value)?.focus();
  });
}, { flush: "pre" });
function stopAllJog() {
  forceStopAllJogs();
  // An explicit stop ends EVERY lease of this page (P1b): a key or a stick
  // still held is spent until its own release — it cannot reopen as a change
  endAllLeases();
  // Belt-and-suspenders: stop all axes at backend level
  for (let i = 0; i < props.axes.length; i++) {
    send({ cmd: "jog_stop", axis: i });
  }
}

// A gesture's stop is decided at its START (button gates BG-06): the step
// selected then and the axes pressed — a step changed mid-hold must not
// leave a continuous jog without its jog_stop.
function stopFnFor(gesture: JogGesture): () => void {
  return () => {
    const c = endGesture(gesture);
    if (c) send(c);
  };
}

// A continuous jog names its pointer's lease (P1b, jogLease.ts): the release
// ends it; when the lease ends from outside (expired — the page hung —,
// refused, the connection) the pointer's jog is over and SPENT: only a new
// press starts again. The reason shows at the button (an explicit stop of
// every jog says nothing — the operator pressed it).
function beginPointerLease(pointerId: number, key: string, el: Element): number {
  return beginLease(c => send(c), (why, text) => {
    // the registry entry and the capture — this pointer's, on this button;
    // the gesture's own end is a no-op now (the lease is no longer live)
    if (jogKeyFor(pointerId) === key) forceStopJog(pointerId);
    if (why !== "stopped" && text) showBtnHint(el, text);
  });
}

// The centre Stop acts on its RELEASE like every click control (operator
// decision P1a, machine day 2026-11-21 — only the E-Stop acts on the press;
// Codex R420 MT-I06): a tap or a long press on the panel (releaseClick.ts
// gives the click the browser withholds), Enter / Space as a native button
// (Codex R213 BG-29: the keyboard stops like the pointer). A held key's
// repeats do nothing. A direction button has no keyboard jog; the directions
// own their presses.
function onPadClick(btn: JogDef) {
  if (btn.axis < 0) stopAllJog();
}
function onJogKey(btn: JogDef, e: KeyboardEvent) {
  if (btn.axis < 0) onStopKey(e);
}
function onStopKey(e: KeyboardEvent) {
  if ((e.key === "Enter" || e.key === " ") && e.repeat) e.preventDefault();
}

function startJog(btn: JogDef, e: PointerEvent) {
  // The centre Stop acts on its click (onPadClick), never the jog gate's
  // (button gates BG-01 / BG-08 — a closed start never closes its stop).
  if (btn.axis < 0) return;
  if (isDisabled.value) return;
  if (activeJogKeys.has(btn.label)) return;

  const el = e.currentTarget as Element;
  // safe-silent: pointer capture is a best-effort UX aid; throws if the pointer is already gone
  try { el?.setPointerCapture?.(e.pointerId); } catch {}

  const isDiag = btn.axis2 != null && btn.dir2 != null;
  const v = isDiag ? props.jogVel * 0.7071 : props.jogVel;
  let lease: number | undefined;

  if (props.jogIncrement > 0) {
    const dist = isDiag ? props.jogIncrement * 0.7071 : props.jogIncrement;
    if (isDiag) {
      send({ cmd: "jog_incr_multi", axes: [
        { axis: btn.axis, vel: v * btn.dir, distance: dist * btn.dir },
        { axis: btn.axis2!, vel: v * btn.dir2!, distance: dist * btn.dir2! },
      ]});
    } else {
      send({ cmd: "jog_incr", axis: btn.axis, vel: v * btn.dir, distance: props.jogIncrement * btn.dir });
    }
  } else {
    lease = beginPointerLease(e.pointerId, btn.label, el);
    sendLeased(isDiag
      ? { cmd: "jog_cont_multi", lease, axes: [
        { axis: btn.axis, vel: v * btn.dir },
        { axis: btn.axis2!, vel: v * btn.dir2! },
      ]}
      : { cmd: "jog_cont", axis: btn.axis, vel: v * btn.dir, lease }, send);
  }

  registerJog(e.pointerId, btn.label, stopFnFor({
    axes: isDiag ? [btn.axis, btn.axis2!] : [btn.axis],
    cont: !(props.jogIncrement > 0),
    end: lease === undefined ? undefined : () => endLease(lease!),
  }), el);
}

function stopJog(btn: JogDef, e: PointerEvent) {
  // Ownership guard, not a key-set guard: only the pointer that started
  // this jog may stop it — a second finger tapping the held button must
  // not send jog_stop for a jog it doesn't own (registry desync).
  if (jogKeyFor(e.pointerId) !== btn.label) return;
  // The stop the gesture registered at its start; releases the capture.
  forceStopJog(e.pointerId);
}

/**
 * Slide-off deadman: stop the jog when the pressing finger/cursor leaves
 * the button. @pointerleave cannot do this — pointer capture retargets
 * events to the captured button, so leave never fires mid-hold — hence
 * an explicit bounds test on the captured pointermove stream. A small
 * slack margin keeps edge jitter from dropping the jog.
 */
const SLIDE_OFF_SLACK = 8; // px
function slideOffCheck(e: PointerEvent) {
  if (jogKeyFor(e.pointerId) === undefined) return;
  const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
  if (
    e.clientX < r.left - SLIDE_OFF_SLACK || e.clientX > r.right + SLIDE_OFF_SLACK ||
    e.clientY < r.top - SLIDE_OFF_SLACK || e.clientY > r.bottom + SLIDE_OFF_SLACK
  ) {
    forceStopJog(e.pointerId);
  }
}

// ─── Generic single-axis jog (Z, A, B, C, U, V, W) ─────────
function startAxisJog(axisIndex: number, dir: 1 | -1, vel: number, e: PointerEvent) {
  const letter = props.axes[axisIndex]!;
  const key = `${letter}${dir > 0 ? "+" : "-"}`;
  if (isDisabled.value || activeJogKeys.has(key)) return;

  const el = e.currentTarget as Element;
  // safe-silent: pointer capture is a best-effort UX aid; throws if the pointer is already gone
  try { el?.setPointerCapture?.(e.pointerId); } catch {}

  let lease: number | undefined;
  if (props.jogIncrement > 0) {
    send({ cmd: "jog_incr", axis: axisIndex, vel: vel * dir, distance: props.jogIncrement * dir });
  } else {
    lease = beginPointerLease(e.pointerId, key, el);
    sendLeased({ cmd: "jog_cont", axis: axisIndex, vel: vel * dir, lease }, send);
  }

  registerJog(e.pointerId, key, stopFnFor({ axes: [axisIndex], cont: !(props.jogIncrement > 0),
    end: lease === undefined ? undefined : () => endLease(lease!) }), el);
}

function stopAxisJog(axisIndex: number, dir: 1 | -1, e: PointerEvent) {
  const letter = props.axes[axisIndex]!;
  const key = `${letter}${dir > 0 ? "+" : "-"}`;
  // Ownership guard — see stopJog.
  if (jogKeyFor(e.pointerId) !== key) return;
  forceStopJog(e.pointerId);
}
</script>

<template>
  <div v-show="shown" class="stripSection">
    <!-- Before homing (package E) the head states the joint jog and its cap
         in ITS OWN LINE: never a second one (it moved the buttons in the
         narrow portrait strip) — cut with an ellipsis, the whole in the title. -->
    <div class="sub row-tight jogHead">Jog<span v-if="jointOn" class="jogNote text-warn" :title="jointJogNote(jointJog)">· {{ jointJogNote(jointJog) }}</span><HelpIcon v-if="jointOn" label="Jogging before homing">{{ jointJogHelp(jointJog) }}</HelpIcon>
      <ChoiceGroup v-if="paged" class="pageChoice" label="Jog axes" activation="auto" :options="pageOptions" :modelValue="page" @choose="turnPage" /></div>
    <div class="jogContent row-sections">
      <div ref="pagesRef" class="jogPages" :class="paged ? 'paged' : 'row-sections'">
      <div ref="jogBtnsRef" class="jogBtns row-sections" :class="{ pageOff: page !== 'xyz' }">
        <div v-if="hasXyPad" class="xyWrap" :style="xySize ? { width: xySize + 'px', height: xySize + 'px' } : undefined">
          <div class="xyGrid">
            <MachineBtn
              v-for="btn in xyBtns"
              :key="btn.label"
              :type="btn.axis < 0 ? 'jogStop' : 'jog'"
              :disabled="!!padRefusal(btn)"
              :reason="padRefusal(btn)"
              :aria-description="jointDescription(btn.axis, btn.axis2)"
              :aria-label="btn.shortLabel ? undefined : jogName(btn)"
              class="jogBtn"
              :data-press-owned="btn.axis < 0 ? undefined : ''"
              :variant="btn.axis < 0 ? 'danger' : btn.axis2 == null ? dirVariant(btn.axis, btn.dir) : jogVariant"
              :active="activeJogKeys.has(btn.label)"
              @pointerdown.prevent="startJog(btn, $event)"
              @pointerup.prevent="stopJog(btn, $event)"
              @pointercancel.prevent="stopJog(btn, $event)"
              @pointerleave.prevent="stopJog(btn, $event)"
              @pointermove="slideOffCheck"
              @keydown="onJogKey(btn, $event)"
              @click="onPadClick(btn)"
              @contextmenu.prevent
            ><span v-if="btn.axis2 == null && jointMark(btn.axis) != null" class="cornerLabel" aria-hidden="true">J{{ jointMark(btn.axis) }}</span><div :class="['jogInner', btn.dir_class]"><component :is="btn.icon" class="jogIcon" /><span v-if="btn.shortLabel" class="jogLabel">{{ btn.shortLabel }}</span></div></MachineBtn>
          </div>
        </div>

        <div v-if="zAxis" class="axisCol zCol" :class="{ zOnly: hasXyPad }">
          <MachineBtn
            type="jog"
            :disabled="!!heldAxisRefusal(zAxis.index, 1)"
            :reason="heldAxisRefusal(zAxis.index, 1)"
            :aria-description="jointDescription(zAxis.index)"
            :variant="dirVariant(zAxis.index, 1)"
            class="jogBtn"
            data-press-owned
            :active="activeJogKeys.has('Z+')"
            @pointerdown.prevent="startAxisJog(zAxis.index, 1, jogVel, $event)"
            @pointerup.prevent="stopAxisJog(zAxis.index, 1, $event)"
            @pointercancel.prevent="stopAxisJog(zAxis.index, 1, $event)"
            @pointerleave.prevent="stopAxisJog(zAxis.index, 1, $event)"
            @pointermove="slideOffCheck"
            @contextmenu.prevent
          ><span v-if="jointMark(zAxis.index) != null" class="cornerLabel" aria-hidden="true">J{{ jointMark(zAxis.index) }}</span><div class="jogInner jogZUp"><ArrowUp class="jogIcon" /><span class="jogLabel">Z+</span></div></MachineBtn>
          <MachineBtn
            type="jog"
            :disabled="!!heldAxisRefusal(zAxis.index, -1)"
            :reason="heldAxisRefusal(zAxis.index, -1)"
            :aria-description="jointDescription(zAxis.index)"
            :variant="dirVariant(zAxis.index, -1)"
            class="jogBtn"
            data-press-owned
            :active="activeJogKeys.has('Z-')"
            @pointerdown.prevent="startAxisJog(zAxis.index, -1, jogVel, $event)"
            @pointerup.prevent="stopAxisJog(zAxis.index, -1, $event)"
            @pointercancel.prevent="stopAxisJog(zAxis.index, -1, $event)"
            @pointerleave.prevent="stopAxisJog(zAxis.index, -1, $event)"
            @pointermove="slideOffCheck"
            @contextmenu.prevent
          ><span v-if="jointMark(zAxis.index) != null" class="cornerLabel" aria-hidden="true">J{{ jointMark(zAxis.index) }}</span><div class="jogInner jogZDown"><ArrowDown class="jogIcon" /><span class="jogLabel">Z-</span></div></MachineBtn>
        </div>
      </div>
      <!-- the other groups: rotary axes with the angular speed, U V W with the linear one -->
      <div v-for="[group, axes] in extraGroups" :key="group" class="jogBtns axisCluster" :class="{ pageOff: paged && page !== group }" :style="{ '--axes': axes.length }">
          <div v-for="ra in axes" :key="ra.letter" class="axisCol">
            <MachineBtn
              type="jog"
              :disabled="!!heldAxisRefusal(ra.index, 1)"
              :reason="heldAxisRefusal(ra.index, 1)"
              :aria-description="jointDescription(ra.index)"
              :variant="dirVariant(ra.index, 1)"
              class="jogBtn"
              data-press-owned
              :active="activeJogKeys.has(ra.letter + '+')"
              @pointerdown.prevent="startAxisJog(ra.index, 1, ra.kind === 'rotary' ? angularJogVel : jogVel, $event)"
              @pointerup.prevent="stopAxisJog(ra.index, 1, $event)"
              @pointercancel.prevent="stopAxisJog(ra.index, 1, $event)"
              @pointerleave.prevent="stopAxisJog(ra.index, 1, $event)"
              @pointermove="slideOffCheck"
              @contextmenu.prevent
            ><span v-if="jointMark(ra.index) != null" class="cornerLabel" aria-hidden="true">J{{ jointMark(ra.index) }}</span><div class="jogInner jogZUp"><ArrowUp class="jogIcon" /><span class="jogLabel">{{ ra.letter }}+</span></div></MachineBtn>
            <MachineBtn
              type="jog"
              :disabled="!!heldAxisRefusal(ra.index, -1)"
              :reason="heldAxisRefusal(ra.index, -1)"
              :aria-description="jointDescription(ra.index)"
              :variant="dirVariant(ra.index, -1)"
              class="jogBtn"
              data-press-owned
              :active="activeJogKeys.has(ra.letter + '-')"
              @pointerdown.prevent="startAxisJog(ra.index, -1, ra.kind === 'rotary' ? angularJogVel : jogVel, $event)"
              @pointerup.prevent="stopAxisJog(ra.index, -1, $event)"
              @pointercancel.prevent="stopAxisJog(ra.index, -1, $event)"
              @pointerleave.prevent="stopAxisJog(ra.index, -1, $event)"
              @pointermove="slideOffCheck"
              @contextmenu.prevent
            ><span v-if="jointMark(ra.index) != null" class="cornerLabel" aria-hidden="true">J{{ jointMark(ra.index) }}</span><div class="jogInner jogZDown"><ArrowDown class="jogIcon" /><span class="jogLabel">{{ ra.letter }}-</span></div></MachineBtn>
          </div>
          <MachineBtn v-if="paged" type="jogStop" variant="danger" class="jogBtn pageStop" @keydown="onStopKey" @click="stopAllJog" @contextmenu.prevent
            ><div class="jogInner"><Square class="jogIcon" /><span class="jogLabel">Stop</span></div></MachineBtn>
      </div>
      </div>

      <!-- Step, mode and frame: connected rows in ONE column (operator
           point P7, Codex R21–R24). Mode and frame send machine commands —
           radios in a toolbar, manual activation (the arrows move focus,
           click / Enter / Space choose), the checked option the confirmed
           state. The step increment is local — the arrows choose. -->
      <div ref="choiceCol" class="choiceCol stack-controls">
        <div ref="stepBlock" class="choiceBlock stepBlock" :class="blockGap" tabindex="-1"
             @pointerdown="holdStep" @keydown="onStepKeydown" @focusin="onStepFocusin" @focusout="onStepFocusout">
          <!-- one increment for every axis: mm (in) on linear, ° on rotary -->
          <span class="label-muted">Step ({{ abcAxes.length > 0 ? `${linearUnit} / °` : linearUnit }})</span>
          <ChoiceGroup v-if="stepLayout !== 'select'" label="Jog step" activation="auto" :options="stepOptions" :modelValue="jogIncrement"
                       :columns="stepLayout === 'grid' ? stepGridCols : undefined" fill
                       @choose="v => emit('update:jogIncrement', Number(v))" />
          <MachineSelect v-else gate="jogIncrement" aria-label="Jog step" :modelValue="jogIncrement"
                         @update:modelValue="(v: string | number | undefined) => { if (v != null) emit('update:jogIncrement', Number(v)) }">
            <option v-for="o in incrementOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
          </MachineSelect>
          <!-- the row's and the two rows' measures: never focusable, never read -->
          <div ref="stepSizer" class="choiceRow stepSizer" aria-hidden="true" inert>
            <span v-for="o in incrementOptions" :key="o.value" class="choice" :data-label="o.label">{{ o.label }}</span>
          </div>
          <div ref="stepGridSizer" class="choiceRow grid natural stepSizer" :style="{ '--choice-columns': stepGridCols }" aria-hidden="true" inert>
            <span v-for="o in incrementOptions" :key="o.value" class="choice" :data-label="o.label">{{ o.label }}</span>
          </div>
        </div>
        <div class="choiceBlock" :class="blockGap">
          <span class="label-muted sectionHelp">Mode <HelpIcon label="Mode">Manual ends MDI: lines still waiting are dropped; spindle and coolant keep running.</HelpIcon></span>
          <ChoiceGroup label="Task mode" :options="modeOptions" :modelValue="taskMode" :act="modeAct" />
        </div>
        <!-- Jog frame: switchable-kins machines only (Heidenhain 3D-ROT /
             Siemens WCS-MCS convention — an explicit, indicated choice). The
             checked option is the ACTUAL kins type (an earlier version folded
             TCP into Machine: one click silently dropped TCP). Machine =
             identity (M428); TCP = M429, world XYZ rides the table; Plane =
             TOOL kins (M430), X/Y/Z in the tilted plane as of the last orient
             — always shown on a TWP machine, enabled once a head solve
             exists; its state has a reserved line below. -->
        <div v-if="kinsType != null" class="choiceBlock" :class="blockGap">
          <!-- The explanation is a tap-friendly help, not a hover title (UX-11). -->
          <span class="label-muted sectionHelp">Kinematics Frame <HelpIcon label="Kinematics Frame"><strong>Machine</strong> — machine axes<br><strong>TCP</strong> — the tip stays on the part as A turns<br><strong>Plane</strong> — tilted plane (G59); re-orient after A moves</HelpIcon></span>
          <ChoiceGroup label="Kinematics frame" :options="frameOptions" :modelValue="kinsMode" :act="frameAct" />
          <span v-if="twpCapable" class="choiceNote" :class="{ 'text-warn': twpStale && !twpHeadUpright && !twpUprightUnread, 'text-muted': !twpStale || twpHeadUpright || twpUprightUnread }">{{ planeNote || '\u00a0' }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.jogContent > * { flex-shrink: 0; }
.jogHead { white-space: nowrap; min-width: 0; }
/* The head line takes the width the controls under it set and adds none of
   its own (width 0 + min-width 100 %, as .choiceRow.grid.fill): with one
   axis the joint-jog note widened the section 222 → 326 px (plan
   leiste-tastatur S5 — the section is one width in every state). The note
   ellipsizes; its "?" says it whole. */
.stripSection > .jogHead { width: 0; min-width: 100%; }
.jogNote { min-width: 0; overflow: hidden; text-overflow: ellipsis; }

/* ── Left: XY grid + Z + extra axes ── */
.jogBtns {
  flex-shrink: 0;
  align-self: stretch;
}

.xyWrap {
  height: 100%;
  /* Square by construction even before (or without) the JS measurement:
     the height chain is definite now (--strip-section-h), so aspect-ratio
     resolves the width from it. The JS inline size (both dimensions, same
     value) overrides this for engines that mis-handle aspect-ratio in
     flex — either path yields a square, so RO timing can't skew the pad. */
  aspect-ratio: 1;
  flex-shrink: 0;
}
.xyGrid {
  display: grid;
  /* minmax(0, …): a key's text never widens its column — the pages' choice
     in the head leaves the pad 68 px keys, and a closed "Y+" asked for 70 */
  grid-template-columns: repeat(3, minmax(0, 1fr));
  grid-template-rows: repeat(3, minmax(0, 1fr));
  /* --gap-controls: every neighbor pair here jogs a different direction */
  gap: var(--gap-controls);
  width: 100%;
  height: 100%;
}

.axisCol {
  display: grid;
  grid-template-rows: 1fr 1fr;
  /* --gap-controls: the two buttons drive the axis in OPPOSITE directions */
  gap: var(--gap-controls);
  height: 100%;
  min-width: 50px;
}
/* The pages lie in ONE grid cell, stretched to it: the largest gives the
   place its size and none moves anything when it comes (nor does a hidden
   one take a press, the focus or a name: visibility, not opacity). */
.jogPages { align-self: stretch; }
.jogPages.paged { display: grid; grid-template: minmax(0, 1fr) / auto; }
.jogPages.paged > .jogBtns { grid-area: 1 / 1; }
.pageOff { visibility: hidden; }
.pageChoice { margin-left: auto; }
/* U V W or the rotary axes: a column each. Not row-tight: that utility
   centers items, these must stretch. */
.axisCluster { display: flex; gap: var(--gap-controls); }
/* No aspect-ratio on the buttons: they fill their grid cells. The cells
   are square because the WRAP is square (aspect-ratio / JS above) — a
   button-level ratio would underfill any transiently non-square cell
   (Firefox keeps ratio'd grid items square instead of stretching),
   spreading the slack into visibly uneven gaps and breaking row
   alignment with the free-stretching Z column. */
.jogBtn {
  touch-action: none;
  user-select: none;
}
/* Not a stack-* reimpl: direction VARIES per modifier below (jogV row,
   jogH/jogZDown column-reverse); default column for the Stop button. */
/* audit-ok: direction varies per modifier — not a stack utility */
.jogInner {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--gap-micro);
  pointer-events: none;
}
/* Vertical arrows (Y+/Y-/Z): icon left, label right */
.jogInner.jogV {
  flex-direction: row;
}
/* Horizontal arrows (X-/X+): label top, icon bottom */
.jogInner.jogH {
  flex-direction: column-reverse;
}
/* Up arrow: icon on top, label below */
.jogInner.jogZUp {
  flex-direction: column;
}
/* Down arrow: label on top, icon below */
.jogInner.jogZDown {
  flex-direction: column-reverse;
}
.jogIcon { flex-shrink: 0; }
.jogLabel {
  font-size: var(--fs-xl);
  font-weight: var(--fw-bold);
  line-height: 1;
}

/* ── Landscape: a page is three rows — +, Stop across, − — and a column
   per axis; the axis columns dissolve into it. ── */
@media (orientation: landscape) {
  .paged > .axisCluster { display: grid; grid-template: repeat(3, minmax(0, 1fr)) / repeat(var(--axes), minmax(0, 1fr)); grid-auto-flow: column; }
  .paged > .axisCluster > .axisCol { display: contents; }
  .paged > .axisCluster > .axisCol > :first-child { grid-row: 1; }
  .paged > .axisCluster > .axisCol > :last-child { grid-row: 3; }
  .paged > .axisCluster > .pageStop { grid-area: 2 / 1 / auto / -1; }
}

/* ── Choice column: the step row's measure takes no space ── */
.stepSizer {
  position: absolute;
  visibility: hidden;
  pointer-events: none;
}
.choiceBlock { position: relative; }
/* The frame label is as wide as its words: its "?" (anchored at the
   label's right edge, out of the flow) sits beside "Frame" — the column is
   as wide as its widest choice row, and a block label put the "?" at the
   column's edge, away from what it explains. */
.choiceBlock > .sectionHelp { width: fit-content; }
/* The plane note takes no width of its own: the choice rows size the column
   and a longer note wraps under them, where nothing follows ("Plane: head
   not aligned — Orient" widened the column by 31 px when a plane was
   defined and moved every strip control right of Jog — Setup's fixtures
   under a finger, R235). */
.choiceNote { width: 0; min-width: 100%; }

/* ── Portrait layout ── */
@media (orientation: portrait) {
  .jogContent { flex-direction: column; }

  /* XY grid: full width, square via aspect-ratio */
  .jogBtns  { flex-wrap: wrap; align-self: auto; gap: var(--gap-controls); }
  /* No !important: the JS inline size is cleared in portrait (xySize → 0,
     see the isPortrait watcher), so this rule is the only width source. */
  .xyWrap   { flex: 0 0 100%; width: 100%; aspect-ratio: 1; height: auto; }

  .jogPages, .jogPages.paged { display: grid; grid-template: auto / minmax(0, 1fr); }
  .jogBtns  { display: grid; grid-template-columns: repeat(4, 1fr); }
  .xyWrap   { grid-column: 1 / -1; }
  /* Arrow + label + button padding need more than the former fixed 48px.
     Let content set the row floor so both enabled and explained/disabled
     buttons fit without clipping the arrow or the axis letter. */
  .axisCol  { height: auto; grid-template-rows: repeat(2, minmax(48px, auto)); min-width: 0; }
  /* A page: Z's pair in one row under the pad; the other groups a row per
     axis, − left and + right, Stop below. */
  .paged .zCol, .paged > .axisCluster > .axisCol { grid-template: minmax(48px, 1fr) / 1fr 1fr; }
  .paged .axisCol > :first-child { order: 2; }
  .paged > .axisCluster { grid-template-columns: minmax(0, 1fr); grid-auto-rows: minmax(0, 1fr); align-self: stretch; }
  /* The Z pair spans the pad's width */
  .zCol.zOnly { grid-column: 1 / -1; }
}
</style>
