<script setup lang="ts">
import { computed, onBeforeUnmount, ref, toRefs, watch } from 'vue';
import MachineBtn from './MachineBtn.vue';
import MachineSelect from './MachineSelect.vue';
import MachineToggle from './MachineToggle.vue';
import PlaneProbePicture from './PlaneProbePicture.vue';
import HelpIcon from './HelpIcon.vue';
import { fmtCoord, fmtUnit } from './format';
import { confirmedSection } from './defaults';
import { status } from './lcncWs';
import { useFire, usePermissions, usePermissionReasons } from './permissions';
import { facePoints, localMeasurements, probeBookWhy, probeMotion, cornerEdgeName, FACE_SLOTS,
  type FaceSlot, type LocalKey, type ZeroSource } from './planeProbe';
import { finite, numbers, object, planeExpectation } from './planeGuideStatus';
import { planeBusy, planeChoice, planeFacts as facts, planeMemory, planeReadbackPending,
  planeView as view, runPlaneAction, runPlaneProbeAction, planeProbeDraft, openPlaneProbeDraft } from './planeGuideStore';
import type { WsCommand } from './lcnc';
import type { PlaneDefinition } from './planeGuide';

const props = defineProps<{ stage: 'face' | 'zero'; shallow: boolean; wide: boolean; replace: boolean;
  tool: 'probe' | 'mill' | null }>();
const emit = defineEmits<{ (e: 'focusin', event: FocusEvent): void; (e: 'draft', plane: PlaneDefinition | null): void }>();
const fire = useFire(), can = usePermissions(), reasons = usePermissionReasons();
const face = computed(() => props.stage === 'face');
const points = computed(() => facePoints(object(status.value)?.plane_points));
const results = computed(() => localMeasurements(object(status.value)?.plane_results));
const book = computed(() => face.value ? points.value : results.value);
const busy = computed(() => planeBusy.value || planeReadbackPending.value);
const { mode, corner, check, drawing, lower, upper, exit, keepZ, keepXY } = toRefs(planeProbeDraft);
watch([face, results], () => { if (!face.value) openPlaneProbeDraft(); }, { immediate: true });
const selectedFace = ref<FaceSlot | null>(null), selectedLocal = ref<LocalKey | null>(null), repeat = ref(false);
const source = computed<ZeroSource>(() => keepXY.value ? 'z' : mode.value);
const localKeys = computed<LocalKey[]>(() => mode.value === 'corner'
  ? ['corner_x_1', 'corner_x_2', 'corner_y_1', 'corner_y_2'] : ['hole_1', 'hole_2']);
const faceDone = (slot: FaceSlot) => !!points.value && (points.value.valid || points.value.applied) && !points.value.reason
  && points.value.points[slot]?.mark === 'complete';
function localDone(key: LocalKey): boolean {
  const row = results.value?.measurements[key];
  if (!results.value || !(results.value.valid || results.value.applied) || results.value.reason || row?.mark !== 'complete') return false;
  if (key.startsWith('corner_')) return row.corner === corner.value;
  if (key.startsWith('hole_')) {
    const xy = numbers(drawing.value[Number(key.slice(-1)) - 1], 2);
    return !!xy && !!row.drawing && xy.every((v, i) => v === row.drawing![i]);
  }
  return true;
}
const faceSlot = computed<FaceSlot>(() => selectedFace.value ?? points.value?.candidate?.remeasure
  ?? FACE_SLOTS.find(s => (s < 4 || check.value) && !faceDone(s)) ?? 3);
const localKey = computed<LocalKey>(() => selectedLocal.value ?? (!keepZ.value && !localDone('z') ? 'z'
  : !keepXY.value ? localKeys.value.find(k => !localDone(k)) ?? localKeys.value[0]! : 'z'));
const zFirst = computed(() => !face.value && localKey.value === 'z');
const currentExists = computed(() => face.value ? !!points.value?.points[faceSlot.value]
  : !!results.value?.measurements[localKey.value]);
const needsReplacement = computed(() => !overview.value && currentExists.value && (face.value ? points.value?.points[faceSlot.value]?.mark
  : results.value?.measurements[localKey.value]?.mark) !== 'failed');
const done = computed(() => face.value ? FACE_SLOTS.map(faceDone) : localKeys.value.map(localDone));
const next = computed(() => face.value ? faceSlot.value - 1 : overview.value ? -1 : Math.max(0, localKeys.value.indexOf(localKey.value)));
function localLabel(key: LocalKey) {
  return key === 'z' ? 'Z' : key.startsWith('hole_') ? `Hole ${key.slice(-1)}` : `${cornerEdgeName(corner.value, key.split('_')[1] as 'x' | 'y')} · Point ${key.slice(-1)} of 2`;
}
const progress = computed(() => face.value ? faceSlot.value === 4 ? 'Check Point 4' : `Point ${faceSlot.value} of 3` : localLabel(localKey.value));
const stages = computed(() => [{ label: 'Z', kept: keepZ.value, done: localDone('z') },
  ...[0, 1].map(i => ({ label: mode.value === 'corner' ? cornerEdgeName(corner.value, i ? 'y' : 'x') : `Hole ${i + 1}`, kept: keepXY.value,
    done: mode.value === 'corner' ? localKeys.value.slice(i * 2, i * 2 + 2).every(localDone) : localDone(localKeys.value[i]!) }))]);
const expected = computed(() => planeExpectation(facts.value));
const commonWhy = computed(() => !facts.value.fresh || !facts.value.connection || facts.value.recovery === undefined
  || facts.value.plane === undefined || facts.value.active === null ? 'Machine state not read — wait for a fresh status'
    : busy.value ? 'Waiting for machine read-back' : facts.value.settled !== true ? 'Wait for the machine to stand still'
      : facts.value.datumWhy ?? (!face.value && facts.value.recovery ? 'Restore or define a new plane first' : null));
const basisWhy = computed(() => commonWhy.value ?? (!face.value && view.value.marks.align !== 'done' ? 'Align the head first' : null));
const motion = computed(() => probeMotion(confirmedSection('probe'), face.value || zFirst.value));
const settingsText = computed(() => {
  const m = motion.value;
  return m ? `Search ${fmtUnit(m.search_mm, 'mm')} · Lift ${fmtUnit(m.lift_mm, 'mm')} · Feed ${fmtUnit([m.fast_mm_min, m.slow_mm_min, m.return_mm_min].join('/'), 'mm/min')}`
    : 'Probe settings not read';
});
const holeWhy = computed(() => {
  if (face.value || zFirst.value || mode.value !== 'holes') return null;
  const a = numbers(drawing.value[0], 2), b = numbers(drawing.value[1], 2);
  if (!a || !b) return 'Enter both hole positions from the drawing';
  if (a.every((v, i) => v === b[i])) return 'Drawing hole positions must differ';
  const lo = finite(lower.value), hi = finite(upper.value), z = finite(exit.value);
  return lo === null || hi === null || lo <= 0 || hi < lo ? 'Enter the expected diameter range'
    : z === null ? 'Enter the free exit height in the plane' : null;
});
const pointGate = computed(() => face.value ? 'probeCycle' as const : 'planeProbeCycle' as const);
const pointWhy = computed(() => basisWhy.value ?? probeBookWhy(book.value)
  ?? (!face.value && !zFirst.value && !keepZ.value && !localDone('z') ? 'Measure or keep Z first' : null)
  ?? (!can.value[pointGate.value] ? reasons.value[pointGate.value] ?? 'Probing not available' : null)
  ?? (!motion.value ? 'Probe settings not read or invalid — check Probing settings' : holeWhy.value)
  ?? (needsReplacement.value && !repeat.value ? 'Choose Replace Point to measure this contact again' : null));
const candidate = computed(() => face.value ? null : results.value?.candidates[source.value] ?? null);
const choices = computed(() => ({ x: keepXY.value ? 'KEEP' as const : 'measured' as const,
  y: keepXY.value ? 'KEEP' as const : 'measured' as const, z: keepZ.value ? 'KEEP' as const : 'measured' as const,
  yaw: keepXY.value ? 'KEEP' as const : 'measured' as const }));
const faceReady = computed(() => points.value?.valid === true && !!points.value.candidate?.plane
  && [1, 2, 3].every(s => faceDone(s as FaceSlot)) && (!check.value || faceDone(4)));
const commitWhy = computed(() => basisWhy.value ?? (keepZ.value && keepXY.value ? null : probeBookWhy(results.value)
  ?? (!results.value ? 'Measure the chosen components first' : candidate.value?.reason
    ?? (!keepZ.value && !localDone('z') || !keepXY.value && !localKeys.value.every(localDone) ? 'Measure the chosen components first'
      : Object.entries(choices.value).some(([k, choice]) => choice === 'measured' && candidate.value?.values[k as 'x' | 'y' | 'z' | 'yaw'] == null)
        ? 'Measured values not read — wait for a fresh status' : null))));
const defineWhy = computed(() => commonWhy.value ?? probeBookWhy(points.value)
  ?? (!faceReady.value ? points.value?.candidate?.reason ?? 'Measure three spread-out points first' : null));
const viewerDraft = computed(() => face.value && defineWhy.value === null && faceReady.value ? points.value?.candidate?.plane ?? null : null);
watch(() => JSON.stringify(viewerDraft.value), () => emit('draft', viewerDraft.value), { immediate: true });
onBeforeUnmount(() => emit('draft', null));
const finishWhy = computed(() => (face.value ? defineWhy.value : commitWhy.value)
  ?? (face.value ? !can.value.twpDefine ? reasons.value.twpDefine ?? 'Definition not available' : null
    : keepZ.value && keepXY.value ? null : !can.value.planeResultCommit ? reasons.value.planeResultCommit ?? 'Commit not available' : null));
const ready = computed(() => face.value ? faceReady.value : keepZ.value && keepXY.value || !!candidate.value
  && (keepZ.value || localDone('z')) && (keepXY.value || localKeys.value.every(localDone)));
const overview = computed(() => !face.value && ready.value && selectedLocal.value === null);
const resetWhy = computed(() => commonWhy.value ?? view.value.resetResultsWhy
  ?? (!book.value ? 'No measurements to reset' : book.value.running !== false ? 'Stop the measurement first' : null));
const instruction = computed(() => face.value ? `${faceSlot.value > 1 ? 'Raise Z, then jog' : 'Jog'} above point ${faceSlot.value}, then hold.`
  : zFirst.value ? 'Jog above the face for local Z, then hold.' : mode.value === 'holes' ? `Jog inside hole ${localKey.value.slice(-1)}, at probing depth, then hold.`
    : `Jog beside the ${cornerEdgeName(corner.value, localKey.value.split('_')[1] as 'x' | 'y').toLowerCase()}, below the face, then hold.`);
const note = computed(() => (ready.value ? finishWhy.value : pointWhy.value)
  ?? (planeMemory.value.failure?.step === props.stage ? planeMemory.value.failure.reason : null));
// The Store revokes the source/plane-bound draft, including KEEP. Consent
// to overwrite a valid point and manual navigation stay local to this panel.
watch(() => `${facts.value.connection?.session}:${facts.value.connection?.planeSession}:${JSON.stringify(facts.value.plane)}`, () => {
  repeat.value = false; selectedFace.value = selectedLocal.value = null;
});
watch([mode, corner, check, selectedFace, selectedLocal], () => { repeat.value = false; });
watch(mode, () => { selectedLocal.value = null; });
watch(keepZ, keep => { if (keep && selectedLocal.value === 'z') selectedLocal.value = null; });
watch(keepXY, keep => { if (keep && selectedLocal.value !== 'z') selectedLocal.value = null; });
watch(() => book.value?.revision, () => { selectedFace.value = selectedLocal.value = null; repeat.value = false; });
function selectPoint(value: string | number | undefined) {
  if (face.value) selectedFace.value = FACE_SLOTS.find(s => String(s) === String(value)) ?? null;
  else selectedLocal.value = ['z', ...localKeys.value].find(k => k === value) as LocalKey | undefined ?? null;
}
async function probe() {
  if (pointWhy.value || !motion.value) return;
  if (face.value) {
    const p = points.value;
    await runPlaneProbeAction(fire, { cmd: 'twp_face_point', slot: faceSlot.value, ...motion.value,
      ...(p ? { collection_id: p.id, expected_revision: p.revision } : {}), ...(currentExists.value ? { replace: true } : {}) });
  } else if (expected.value) {
    const r = results.value, key = localKey.value;
    const fields = key === 'z' ? { kind: 'z' as const } : key.startsWith('corner_')
      ? { kind: 'corner_contact' as const, corner: corner.value, edge: key.split('_')[1] as 'x' | 'y', slot: Number(key.slice(-1)) as 1 | 2 }
      : { kind: 'hole' as const, hole: Number(key.slice(-1)) as 1 | 2, drawing_xy: numbers(drawing.value[Number(key.slice(-1)) - 1], 2) as [number, number],
        diameter_min_mm: finite(lower.value)!, diameter_max_mm: finite(upper.value)!, exit_z_mm: finite(exit.value)! };
    const command: Extract<WsCommand, { cmd: 'twp_plane_measure' }> = { cmd: 'twp_plane_measure', expected_plane: expected.value,
      ...fields, ...motion.value, ...(r ? { result_id: r.id, expected_revision: r.revision } : {}), ...(currentExists.value ? { replace: true } : {}) };
    await runPlaneProbeAction(fire, command);
  }
}
async function finish() {
  if (finishWhy.value) return;
  if (face.value && points.value?.candidate?.plane) {
    const p = points.value;
    await runPlaneAction(fire, { cmd: 'twp_define_points', collection_id: p.id, expected_revision: p.revision,
      ...(props.replace && expected.value ? { replace: true, expected_plane: expected.value } : {}) }, 'twpDefine', 'face', p.candidate!.plane!);
  } else if (expected.value) {
    if (keepZ.value && keepXY.value && facts.value.plane) planeChoice({ type: 'keepPlaneZero', expected: facts.value.plane });
    else if (results.value) await runPlaneAction(fire, { cmd: 'twp_result_commit', result_id: results.value.id,
      expected_revision: results.value.revision, source: source.value, choices: choices.value,
      expected_plane: expected.value }, 'planeResultCommit', 'zero');
  }
}
async function reset() {
  if (resetWhy.value || !book.value) return;
  if (face.value) await runPlaneProbeAction(fire, { cmd: 'twp_points_reset', collection_id: book.value.id, expected_revision: book.value.revision });
  else await runPlaneProbeAction(fire, { cmd: 'twp_results_reset', result_id: book.value.id, expected_revision: book.value.revision });
}
const actionKey = computed(() => JSON.stringify([props.stage, book.value?.id, book.value?.revision, faceSlot.value, localKey.value,
  mode.value, corner.value, drawing.value, lower.value, upper.value, exit.value, motion.value, repeat.value, expected.value,
  facts.value.connection, status.value?.data?.joint_commanded_pos]));
</script>

<template>
  <div class="probePanel stack-controls">
    <div class="guideBody stack-controls scroll-thin" @focusin="emit('focusin', $event)">
      <div v-if="!face" class="row-controls progressRow" :class="{ resultProgress: overview && mode === 'holes' }" aria-label="Plane zero progress">
        <span v-for="(part, index) in stages" :key="part.label" :class="{ 'row-controls': overview && mode === 'holes' }" :data-mark="part.kept ? 'kept' : part.done ? 'done' : 'todo'">{{ part.kept ? 'KEEP' : part.done ? '✓' : '○' }} {{ part.label }}
          <template v-if="overview && mode === 'holes' && index > 0">
            <span v-for="(axis, i) in ['X', 'Y']" :key="axis" class="progressValue text-muted" data-drawing-value>{{ axis }} {{ fmtUnit(fmtCoord(finite(drawing[index - 1]?.[i])), 'mm') }}</span>
          </template>
        </span>
      </div>
      <PlaneProbePicture :stage="stage" :shallow="shallow" :wide="wide" :busy="busy" :progress="progress" :tool="tool"
        :overview="overview" :completed="!face && ready"
        :search-mm="ready && !repeat ? null : motion?.search_mm ?? null"
        :next="next" :done="done" :z-first="zFirst" v-model="mode" v-model:corner="corner" v-model:check="check"
        v-model:drawing="drawing" v-model:lower="lower" v-model:upper="upper" v-model:exit="exit">
        <template #progress>
        <MachineSelect gate="planeDraft" :disabled="busy" aria-label="Contact to probe" :model-value="face ? String(faceSlot) : overview ? '' : localKey" @update:model-value="selectPoint">
          <option v-if="!face && ready" value="">Choose a point</option>
          <template v-if="face"><option v-for="s in FACE_SLOTS.filter(s => s < 4 || check)" :key="s" v-memo="[s, faceDone(s)]" :value="String(s)">{{ faceDone(s) ? '✓ ' : '' }}{{ s === 4 ? 'Check Point 4' : `Point ${s} of 3` }}</option></template>
          <template v-else><option v-for="k in ['z', ...localKeys] as LocalKey[]" :key="k" v-memo="[k, localDone(k), localLabel(k)]" :value="k">{{ localDone(k) ? '✓ ' : '' }}{{ localLabel(k) }}</option></template>
        </MachineSelect>
        </template>
      </PlaneProbePicture>
      <div v-if="needsReplacement || !face" class="row-controls recordChoices">
        <MachineToggle v-if="needsReplacement" gate="planeDraft" :disabled="busy" v-model="repeat" label="Replace Point" />
        <template v-if="!face"><MachineToggle gate="planeDraft" :disabled="busy" v-model="keepZ" label="Keep Existing Z" />
          <MachineToggle gate="planeDraft" :disabled="busy" v-model="keepXY" label="Keep Existing XY + Direction" /></template>
      </div>
      <div v-if="face && points?.candidate" class="row-controls recordValues">
        <span v-if="points.candidate.reason" class="warn">{{ points.candidate.reason }}</span>
        <span v-if="points.candidate.remeasure">Repeat Point {{ points.candidate.remeasure }}</span>
        <span v-if="points.candidate.tilt !== null">Tilt · {{ fmtCoord(points.candidate.tilt, 'A') }}</span>
        <span v-if="points.candidate.fourthDistance !== null">Point 4 distance · {{ fmtUnit(fmtCoord(points.candidate.fourthDistance), 'mm') }}</span>
      </div>
      <div v-else-if="!face && (candidate || keepZ || keepXY)" class="resultBlock stack-tight">
        <div class="resultMeta row-controls text-muted">
          <span>Change from current plane zero</span>
          <span v-if="candidate?.squareness !== null && candidate?.squareness !== undefined">Squareness · {{ fmtCoord(candidate.squareness, 'A') }}</span>
          <span v-if="candidate?.spacingError !== null && candidate?.spacingError !== undefined">Spacing error · {{ fmtUnit(fmtCoord(candidate.spacingError), 'mm') }}</span>
        </div>
        <div class="resultValues">
          <span v-for="axis in ['x', 'y', 'z', 'yaw'] as const" :key="axis" class="resultItem row-controls" :data-result="axis">
            <span class="text-muted">{{ axis === 'yaw' ? 'Direction' : axis.toUpperCase() }}</span>
            <span class="resultNumber">{{ choices[axis] === 'KEEP' ? 'KEEP' : axis === 'yaw' ? fmtCoord(candidate?.values[axis], 'A') : fmtUnit(fmtCoord(candidate?.values[axis]), 'mm') }}</span>
          </span>
        </div>
      </div>
      <div v-if="!overview" class="text-muted probeSettings" aria-label="Probe settings">{{ settingsText }}</div>
    </div>
    <div class="guideActions stack-tight">
      <div class="row-controls" :class="{ 'statusNote warn': note }"><span :role="note ? 'status' : undefined">{{ note ?? (ready && !repeat ? 'No axis moves. G54 stays.' : instruction) }}</span><HelpIcon label="Probe sequence">Choose points well apart. No automatic move between points. Hold starts one cycle; use Abort to stop.</HelpIcon></div>
      <div class="probeActions">
        <MachineBtn v-if="book" type="planeMeasureReset" :disabled="resetWhy !== null" :reason="resetWhy ?? undefined" :hold-key="actionKey" @click="reset">{{ face ? 'Reset Points' : 'Reset Results' }}</MachineBtn>
        <MachineBtn v-if="ready && !repeat" :type="face ? 'planeDefine' : keepZ && keepXY ? 'guideNext' : 'planeRestore'" :disabled="finishWhy !== null" :reason="finishWhy ?? undefined" @click="finish">{{ face ? replace ? 'Replace Plane' : 'Define Plane' : keepZ && keepXY ? 'Keep Plane Zero' : 'Use Measured Zero' }}</MachineBtn>
        <MachineBtn v-else :type="face ? 'planeFaceProbe' : 'planeProbe'" :disabled="pointWhy !== null" :reason="pointWhy ?? undefined" :hold-key="actionKey" @click="probe">Probe Point</MachineBtn>
      </div>
    </div>
  </div>
</template>

<style scoped>
.probePanel { flex: 1; min-height: 0; }
.guideBody { flex: 1; min-height: 0; overflow-y: auto; }
.guideActions { flex: none; }
.recordChoices, .recordValues { flex-wrap: wrap; flex: none; }
.progressRow { justify-content: space-between; flex: none; }
.resultValues { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--gap-controls); flex: none; }
.resultBlock { flex: none; }
.resultMeta { justify-content: space-between; flex-wrap: wrap; }
.resultItem { flex-wrap: wrap; }
.resultNumber { white-space: nowrap; }
.resultProgress { display: grid; grid-template-columns: max-content repeat(2, minmax(0, 1fr)); gap: var(--gap-controls); }
.resultProgress > span { flex-wrap: wrap; }
.progressValue { white-space: nowrap; }
.probeSettings { flex: none; }
.probeActions { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(max-content, 1fr); gap: var(--gap-controls); }
</style>
