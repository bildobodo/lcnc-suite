<script setup lang="ts">
// Instruction picture, not workpiece geometry. Marks come from published
// contacts; the illustration never supplies a coordinate to a command.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import ChoiceGroup from './ChoiceGroup.vue';
import FormField from './FormField.vue';
import MachineInput from './MachineInput.vue';
import MachineToggle from './MachineToggle.vue';
import MachineSelect from './MachineSelect.vue';
import ToolGlyph from './ToolGlyph.vue';
import { fmtUnit } from './format';
import type { PlaneCorner } from './planeProbe';
import { camera, cross3, dot3, fitPlanePicture, glyphAngle, guideArrow, planeLabel, projectPlane, sub3, type Rect, type V2, type V3 } from './planeGraphic';

const props = defineProps<{ shallow?: boolean; wide?: boolean; stage: 'face' | 'zero';
  next: number; done: readonly boolean[]; zFirst: boolean; progress: string; busy: boolean; tool: 'probe' | 'mill' | null;
  searchMm: number | null; overview: boolean; completed: boolean }>();
const mode = defineModel<'corner' | 'holes'>({ default: 'corner' });
const corner = defineModel<PlaneCorner>('corner', { required: true });
const check = defineModel<boolean>('check', { required: true });
const drawing = defineModel<(number | string | null)[][]>('drawing', { required: true });
const lower = defineModel<number | string | null>('lower', { required: true });
const upper = defineModel<number | string | null>('upper', { required: true });
const exit = defineModel<number | string | null>('exit', { required: true });
const face = computed(() => props.stage === 'face');
const host = ref<HTMLElement | null>(null), width = ref(450), height = ref(270);
const font = ref(16);
const choiceSizes = ref<V2[]>([]);
let observer: ResizeObserver | null = null;
onMounted(() => {
  observer = new ResizeObserver(([e]) => { if (e) {
    width.value = e.contentRect.width; height.value = e.contentRect.height;
    const text = host.value?.querySelector('text');
    if (text) font.value = parseFloat(getComputedStyle(text).fontSize);
    choiceSizes.value = [...(host.value?.querySelectorAll<HTMLElement>('.choice') ?? [])].map(el => [el.offsetWidth, el.offsetHeight]);
  } });
  observer.observe(host.value!);
});
onBeforeUnmount(() => observer?.disconnect());
watch(mode, () => { void nextTick(() => { const body = host.value?.closest('.guideBody'); if (body) body.scrollTop = 0; }); });
const corners = computed(() => [
  { value: 'back_left', label: 'Back Left', gate: 'planeDraft' as const },
  { value: 'back_right', label: 'Back Right', gate: 'planeDraft' as const },
  { value: 'front_left', label: 'Front Left', gate: 'planeDraft' as const },
  { value: 'front_right', label: 'Front Right', gate: 'planeDraft' as const },
].map(c => ({ ...c, disabled: props.busy })));
const normal: V3 = [0, -Math.sin(Math.PI / 9), Math.cos(Math.PI / 9)];
const local = (x: number, y: number, z = 0): V3 => [x, y * normal[2] - z * Math.sin(Math.PI / 9), 35 + y * Math.sin(Math.PI / 9) + z * normal[2]];
const top = [local(0, 0), local(70, 0), local(70, 60), local(0, 60)];
const bottom: V3[] = top.map(([x, y]) => [x, y, 0]);
const table: V3[] = [[-15, -14, -3], [85, -14, -3], [85, 72, -3], [-15, 72, -3]];
const facePoints = [local(12, 10), local(58, 12), local(44, 47), local(20, 42)];
const nextFace = computed(() => Math.max(0, props.next));
const contactXY = computed(() => {
  const right = corner.value.endsWith('right'), back = corner.value.startsWith('back');
  return [[right ? 56 : 14, back ? 60 : 0], [right ? 20 : 50, back ? 60 : 0],
    [right ? 70 : 0, back ? 46 : 14], [right ? 70 : 0, back ? 16 : 44]] as V2[];
});
const contacts = computed(() => contactXY.value.map(([x, y]) => local(x, y, -6)));
const toolPlace = computed<V3>(() => face.value ? (() => {
  const p = facePoints[nextFace.value]!; return [p[0], p[1], p[2] + 8] as V3;
})() : props.zFirst ? local(35, 30, 12)
  : mode.value === 'holes' ? local(props.next === 0 ? 20 : 60, 12, -6)
    : (() => {
      const [x, y] = contactXY.value[Math.max(0, props.next)]!;
      const edgeX = props.next < 2;
      return local(x + (edgeX ? 0 : corner.value.endsWith('right') ? 8 : -8),
        y + (edgeX ? corner.value.startsWith('back') ? 8 : -8 : 0), -6);
    })());
const searching = computed(() => props.next >= 0 && props.searchMm !== null && Number.isFinite(props.searchMm) && props.searchMm > 0);
const room = computed(() => [face.value ? 8 : mode.value === 'corner' ? 48 : 24, searching.value ? font.value + 12 : 6]);
// ToolGlyph's 44 × 116 silhouette shares the stock's geometric scale.
// Only type and strokes retain their page size.
const toolAngle = computed(() => glyphAngle(face.value ? [0, 0, 1] : normal));
const toolCorners = computed(() => {
  const p = projectPlane(toolPlace.value), a = toolAngle.value * Math.PI / 180, c = Math.cos(a), s = Math.sin(a);
  const tip = face.value ? 0 : 8;
  return [[-22, tip - 116], [22, tip - 116], [22, tip], [-22, tip]].map(([x, y]) =>
    [p[0] + .2 * (x! * c - y! * s), p[1] + .2 * (x! * s + y! * c)] as V2);
});
const fit = computed(() => fitPlanePicture([...top, ...bottom, ...table].map(v => ({ at: projectPlane(v) }))
  .concat(props.tool && props.next >= 0 ? toolCorners.value.map(at => ({ at })) : []),
  width.value - 2 * room.value[0]!, height.value - room.value[1]! - 6, 8));
const at2 = (p: V2): V2 => [p[0] * fit.value.gain + fit.value.x + room.value[0]!, p[1] * fit.value.gain + fit.value.y + room.value[1]!];
const at = (v: V3) => at2(projectPlane(v));
const toolScale = computed(() => .2 * fit.value.gain);
const contactRadius = computed(() => 2 * fit.value.gain);
const poly = (vs: V3[]) => vs.map(v => at(v).join(',')).join(' ');
const faces = [
  ...bottom.map((v, i) => ({ id: String(i), vertices: [v, bottom[(i + 1) % 4]!, top[(i + 1) % 4]!, top[i]!] })),
  { id: 'top', vertices: top },
].filter(f => dot3(cross3(sub3(f.vertices[1]!, f.vertices[0]!), sub3(f.vertices[2]!, f.vertices[0]!)), camera) > 0);
// The holes illustrate the sequence; entered drawing values remain separate.
const holeCenters = [local(20, 12), local(60, 12)];
const holeLabels = computed(() => holeCenters.map((c, i) => {
  const p = at(c), xs = [...top, ...bottom, ...table].map(v => at(v)[0]!);
  const gap = Math.max(font.value * .7, 6 * fit.value.gain);
  return { p, x: i === 0 ? Math.min(...xs) - gap : Math.max(...xs) + gap, y: p[1]! + font.value * .25 };
}));
const rings = holeCenters.map(c => Array.from({ length: 33 }, (_, i) => {
  const a = i * Math.PI / 16;
  return [c[0] + 6 * Math.cos(a), c[1] + 6 * Math.sin(a) * normal[2], c[2] + 6 * Math.sin(a) * Math.sin(Math.PI / 9)] as V3;
}));
const toolAt = computed(() => at(toolPlace.value));
const faceLabels = computed(() => {
  const corners = toolCorners.value.map(at2), pad = 2;
  const occupied: Rect[] = [{ left: Math.min(...corners.map(p => p[0])) - pad,
    right: Math.max(...corners.map(p => p[0])) + pad, top: Math.min(...corners.map(p => p[1])) - pad,
    bottom: Math.max(...corners.map(p => p[1])) + pad }, ...facePoints.map(point => {
      const p = at(point), r = contactRadius.value + pad;
      return { left: p[0] - r, right: p[0] + r, top: p[1] - r, bottom: p[1] + r };
    })];
  const segments = faces.flatMap(f => f.vertices.map((v, i) => [at(v), at(f.vertices[(i + 1) % f.vertices.length]!)]));
  return facePoints.map(point => {
    const p = at(point);
    return planeLabel([p[0] + 6 * fit.value.gain, p[1] + 3 * fit.value.gain], segments, occupied,
      width.value, height.value, font.value, { at: p, radius: Math.hypot(width.value, height.value), padding: 4, top: room.value[1]! });
  });
});
const labels = computed(() => [3, 2, 0, 1].map((index, i) => {
  const p = at(top[index]!);
  return { p, x: Math.max(6, Math.min(width.value - 108, p[0]! + (i % 2 ? 10 : -105))),
    y: Math.max(room.value[1]!, Math.min(height.value - 45, p[1]! + (i < 2 ? -45 : 10))) };
}));
const labelStyle = computed(() => Object.fromEntries(labels.value.flatMap((p, i) => [[`--c${i}x`, p.x+'px'], [`--c${i}y`, p.y+'px']])));
const searchEnd = computed(() => face.value ? facePoints[nextFace.value]! : props.zFirst ? local(35, 30)
  : mode.value === 'holes' ? local((props.next === 0 ? 20 : 60) - 6, 12, -6) : contacts.value[Math.max(0, props.next)]!);
const arrow = computed(() => {
  const from = at(toolPlace.value), to = at(searchEnd.value);
  return guideArrow(from, to, Math.min(11, Math.hypot(to[0] - from[0], to[1] - from[1]) * .45));
});
const searchText = computed(() => `≤ ${fmtUnit(props.searchMm!, 'mm')}`);
const searchHalf = computed(() => searchText.value.length * font.value * .34 + 4);
const searchLabel = computed(() => {
  if (!searching.value) return null;
  const from = at(toolPlace.value), to = at(searchEnd.value), pad = 4;
  const middle: V2 = [(from[0] + to[0]) / 2, (from[1] + to[1]) / 2];
  const points = face.value ? facePoints : mode.value === 'corner' ? contacts.value : holeCenters;
  const occupied: Rect[] = points.map(point => {
    const p = at(point), r = contactRadius.value + pad;
    return { left: p[0] - r, right: p[0] + r, top: p[1] - r, bottom: p[1] + r };
  });
  if (props.tool) {
    const corners = toolCorners.value.map(at2);
    occupied.push({ left: Math.min(...corners.map(p => p[0])) - pad, right: Math.max(...corners.map(p => p[0])) + pad,
      top: Math.min(...corners.map(p => p[1])) - pad, bottom: Math.max(...corners.map(p => p[1])) + pad });
  }
  if (face.value) for (const p of faceLabels.value) {
    if (p) occupied.push({ left: p[0] - font.value * .65, right: p[0] + font.value * .65,
      top: p[1] - font.value, bottom: p[1] + font.value * .3 });
  } else if (mode.value === 'corner') {
    occupied.push(...labels.value.map((p, i) => ({ left: p.x - pad, right: p.x + (choiceSizes.value[i]?.[0] ?? 100) + pad,
      top: p.y - pad, bottom: p.y + (choiceSizes.value[i]?.[1] ?? 40) + pad })));
  } else {
    occupied.push(...holeLabels.value.map((p, i) => ({ left: p.x - (i === 0 ? font.value : 0) - pad,
      right: p.x + (i === 0 ? 0 : font.value) + pad, top: p.y - font.value - pad, bottom: p.y + pad })));
  }
  return planeLabel(middle, [[from, to]], occupied, width.value, height.value, font.value,
    { at: middle, radius: Math.hypot(width.value, height.value), padding: pad, top: pad, halfWidth: searchHalf.value, closestTo: middle });
});
</script>

<template>
  <div class="probePreview stack-controls">
    <div class="inputPicture" :class="{ facePicture: face, holesPicture: !face && mode === 'holes' && !overview, shallow, wide, probeOverview: overview }">
      <div ref="host" class="drawingArea">
        <svg :viewBox="`0 0 ${width} ${height}`" role="img" :aria-label="face ? 'Probe points on the tilted face' : mode === 'corner' ? 'Choose the outside corner on the workpiece' : 'Drawing positions of the two holes'">
          <polygon class="table" :points="poly(table)" />
          <polygon v-for="f in faces" :key="f.id" class="stock" :points="poly(f.vertices)" />
          <template v-if="face">
            <g v-for="(p, i) in facePoints" :key="i" :data-contact="i + 1" :class="{ next: i === next && (i < 3 || check), done: done[i], optional: i === 3 && !check }">
              <circle :cx="at(p)[0]" :cy="at(p)[1]" :r="contactRadius" class="contact" />
              <text v-if="faceLabels[i]" class="faceNumber" text-anchor="middle" :x="faceLabels[i]![0]" :y="faceLabels[i]![1]">{{ i + 1 }}</text>
            </g>
          </template>
          <template v-else-if="mode === 'corner'">
            <path v-for="(p, i) in labels" :key="i" class="leader" :d="`M${p.p}L${Math.max(p.x, Math.min(p.x + 100, p.p[0]!))},${Math.max(p.y, Math.min(p.y + 40, p.p[1]!))}`" />
            <g v-for="(p, i) in contacts" :key="i" :data-contact="i + 1" :class="{ next: !zFirst && i === next, done: done[i] }">
              <circle :cx="at(p)[0]" :cy="at(p)[1]" :r="contactRadius" class="contact" />
            </g>
          </template>
          <template v-else>
            <polygon v-for="(ring, i) in rings" :key="i" class="hole" :data-contact="i + 1" :class="{ nextHole: !zFirst && i === next, doneHole: done[i] }" :points="poly(ring)" />
            <template v-for="(p, i) in holeCenters" :key="i"><circle v-if="done[i]" :cx="at(p)[0]" :cy="at(p)[1]" :r="1.2 * fit.gain" class="doneBore" /></template>
            <g v-for="(label, i) in holeLabels" :key="i">
              <path class="leader" :d="`M${label.p[0]! + (i === 0 ? -8 : 8)},${label.p[1]}L${label.x + (i === 0 ? 4 : -4)},${label.y - 4}`" />
              <text class="holeNumber" :text-anchor="i === 0 ? 'end' : 'start'" :x="label.x" :y="label.y">{{ i + 1 }}</text>
            </g>
          </template>
          <g v-if="searching" data-probe-search>
            <template v-if="searchLabel">
              <rect class="searchPlate" :x="searchLabel[0] - searchHalf" :y="searchLabel[1] - font" :width="2 * searchHalf" :height="font * 1.3" />
              <text :x="searchLabel[0]" :y="searchLabel[1]" text-anchor="middle">{{ searchText }}</text>
            </template>
            <path class="motion" :d="arrow" />
          </g>
          <g v-if="props.tool && next >= 0" class="exampleTool" :transform="`translate(${toolAt}) rotate(${toolAngle})`"><ToolGlyph :kind="props.tool" :x="0" :tip="face ? 0 : 8 * toolScale" :scale="toolScale" /></g>
        </svg>
        <ChoiceGroup v-if="!face && mode === 'corner'" class="cornerChoices" :style="labelStyle" :options="corners" :model-value="corner" label="Outside corner"
          activation="auto" :columns="2" fill @choose="corner = $event as PlaneCorner" />
      </div>
      <div v-if="face" class="row-controls pictureFields faceFields">
        <slot name="progress"><b>{{ progress }}</b></slot>
        <MachineToggle gate="planeDraft" v-model="check" :disabled="busy" label="Check point 4" />
      </div>
      <div v-else-if="mode === 'corner' || overview" class="pictureFields row-controls zeroMethod">
        <slot name="progress"><b>{{ progress }}</b></slot>
        <MachineSelect gate="planeDraft" :disabled="busy" aria-label="Plane zero method" v-model="mode">
          <option value="corner">Outside Corner</option><option value="holes">Two Holes</option>
        </MachineSelect>
      </div>
      <template v-else>
        <div class="pictureFields limitsFields formGrid three">
          <FormField label="Ø min" unit="mm" v-slot="{ input }"><MachineInput v-bind="input" gate="planeDraft" type="number" v-model.number="lower" :disabled="busy" /></FormField>
          <FormField label="Ø max" unit="mm" v-slot="{ input }"><MachineInput v-bind="input" gate="planeDraft" type="number" v-model.number="upper" :disabled="busy" /></FormField>
          <FormField label="Exit Z" unit="mm" v-slot="{ input }"><MachineInput v-bind="input" gate="planeDraft" type="number" v-model.number="exit" :disabled="busy" /></FormField>
          <MachineSelect class="methodSelect" gate="planeDraft" :disabled="busy" aria-label="Plane zero method" v-model="mode">
            <option value="corner">Outside Corner</option><option value="holes">Two Holes</option>
          </MachineSelect>
          <div v-if="completed" class="methodSelect"><slot name="progress"><b>{{ progress }}</b></slot></div>
        </div>
        <div class="pictureFields drawingFields">
          <template v-for="(point, n) in drawing" :key="n">
            <FormField v-for="(axis, i) in ['X', 'Y']" :key="axis" :label="`Hole ${n + 1} ${axis}`" unit="mm" v-slot="{ input }">
              <MachineInput v-bind="input" gate="planeDraft" type="number" v-model.number="point[i]" :disabled="busy" />
            </FormField>
          </template>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.probePreview { flex: 1 0 auto; }
.inputPicture { display: flex; flex-direction: column; flex: 1; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg); }
.drawingArea { width: 100%; min-height: 164px; flex: 1 0 164px; position: relative; }
.holesPicture .drawingArea { min-height: 140px; flex-basis: 140px; }
.facePicture .drawingArea { min-height: 140px; flex-basis: 140px; }
.probeOverview .drawingArea { min-height: 140px; flex-basis: 140px; }
svg { width: 100%; height: 100%; position: absolute; inset: 0; stroke-linecap: round; stroke-linejoin: round; }
text { fill: var(--fg); font-size: var(--fs-base); font-family: var(--font-sans); }
.table { fill: var(--panel); stroke: var(--fg-muted); }
.stock { fill: var(--pic-stock); stroke: var(--fg); stroke-width: 1.5; }
.hole { fill: var(--bg); stroke: var(--fg); stroke-width: 1.5; }
.leader { fill: none; stroke: var(--fg-muted); stroke-dasharray: 3 4; }
.doneBore { fill: var(--fg); }
.nextHole { stroke: var(--accent); stroke-width: 3; }
.contact { fill: var(--bg); stroke: var(--fg); stroke-width: 1.5; }
.done .contact { fill: var(--fg); }
.next .contact { fill: var(--accent); stroke: var(--accent); stroke-width: 3; }
.optional .contact { stroke-dasharray: 2 3; }
.motion { fill: none; stroke: var(--info-text); stroke-width: 2; }
[data-probe-search] text { fill: var(--info-text); }
.searchPlate { fill: var(--bg); }
.cornerChoices { position: absolute; inset: 0; pointer-events: none; }
.cornerChoices :deep(.choice) { position: absolute; pointer-events: auto; }
.cornerChoices :deep(.choice:nth-child(1)) { left: var(--c0x); top: var(--c0y); }
.cornerChoices :deep(.choice:nth-child(2)) { left: var(--c1x); top: var(--c1y); }
.cornerChoices :deep(.choice:nth-child(3)) { left: var(--c2x); top: var(--c2y); }
.cornerChoices :deep(.choice:nth-child(4)) { left: var(--c3x); top: var(--c3y); }
.pictureFields { --form-col-min: var(--form-inline-w); padding: var(--gap-controls); flex: none; }
.faceFields { justify-content: space-between; flex-wrap: wrap; }
.zeroMethod { justify-content: space-between; flex-wrap: wrap; }
.methodSelect { grid-column: 1 / -1; }
.drawingFields { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--gap-controls); }
.holesPicture.wide { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr); grid-template-rows: minmax(140px, 1fr) auto; }
.holesPicture.wide .limitsFields { align-content: center; }
.holesPicture.wide .drawingFields { grid-column: 1 / -1; padding-top: 0; }
.holesPicture.wide .drawingArea { height: 100%; flex: none; }
.holesPicture.shallow { display: flex; }
.holesPicture.shallow .drawingFields { order: -2; padding-top: var(--gap-controls); }
.holesPicture.shallow .limitsFields { order: -1; }
</style>
