<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, useTemplateRef, watch } from 'vue';
import MachineBtn from './MachineBtn.vue';
import MachineInput from './MachineInput.vue';
import MachineSelect from './MachineSelect.vue';
import FormField from './FormField.vue';
import HelpIcon from './HelpIcon.vue';
import TabNav from './TabNav.vue';
import PlaneScene from './PlaneScene.vue';
import PlaneMotionScene from './PlaneMotionScene.vue';
import PlaneToolScene from './PlaneToolScene.vue';
import PlaneProbe from './PlaneProbe.vue';
import { fmtCoord, fmtUnit, NO_VALUE } from './format';
import { PLANE_LABELS, sameBasis, samePlane, type PlaneBasis, type PlaneDefinition, type PlaneStep, type PlaneWay } from './planeGuide';
import { planeDatumWhy, planeReadAvailable, planeExpectation, planePlanKey, finite, numbers } from './planeGuideStatus';
import { rotatedPlaneAngles } from './planeAngles';
import { headDirection } from './planeGraphic';
import { acceptPlanePlan, beginPlanePlan, newPlanePlanRead } from './planePlan';
import { choosePlaneMethod, planeBusy, planeChoice, planeFacts as facts, planeMemory as memory, planeMethodChosen,
  planeReadbackPending, planeReadError, planeReadNeedsReset, readPlaneDatum, planeView as view, runPlaneAction, runPlaneToolJob } from './planeGuideStore';
import { currentTools, useToolTable } from './toolTable';
import { confirmedToolsetter, useToolsetterJob } from './toolsetterVars';
import { rotaryDeltaDeg, TWP_POSE_EPS_DEG } from './twpPose';
import { request, status, viewerInit } from './lcncWs';
import { useFire, usePermissions, usePermissionReasons, type Permissions } from './permissions';
import { tabIds } from './tabIds';
import { keypadState } from './useNumberKeypad';

const emit = defineEmits<{ (e: 'close'): void; (e: 'openTab', tab: 'offsets' | 'tools' | 'gcode'): void; (e: 'navigate'): void; (e: 'clearPlane'): void; (e: 'draft', plane: PlaneDefinition | null): void }>();
const props = defineProps<{ narrow: boolean }>();
const fire = useFire(), root = useTemplateRef<HTMLElement>('root');
// A rendered-publication marker for diagnosis. Keep the changing generation
// out of the template: observing it must not cause another component render.
watch([() => status.value?.trip_basis?.gen, root], ([gen, element]) => {
  if (!element) return;
  if (Number.isSafeInteger(gen)) element.dataset.planePublication = String(gen);
  else delete element.dataset.planePublication;
}, { flush: 'post', immediate: true });
const can = usePermissions(), reasons = usePermissionReasons();
const paneHeight = ref(600), paneWidth = ref(600);
let sizeObserver: ResizeObserver | null = null;
onMounted(() => { sizeObserver = new ResizeObserver(([e]) => {
  if (e) { paneHeight.value = e.contentRect.height; paneWidth.value = e.contentRect.width; }
  void nextTick(revealField);
}); sizeObserver.observe(root.value!); });
onBeforeUnmount(() => sizeObserver?.disconnect());
// The existing narrow-pane choice pattern also saves a navigation row in a
// shallow pane. Observe the pane, not the viewport or a hard-coded zoom.
const compact = computed(() => props.narrow || paneHeight.value < 480
  || memory.value.way === 'probe' && paneHeight.value < 620);
let focusedField: HTMLElement | null = null;
function revealField() {
  const body = root.value?.querySelector<HTMLElement>('.guideBody');
  if (!body || !focusedField || !body.contains(focusedField)) return;
  const field = focusedField.getBoundingClientRect(), frame = body.getBoundingClientRect();
  const scale = frame.height / body.clientHeight || 1;
  // Scroll the label and its field together, only within this guide's body.
  if (field.top < frame.top) body.scrollTop += (field.top - frame.top) / scale;
  else if (field.bottom > frame.bottom) body.scrollTop += (field.bottom - frame.bottom) / scale;
}
function focusField(e: FocusEvent) {
  focusedField = (e.target as HTMLElement | null)?.closest<HTMLElement>('.formField') ?? null;
  void nextTick(revealField);
}
watch([() => keypadState.open, () => keypadState.trigger], () => {
  const trigger = keypadState.trigger;
  if (trigger && root.value?.contains(trigger)) focusedField = trigger.closest<HTMLElement>('.formField');
  void nextTick(revealField);
}, { flush: 'post' });
const step = ref<PlaneStep>(view.value.start), angles = ref<(number | string | null)[]>([0, 0, 0]), origin = ref<(number | string | null)[]>([0, 0, 0]);
const replace = ref(false), reviewingRecovery = ref<string | null>(null);
const way = computed(() => memory.value.way);
const methods = [{ id: 'angles', label: 'Known Angles' }, { id: 'head', label: 'Current Head' }, { id: 'probe', label: 'Probe Face' }] as const;
// Entry pictures explain the methods, not the current machine pose.
const examplePlane: PlaneDefinition = { origin: [0, 0, 35], datum: [0, 0, 0], rotation: rotatedPlaneAngles([20, 0, 0]) };
const exampleNormal = [0, -Math.sin(Math.PI / 9), Math.cos(Math.PI / 9)] as const;
const steps = computed(() => view.value.steps.map(id => ({ id, label: PLANE_LABELS[id] })));
const reading = computed(() => planeBusy.value || planeReadbackPending.value);
const recovery = computed(() => facts.value.recovery);
const showingRecovery = computed(() => !!recovery.value && reviewingRecovery.value !== recovery.value.restoreId);
const existing = computed(() => !!facts.value.plane && !memory.value.definition && !replace.value);
const showingTool = computed(() => step.value === 'tool' && !showingRecovery.value && !existing.value);
const selectedTool = ref<number | null>(memory.value.tool?.number ?? null);
const tools = computed(() => currentTools.value.view?.rows.filter(t => Number.isSafeInteger(t.T) && t.T > 0 && t.T !== facts.value.probeTool) ?? []);
function chooseTool(value: string | number | undefined) { selectedTool.value = tools.value.find(t => String(t.T) === String(value))?.T ?? null; }
watch(showingTool, yes => { if (yes) useToolTable(); }, { immediate: true });
watch(tools, rows => {
  if (selectedTool.value === null) selectedTool.value = rows.find(t => t.T === facts.value.tool)?.T ?? null;
});
const upright = computed(() => facts.value.abc?.slice(1).every(v => Math.abs(rotaryDeltaDeg(v, 0)) <= TWP_POSE_EPS_DEG)
  && facts.value.frame === 'identity' && facts.value.active === false);
const toolPhase = computed(() => selectedTool.value !== null && selectedTool.value !== facts.value.tool
  || facts.value.tool === 0 || facts.value.tool !== null && facts.value.tool === facts.value.probeTool
  ? upright.value ? 'change' : 'upright' : appliedCutter.value && !memory.value.tool?.confirmed ? 'confirm' : view.value.toolPhase);
const needsUpright = computed(() => showingTool.value && toolPhase.value === 'upright' && !upright.value);
const aligned = computed(() => view.value.marks.align === 'done');
const showingAlignment = computed(() => step.value === 'align'
  || step.value === 'head' && !!memory.value.definition);
const showingAligned = computed(() => showingAlignment.value && aligned.value);
const needsAlign = computed(() => showingAlignment.value && !aligned.value || showingTool.value && toolPhase.value === 'align');
const afterAlignment = computed<PlaneStep>(() => way.value === 'probe' && step.value === 'align' ? 'zero' : 'ready');
const toolJob = useToolsetterJob();
const toolSetup = computed(() => confirmedToolsetter());
const changeMotion = computed(() => !toolSetup.value.ok ? null : toolSetup.value.values.disablePrePos === 1
  ? 'Hold to raise Z, then move to the tool setter to change and measure.'
  : 'Hold to move to the change position, then to the tool setter.');
const appliedCutter = computed(() => facts.value.tool !== null && facts.value.tool > 0 && facts.value.probeTool !== null
  && facts.value.tool !== facts.value.probeTool && facts.value.toolLengthKnown === true);
const ab = computed(() => numbers(angles.value, 3)), xyz = computed(() => numbers(origin.value, 3));
const draft = computed<PlaneDefinition | null>(() => ab.value && xyz.value && facts.value.g54
  ? { origin: xyz.value, rotation: rotatedPlaneAngles(ab.value), datum: facts.value.g54.slice(0, 3) } : null);
const shown = computed(() => showingRecovery.value ? view.value.oldDefinition : step.value === 'angles' && !existing.value ? draft.value : facts.value.plane ?? null);
// Same normal-to-Z angle as plane_points.face_candidate's tilt_deg.
const tilt = computed(() => shown.value ? Math.acos(Math.max(-1, Math.min(1, shown.value.rotation[2]![2]!))) * 180 / Math.PI : null);
const tool = computed(() => facts.value.tool === null || facts.value.tool === 0 || facts.value.probeTool === null ? null
  : facts.value.tool === facts.value.probeTool ? 'probe' as const : 'mill' as const);
const nu = computed(() => finite(viewerInit.value?.kins?.params.nut_angle));
const normal = computed(() => facts.value.abc && nu.value !== null ? headDirection(facts.value.abc[1]!, facts.value.abc[2]!, nu.value) : null);
const title = computed(() => showingRecovery.value ? 'Plane Update Stopped' : existing.value ? 'Plane Defined'
  : showingAligned.value ? 'Head aligned' : showingTool.value ? 'Change and Measure' : needsAlign.value ? 'Align the Head' : ({ datum: 'Workpiece Zero', angles: 'Plane Angles', head: 'Head and Tip',
    face: 'Probe Face', align: 'Align the Head', zero: 'Plane Zero', tool: 'Tool', ready: view.value.marks.ready === 'done' ? 'Plane Ready' : 'Plane Defined' })[step.value]);
const pictureLabel = computed(() => showingRecovery.value ? 'Saved plane · not active' : step.value === 'datum' ? 'G54'
  : step.value === 'angles' && !existing.value ? 'Draft' : facts.value.active === true ? 'Plane · G59' : 'Plane');
const help = computed(() => showingRecovery.value ? 'The saved definition remains available until restored or replaced. G54 is unchanged.'
  : needsAlign.value ? 'B/C head angles can differ from plane tilt. Hold starts Z up, then B/C. Release is not a stop; use Abort.'
    : showingTool.value ? 'Jog X/Y clear. Z rises before B/C. Confirm manual tool changes in the dialog. Each motion needs a hold; Abort stops.'
    : step.value === 'angles' ? 'Turn around X, then the rotated Y, then the rotated Z. These are plane angles, not machine A/B/C.'
      : step.value === 'head' ? 'Jog the head normal to the face and place the tip at its zero. Capture sets G54 at the tip.'
        : step.value === 'ready' ? 'Use G59 in the program. Clear plane returns to Machine/G54 without moving the head or changing G54.'
        : 'A step is complete only when the machine confirms it. Opening a step moves nothing.');

// Navigation only: no completion, permission or controller state is stored here.
// Leaving even for the same tab retires an outstanding automatic step change.
let alignNavigation: { step: PlaneStep; way: PlaneWay; basis: PlaneBasis; expected: PlaneDefinition;
  a: number; target: { b: number; c: number }; after: number | null } | null = null;
watch(step, () => { alignNavigation = null; }, { flush: 'sync' });
function choose(next: PlaneWay) { alignNavigation = null; choosePlaneMethod(next); step.value = view.value.start; replace.value = false; emit('navigate'); }
function chooseSelected(value: string | number | undefined) { const method = methods.find(m => m.id === value); if (method) choose(method.id); }
function openStep(next: PlaneStep) {
  alignNavigation = null; focusedField = null; step.value = next; emit('navigate');
  void nextTick(() => { const body = root.value?.querySelector('.guideBody'); if (body) body.scrollTop = 0; });
}
async function keep() {
  if (keepWhy.value) return;
  if (datumWhy.value) await readPlaneDatum(fire, true);
  else { planeChoice({ type: 'keepDatum' }); if (view.value.marks.datum === 'done') step.value = 'angles'; }
}
watch(() => memory.value.keptDatum, (now, before) => { if (now && now !== before && step.value === 'datum') step.value = 'angles'; });
async function readG54() { if (!readWhy.value) await readPlaneDatum(fire, false); }
function useExisting() { if (facts.value.plane) planeChoice({ type: 'useExisting', expected: facts.value.plane }); step.value = view.value.start; }
function reviewAgain() { reviewingRecovery.value = recovery.value?.restoreId ?? null; choose('probe'); step.value = 'face'; }
function beginReplacement() { replace.value = true; step.value = way.value === 'probe' ? 'face' : way.value === 'head' ? 'head' : 'angles'; }

const plan = shallowRef(newPlanePlanRead());
const planKey = computed(() => {
  const key = (needsAlign.value || needsUpright.value) && !showingRecovery.value ? planePlanKey(status.value, facts.value) : null;
  return key === null ? null : `${needsUpright.value ? 'upright' : 'orient'}:${key}`;
});
let planInFlight = false, planMounted = true;
onBeforeUnmount(() => { planMounted = false; });
async function readPlan() {
  const ticket = beginPlanePlan(plan.value, planKey.value); plan.value = ticket;
  const expected = planeExpectation(facts.value);
  if (planInFlight || !ticket.key || !expected || !planMounted) return;
  planInFlight = true;
  try {
    const answer = await request({ cmd: needsUpright.value ? 'twp_upright_plan' : 'twp_orient_plan', expected_plane: expected }, 10_000);
    if (planMounted) plan.value = acceptPlanePlan(plan.value, ticket, answer);
  } finally {
    planInFlight = false;
    // A changed key invalidates immediately, but its request waits for the
    // previous read to end. Returning to the same key still has a new ticket.
    if (planMounted && plan.value.serial !== ticket.serial) void readPlan();
  }
}
watch(() => planKey.value, () => { void readPlan(); }, { immediate: true, flush: 'sync' });
watch(plan, (current, _previous, cleanup) => {
  if (!current.retryable || current.key === null) return;
  // Retry any unsuccessful answer, keeping its reason during the read.
  // Replacing the request or
  // unmounting this view cancels the timer; a move closes its key at once.
  const timer = setTimeout(() => {
    if (plan.value.serial === current.serial && planKey.value === current.key) void readPlan();
  }, 5_000);
  cleanup(() => clearTimeout(timer));
}, { flush: 'sync' });
const targetNormal = computed(() => plan.value.value && nu.value !== null
  ? headDirection(plan.value.value.target.b, plan.value.value.target.c, nu.value) : null);
const fromNormal = computed(() => plan.value.value && nu.value !== null
  ? headDirection(plan.value.value.from.b, plan.value.value.from.c, nu.value) : normal.value);
const alignWhy = computed(() => view.value.alignWhy ?? plan.value.why ?? (reading.value ? 'Waiting for the plane command' : null));
const basicWhy = computed(() => !facts.value.fresh || !facts.value.connection || facts.value.settled === null
  || facts.value.plane === undefined || facts.value.active === null || facts.value.recovery === undefined
  ? 'Machine state not read — wait for a fresh status' : facts.value.settled !== true ? 'Wait for the machine to stand still' : null);
const uprightWhy = computed(() => basicWhy.value ?? (facts.value.abc && Math.abs(rotaryDeltaDeg(facts.value.abc[0]!, 0)) > TWP_POSE_EPS_DEG
  ? 'Table must be at 0' : view.value.marks.zero !== 'done' ? 'Set the plane zero first' : alignWhy.value));
const measureWhy = computed(() => basicWhy.value ?? (reading.value ? 'Waiting for machine read-back' : view.value.toolChangeWhy)
  ?? (view.value.marks.zero !== 'done' ? 'Set the plane zero first' : !currentTools.value.open || currentTools.value.reading || currentTools.value.error
    ? currentTools.value.error ?? 'Tool table not read — wait' : !tools.value.some(t => t.T === selectedTool.value) ? 'Choose a cutter'
      : !toolSetup.value.ok ? toolSetup.value.reason : null));
const useToolWhy = computed(() => basicWhy.value ?? (reading.value ? 'Waiting for machine read-back'
  : !appliedCutter.value ? 'Insert a cutter with its measured length applied' : view.value.marks.zero !== 'done' ? 'Set the plane zero first' : null));
const captureWhy = computed(() => basicWhy.value ?? (reading.value ? 'Waiting for the plane command' : facts.value.plane ? 'Clear the existing plane first' : null));
const datumWhy = computed(() => planeDatumWhy(status.value) ?? (!facts.value.g54 ? 'G54 not read — check the work offset' : null));
const readAvailable = computed(() => planeReadAvailable(status.value));
const readWhy = computed(() => basicWhy.value ?? (reading.value ? 'Waiting for machine read-back'
  : !can.value.parameterRead ? reasons.value.parameterRead ?? 'Read not available now' : null));
const unreadTool = computed(() => view.value.unreadTool && showingTool.value && toolPhase.value === 'align');
const showRead = computed(() => readAvailable.value && !unreadTool.value && step.value !== 'datum' && (way.value !== 'head' || !!facts.value.plane));
const showingProbe = computed(() => way.value === 'probe' && (step.value === 'face' || step.value === 'zero')
  && !showingRecovery.value && !existing.value && !showRead.value);
const probeStage = computed(() => step.value === 'zero' ? 'zero' as const : 'face' as const);
// A display-only candidate, owned by this open view. No controller state or
// guide completion is inferred from it. The Face child owns its existing fit.
const faceDraft = shallowRef<PlaneDefinition | null>(null);
const viewerDraft = computed(() => !facts.value.fresh || !facts.value.connection || datumWhy.value !== null
  || viewerInit.value?.linear_unit !== 'mm' || showingRecovery.value ? null
  : showingProbe.value && probeStage.value === 'face' ? faceDraft.value
    : step.value === 'angles' && !existing.value && view.value.marks.datum === 'done' ? draft.value : null);
watch(() => JSON.stringify(viewerDraft.value), () => emit('draft', viewerDraft.value), { immediate: true });
onBeforeUnmount(() => emit('draft', null));
const keepWhy = computed(() => basicWhy.value ?? (facts.value.fixture !== 1 || facts.value.frame !== 'identity'
  ? 'Select G54 in the Machine frame first' : reading.value ? 'Waiting for machine read-back'
    : planeReadNeedsReset.value ? planeReadError.value
      : datumWhy.value ? readAvailable.value ? readWhy.value : datumWhy.value : null));
const defineWhy = computed(() => basicWhy.value ?? datumWhy.value ?? (reading.value ? 'Waiting for the plane command' : !draft.value ? 'Enter all angles and origin values'
  : way.value === 'angles' && view.value.marks.datum !== 'done' ? 'Keep G54 zero first' : existing.value ? 'Review the existing plane first' : null));
const actionGate = computed<keyof Permissions | null>(() => showingRecovery.value ? 'planeResultCommit' : existing.value || showingAligned.value ? null
  : needsAlign.value || needsUpright.value ? 'twpOrient' : showingTool.value && toolPhase.value === 'change' ? 'toolMeasure'
    : step.value === 'angles' ? 'twpDefine' : step.value === 'head' ? 'twpCapture' : null);
const gateWhy = computed(() => actionGate.value && !can.value[actionGate.value] ? reasons.value[actionGate.value] ?? 'Not available now' : null);
const note = computed(() => showingRecovery.value ? recovery.value?.reason ?? gateWhy.value ?? (facts.value.fresh && facts.value.settled === true
  ? 'Restore the saved plane, or probe the face again' : 'Machine state not read — wait for a fresh status')
  : reading.value ? 'Waiting for machine read-back' : planeReadError.value
    ?? ((showRead.value || step.value === 'datum' && readAvailable.value) ? readWhy.value : null)
    ?? (showingTool.value && (view.value.marks.zero === 'done' || unreadTool.value) && !memory.value.failure ? null : view.value.reason) ?? gateWhy.value
    ?? (needsUpright.value ? uprightWhy.value : needsAlign.value ? alignWhy.value : showingTool.value ? toolPhase.value === 'change' ? measureWhy.value : useToolWhy.value
      : step.value === 'datum' ? keepWhy.value : step.value === 'angles' && !existing.value ? defineWhy.value : step.value === 'head' && !showingAligned.value ? captureWhy.value : null));

async function definePlane() {
  if (defineWhy.value || !draft.value || !ab.value || !xyz.value) return;
  const expected = planeExpectation(facts.value), wanted = draft.value;
  await runPlaneAction(fire, { cmd: 'twp_define_angles', angles: ab.value as [number, number, number], origin: xyz.value as [number, number, number],
    convention: 'rotated', ...(replace.value && expected ? { replace: true, expected_plane: expected } : {}) }, 'twpDefine', 'angles', wanted);
}
async function alignPlane() {
  const expected = planeExpectation(facts.value), target = plan.value.value?.target;
  const s = facts.value;
  // After its own M600 the guide still holds the basis the change started on.
  const g54 = s.g54 ?? (unreadTool.value ? memory.value.tool?.basis.g54 : null);
  if (alignWhy.value || !expected || !target || !s.connection || !g54 || !s.abc) return;
  const ticket = { step: step.value, way: way.value, basis: { connection: { ...s.connection }, g54: [...g54] },
    expected, a: s.abc[0]!, target: { ...target }, after: null as number | null };
  alignNavigation = ticket;
  const ok = await runPlaneAction(fire, { cmd: 'twp_orient', expected_plane: expected, expected_target: target }, 'twpOrient', step.value);
  if (alignNavigation === ticket) {
    if (ok) ticket.after = facts.value.publication;
    else alignNavigation = null;
  }
}
watch(facts, s => {
  const ticket = alignNavigation;
  if (!ticket) return;
  const b = s.connection && s.g54 ? { connection: s.connection, g54: s.g54 } : null;
  if (s.connection && (s.connection.session !== ticket.basis.connection.session || s.connection.planeSession !== ticket.basis.connection.planeSession)
      || s.fresh && (b && !sameBasis(ticket.basis, b) || s.plane !== undefined && !samePlane(ticket.expected, s.plane))
      || way.value !== ticket.way || step.value !== ticket.step) { alignNavigation = null; return; }
  // The command's own reads may temporarily leave G54 unread. Unknown
  // suspends navigation; only a positively different basis retires it.
  if (!s.fresh || !sameBasis(ticket.basis, b) || ticket.after === null || s.publication <= ticket.after || !aligned.value || !s.abc) return;
  // An unrelated but internally consistent stamp is not this requested solve.
  if ([ticket.a, ticket.target.b, ticket.target.c].some((v, i) => Math.abs(rotaryDeltaDeg(s.abc![i]!, v)) > TWP_POSE_EPS_DEG)) return;
  openStep(afterAlignment.value);
});
async function uprightHead() {
  const expected = planeExpectation(facts.value), target = plan.value.value?.target;
  if (upright.value || uprightWhy.value || !expected || !target) return;
  await runPlaneAction(fire, { cmd: 'twp_upright', expected_plane: expected, expected_target: target }, 'twpOrient', 'tool');
}
async function measureTool() {
  if (!measureWhy.value && selectedTool.value !== null) await runPlaneToolJob(toolJob, selectedTool.value);
}
function useCurrentTool() {
  if (useToolWhy.value || !facts.value.plane || facts.value.tool === null) return;
  selectedTool.value = facts.value.tool;
  planeChoice({ type: 'useTool', tool: facts.value.tool, expected: facts.value.plane });
}
async function capturePlane() { if (!captureWhy.value) await runPlaneAction(fire, { cmd: 'twp_capture' }, 'twpCapture', 'head'); }
async function restorePlane() {
  const id = view.value.restoreId, expected = planeExpectation(facts.value);
  if (!id) return;
  await runPlaneAction(fire, { cmd: 'twp_restore_plane', restore_id: id,
    expected_state: expected ? expected.active ? 'active' : 'defined' : 'none', ...(expected ? { expected_plane: expected } : {}) },
  'planeResultCommit', step.value, view.value.oldDefinition ?? undefined);
}
watch(() => memory.value.definition, (now, before) => {
  if (now && now !== before) { replace.value = false; step.value = view.value.start; }
});
watch(() => memory.value.zero, (now, before) => {
  if (now && now !== before && step.value === 'zero') step.value = view.value.start;
});
// A lost foundation returns to its owning step. A completed step never fires
// the next one. The operator may still inspect any step by its tab.
watch([() => view.value.start, () => view.value.reason], () => {
  if (facts.value.recovery) return; // Face review is navigation while that right remains open.
  if (!reading.value && facts.value.fresh && facts.value.settled === true && view.value.marks[view.value.start] !== 'unknown'
      && (view.value.reason || step.value === 'ready')) step.value = view.value.start;
});
watch([step, showingRecovery, existing, planeMethodChosen, compact], () => {
  if (!root.value?.contains(document.activeElement)) return;
  void nextTick(() => {
    if (document.activeElement === document.body) root.value?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus();
  });
}, { flush: 'pre' });
defineExpose({ focusNavigation: () => root.value?.querySelector<HTMLElement>('button')?.focus() });
</script>

<template>
  <div ref="root" class="planeGuide stack-controls" data-plane-guide aria-label="Plane Setup"
    :data-plane-plan="JSON.stringify(plan)">
    <div class="row-controls guideHeading">
      <MachineBtn type="guideNext" @click="emit('close')">‹ Back</MachineBtn>
      <MachineSelect v-if="compact && (planeMethodChosen || recovery)" gate="tabSelect" class="methodPick" aria-label="Plane method"
        :model-value="way" @update:model-value="chooseSelected"><option v-for="method in methods" :key="method.id" v-memo="[method.id, method.label]" :value="method.id">{{ method.label }}</option></MachineSelect>
      <strong v-else>Plane Setup</strong>
      <HelpIcon label="Plane Setup">Choose a method first. Opening or changing this view moves nothing.</HelpIcon>
    </div>
    <div v-if="!planeMethodChosen && !recovery" class="methodCards stack-controls scroll-thin">
      <div v-for="method in methods" :key="method.id" class="methodCard">
        <div class="picture"><PlaneScene :label="method.label" :example="method.id" :plane="examplePlane" :table-a="0"
          :tool="method.id === 'angles' ? null : method.id === 'head' ? 'mill' : 'probe'"
          :head-normal="method.id === 'head' ? exampleNormal : [0, 0, 1]" /></div>
        <MachineBtn type="guideNext" block
          @click="choose(method.id)">{{ method.label }}</MachineBtn>
      </div>
    </div>
    <template v-else>
      <TabNav v-if="!compact" :model-value="way" :tabs="methods" label="Plane method" id-base="plane-method" :columns="3" @update:model-value="choose" />
      <div :id="tabIds('plane-method', way).panel" role="tabpanel" :aria-labelledby="compact ? undefined : tabIds('plane-method', way).tab"
        :aria-label="compact ? methods.find(m => m.id === way)?.label : undefined" class="guidePanel stack-controls">
        <TabNav :model-value="step" :tabs="steps" label="Plane steps" id-base="plane-steps" :columns="steps.length"
          :class="{ tightSteps: way === 'probe' && paneWidth < 300 }" @update:model-value="openStep">
          <template #default="{ tab }"><span class="stepFace"><span class="stepMark" role="img" :aria-label="view.marks[tab.id] === 'done' ? 'done' : view.marks[tab.id] === 'bad' ? 'needs attention' : view.marks[tab.id] === 'unknown' ? 'unread' : 'to do'" :data-mark="view.marks[tab.id]">{{ view.marks[tab.id] === 'done' ? '✓' : view.marks[tab.id] === 'bad' ? '!' : view.marks[tab.id] === 'unknown' ? '?' : '○' }}</span>{{ tab.label }}</span></template>
        </TabNav>
        <div v-if="!showingProbe" class="row-controls guideHeading"><b class="sub">{{ title }}</b><HelpIcon :label="title">{{ help }}</HelpIcon></div>
        <PlaneProbe v-if="showingProbe" :id="tabIds('plane-steps', step).panel" role="tabpanel" :aria-labelledby="tabIds('plane-steps', step).tab"
          :stage="probeStage" :shallow="paneHeight < 480" :wide="paneWidth >= 450" :replace="replace" :tool="tool" @draft="faceDraft = $event" @focusin="focusField" />
        <div v-else :id="tabIds('plane-steps', step).panel" role="tabpanel" :aria-labelledby="tabIds('plane-steps', step).tab" class="guideBody stack-controls scroll-thin" @focusin="focusField">
          <div class="picture" :class="{ pictureAfter: compact && !existing && (step === 'angles' || showingTool || step === 'ready'), pictureMotion: (needsAlign || showingTool) && !showingRecovery && !existing }">
            <PlaneMotionScene v-if="needsUpright" :tool="tool" :from="fromNormal" :to="targetNormal" :retract="plan.value?.retract ?? null" />
            <PlaneToolScene v-else-if="showingTool" :tool="tool" :normal="shown ? [shown.rotation[0]![2]!, shown.rotation[1]![2]!, shown.rotation[2]![2]!] : null" :phase="toolPhase" />
            <PlaneMotionScene v-else-if="needsAlign && !showingRecovery && !existing" :tool="tool" :from="fromNormal" :to="targetNormal" :retract="plan.value?.retract ?? null" />
            <PlaneScene v-else :label="pictureLabel" :plane="shown" :datum="step === 'datum'" :table-a="facts.abc?.[0] ?? null"
              :draft="step === 'angles' && !existing" :tool="tool" :head-normal="normal" />
          </div>
          <div v-if="showingRecovery" class="text-muted">Origin · X {{ fmtCoord(shown?.origin[0]) }} · Y {{ fmtCoord(shown?.origin[1]) }} · Z {{ fmtUnit(fmtCoord(shown?.origin[2]), 'mm') }}</div>
          <template v-else-if="showingTool">
            <div class="toolFields">
              <div class="stack-tight"><span class="text-muted">In spindle</span><b>{{ facts.tool === null ? NO_VALUE : facts.tool === 0 ? 'Empty' : `T${facts.tool} · ${tool === 'probe' ? 'Probe' : 'Cutter'}` }}</b></div>
              <FormField label="Next tool" v-slot="{ input }">
                <MachineSelect v-bind="input" gate="tabSelect" :model-value="selectedTool ?? ''" @update:model-value="chooseTool" :disabled="reading">
                  <option value="" disabled>Choose a cutter</option>
                  <option v-for="t in tools" :key="t.T" v-memo="[t.T, typeof t.description === 'string' ? t.description : '']" :value="t.T">T{{ t.T }}{{ typeof t.description === 'string' && t.description ? ` · ${t.description}` : '' }}</option>
                </MachineSelect>
              </FormField>
            </div>
            <div v-if="needsUpright || needsAlign" class="fields" :class="{ alignFields: needsAlign }">
              <div class="stack-tight"><span class="text-muted">Machine Z top</span><b>{{ plan.value ? plan.value.retract ? fmtUnit(fmtCoord(0), 'mm') : 'Already at top' : NO_VALUE }}</b></div>
              <div v-for="axis in ['b', 'c'] as const" :key="axis" class="stack-tight"><span class="text-muted">{{ axis.toUpperCase() }}</span><b>{{ fmtCoord(plan.value?.from[axis], axis.toUpperCase()) }} → {{ fmtCoord(plan.value?.target[axis], axis.toUpperCase()) }}</b></div>
              <div v-if="needsAlign" class="stack-tight"><span class="text-muted">Tilt</span><b>{{ fmtCoord(tilt, 'A') }}</b></div>
            </div>
          </template>
          <template v-else-if="step === 'angles' && !existing">
            <div class="formGrid six">
              <FormField v-for="(axis, i) in ['X', 'Y', 'Z']" :key="axis" :label="`${i + 1} Around ${axis}`" unit="°" v-slot="{ input }">
                <MachineInput v-bind="input" gate="planeDraft" type="number" v-model.number="angles[i]" :disabled="reading" />
              </FormField>
              <FormField v-for="(axis, i) in ['X', 'Y', 'Z']" :key="`origin-${axis}`" :label="`Origin ${axis}`" unit="mm" v-slot="{ input }">
                <MachineInput v-bind="input" gate="planeDraft" type="number" v-model.number="origin[i]" :disabled="reading" />
              </FormField>
            </div>
          </template>
          <div v-else-if="step === 'datum'" class="fields">
            <div v-for="(axis, i) in ['X', 'Y', 'Z']" :key="axis" class="stack-tight"><span class="text-muted">{{ axis }}</span><b>{{ fmtUnit(fmtCoord(facts.g54?.[i]), 'mm') }}</b></div>
          </div>
          <div v-else-if="needsAlign && !existing" class="fields alignFields">
            <div class="stack-tight"><span class="text-muted">Machine Z top</span><b>{{ plan.value ? plan.value.retract ? fmtUnit(fmtCoord(0), 'mm') : 'Already at top' : NO_VALUE }}</b></div>
            <div v-for="axis in ['b', 'c'] as const" :key="axis" class="stack-tight"><span class="text-muted">{{ axis.toUpperCase() }}</span><b>{{ fmtCoord(plan.value?.from[axis], axis.toUpperCase()) }} → {{ fmtCoord(plan.value?.target[axis], axis.toUpperCase()) }}</b></div>
            <div class="stack-tight"><span class="text-muted">Tilt</span><b>{{ fmtCoord(tilt, 'A') }}</b></div>
          </div>
          <div v-else-if="step === 'head'" class="fields"><div v-for="(axis, i) in ['A', 'B', 'C']" :key="axis" class="stack-tight"><span class="text-muted">{{ axis }}</span><b>{{ fmtCoord(facts.abc?.[i], axis) }}</b></div></div>
          <div v-else-if="step === 'ready'" class="toolFields">
            <div class="stack-tight"><span class="text-muted">Program zero · G59</span><b>{{ view.zeroKind === 'measured' ? 'Measured' : view.zeroKind === 'mixed' ? 'Measured + kept' : view.zeroKind === 'kept' ? 'Kept' : way === 'angles' ? 'Kept G54' : 'Plane origin' }}</b></div>
            <div class="stack-tight"><span class="text-muted">In spindle</span><b>{{ facts.tool === null ? NO_VALUE : `T${facts.tool}` }} · {{ facts.toolLengthKnown === true ? 'Length applied' : 'Length not confirmed' }}</b></div>
          </div>
        </div>
        <div v-if="!showingProbe" class="guideActions stack-tight">
          <div v-if="note" class="statusNote warn" role="status">{{ note }}</div>
          <template v-if="showingRecovery">
            <span class="text-muted">No axis moves.</span>
            <div class="planeActions"><MachineBtn type="guideNext" @click="reviewAgain">Probe Face Again</MachineBtn>
              <MachineBtn type="planeRestore" :disabled="!view.restoreId || reading" :reason="recovery?.reason ?? (reading ? 'Waiting for the plane command' : undefined)" @click="restorePlane">Restore Plane</MachineBtn></div>
          </template>
          <template v-else-if="showRead">
            <span class="text-muted">No axis moves.</span>
            <MachineBtn v-if="planeReadNeedsReset" type="guideNext" @click="emit('openTab', 'offsets')">Work Offsets</MachineBtn>
            <MachineBtn v-else type="coordRead" :disabled="readWhy !== null" :reason="readWhy ?? undefined" @click="readG54">Read G54</MachineBtn>
          </template>
          <template v-else-if="existing">
            <span class="text-muted">Review the definition before using or replacing it.</span>
            <div class="planeActions"><MachineBtn type="guideNext" :disabled="facts.datumMatches !== true || basicWhy !== null" :reason="basicWhy ?? 'Check the plane and G54 first'" @click="useExisting">Use Existing Plane</MachineBtn>
              <MachineBtn type="guideNext" @click="beginReplacement">Define Another Plane</MachineBtn></div>
          </template>
          <template v-else-if="step === 'datum'">
            <div class="planeActions"><MachineBtn type="guideNext" @click="emit('openTab', 'offsets')">Work Offsets</MachineBtn>
              <MachineBtn :type="datumWhy && readAvailable ? 'coordRead' : 'guideNext'" variant="primary" :disabled="keepWhy !== null" :reason="keepWhy ?? undefined" @click="keep">Keep Zero</MachineBtn></div>
          </template>
          <template v-else-if="showingTool">
            <span v-if="needsUpright || needsAlign" class="text-muted">Jog X/Y clear, then hold. Path not checked.</span>
            <span v-else-if="toolPhase === 'change' && measureWhy === null" class="text-muted">{{ changeMotion }}</span>
            <div class="planeActions">
              <MachineBtn v-if="appliedCutter && toolPhase !== 'done' && (selectedTool !== facts.tool || !memory.tool?.confirmed || memory.tool.number !== facts.tool)" type="guideNext" :disabled="useToolWhy !== null" :reason="useToolWhy ?? undefined" @click="useCurrentTool">Use Current Cutter</MachineBtn>
              <MachineBtn v-if="needsUpright" type="planeUpright" :disabled="uprightWhy !== null" :reason="uprightWhy ?? undefined" :hold-key="`${plan.serial}:${plan.key ?? 'unread'}`" @click="uprightHead">Move Upright</MachineBtn>
              <MachineBtn v-else-if="toolPhase === 'change'" type="toolMeasure" :disabled="measureWhy !== null" :reason="measureWhy ?? undefined" :hold-key="`${facts.connection?.planeSession}:${selectedTool}`" @click="measureTool">Change and Measure Cutter</MachineBtn>
              <MachineBtn v-else-if="needsAlign" type="planeAlign" :disabled="alignWhy !== null" :reason="alignWhy ?? undefined" :hold-key="`${plan.serial}:${plan.key ?? 'unread'}`" @click="alignPlane">Align Head Again</MachineBtn>
              <MachineBtn v-else-if="toolPhase === 'done'" type="guideNext" @click="openStep('ready')">Finish</MachineBtn>
            </div>
          </template>
          <template v-else-if="showingAligned">
            <MachineBtn type="guideNext" @click="openStep(afterAlignment)">Continue</MachineBtn>
          </template>
          <template v-else-if="needsAlign">
            <span class="text-muted">Jog X/Y clear, then hold. Path not checked.</span>
            <MachineBtn type="planeAlign" :disabled="alignWhy !== null" :reason="alignWhy ?? undefined" :hold-key="`${plan.serial}:${plan.key ?? 'unread'}`" @click="alignPlane">Align Head</MachineBtn>
          </template>
          <template v-else-if="step === 'angles'">
            <span class="text-muted">No axis moves. G54 stays.</span>
            <MachineBtn type="planeDefine" :disabled="defineWhy !== null" :reason="defineWhy ?? undefined" @click="definePlane">{{ replace ? 'Replace Plane' : 'Define Plane' }}</MachineBtn>
          </template>
          <template v-else-if="step === 'head'">
            <span class="text-muted">Capture sets G54 at the tip. No axis moves.</span>
            <div class="planeActions">
              <MachineBtn v-if="facts.plane" type="twpClear" @click="emit('clearPlane')">Clear plane</MachineBtn>
              <MachineBtn type="twpCapture" :disabled="captureWhy !== null" :reason="captureWhy ?? undefined" @click="capturePlane">Capture Plane</MachineBtn>
            </div>
          </template>
          <div v-else-if="step === 'ready'" class="planeActions"><MachineBtn type="guideNext" @click="emit('openTab', 'tools')">Choose Tool</MachineBtn><MachineBtn type="guideNext" @click="emit('openTab', 'gcode')">Open Program</MachineBtn></div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.planeGuide { height: 100%; min-height: 0; padding: var(--gap-controls); }
.guideHeading { align-items: center; flex: none; }
.guideHeading > strong, .guideHeading > b { flex: 1; }
.methodPick { flex: 1; min-width: 0; }
.guidePanel { flex: 1; min-height: 0; }
.guideBody { flex: 1; min-height: 0; overflow-y: auto; }
.guideActions { flex: none; }
.picture { min-height: 140px; flex: 1 0 140px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg); overflow: hidden; }
.pictureAfter { order: 1; }
.pictureMotion { min-height: 160px; flex-basis: 160px; }
.guideBody > .formGrid, .guideBody > .fields { flex: none; }
.fields { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--gap-controls); }
.alignFields { grid-template-columns: repeat(3, minmax(0, 1fr)) max-content; }
.toolFields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--gap-controls); flex: none; }
.planeActions { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: var(--gap-controls); }
.methodCards { display: grid; grid-template-columns: minmax(0, 3fr) minmax(max-content, 2fr); grid-auto-rows: minmax(140px, 1fr); overflow-y: auto; min-height: 0; flex: 1; gap: var(--gap-controls); }
.methodCard { display: grid; grid-template-columns: subgrid; grid-column: 1 / -1; align-items: center; gap: var(--gap-controls); min-height: 140px; }
.methodCard .picture { height: 100%; min-height: 140px; flex: none; }
.stepFace { position: relative; display: grid; justify-items: center; }
.stepMark { font-size: var(--fs-base); }
.tightSteps { gap: var(--gap-micro); grid-template-columns: repeat(5, minmax(min-content, 1fr)); }
</style>
