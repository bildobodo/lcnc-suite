<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import ToolGlyph from './ToolGlyph.vue';
import type { PlaneDefinition } from './planeGuide';
import { add3, camera, cross3, dot3, glyphAngle, guideArrow, planeLabel, projectPlane, scale3, sub3, tableTurn, type Rect, type V2, type V3 } from './planeGraphic';

const props = defineProps<{ label: string; plane: PlaneDefinition | null; tableA: number | null;
  draft?: boolean; datum?: boolean; tool: 'probe' | 'mill' | null; headNormal: V3 | null }>();
const host = ref<HTMLElement | null>(null), width = ref(480), height = ref(280), font = ref(14), id = useId();
let observer: ResizeObserver | null = null;
onMounted(() => {
  observer = new ResizeObserver(([e]) => {
    if (!e) return;
    width.value = e.contentRect.width; height.value = e.contentRect.height;
    font.value = parseFloat(getComputedStyle(host.value!).getPropertyValue('--fs-base')) || parseFloat(getComputedStyle(host.value!).fontSize);
  });
  observer.observe(host.value!);
});
onBeforeUnmount(() => observer?.disconnect());
const turn = (p: V3) => tableTurn(p, props.tableA ?? 0);
const base: V3[] = [[0, 0, 0], [70, 0, 0], [70, 60, 0], [0, 60, 0]];
// Same illustrative blank as the approved pictures. Its shape is not a
// claim about the loaded machine model or the operator's workpiece.
const top: V3[] = base.map(([x, y]) => [x, y, 35 + Math.tan(Math.PI / 9) * y]);
const table: V3[] = [[-14, -12, -3], [85, -12, -3], [85, 72, -3], [-14, 72, -3]];
const origin = computed<V3>(() => props.datum || !props.plane ? [0, 0, 0] : props.plane.origin as V3);
const columns = computed<V3[]>(() => props.datum || !props.plane ? [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
  : [0, 1, 2].map(i => props.plane!.rotation.map(row => row[i]!) as unknown as V3));
const axes = computed(() => columns.value.map(v => add3(origin.value, scale3(v, 28))));
const corners = computed(() => [[-10, -10], [80, -10], [80, 68], [-10, 68]].map(([x, y]) =>
  add3(origin.value, add3(scale3(columns.value[0]!, x!), scale3(columns.value[1]!, y!)))));
const all = computed(() => [...base, ...top, ...table, ...axes.value, origin.value, ...(props.plane && !props.datum ? corners.value : [])].map(turn));
const fit = computed(() => {
  const p = all.value.map(projectPlane), xs = p.map(v => v[0]), ys = p.map(v => v[1]);
  const left = Math.min(...xs), right = Math.max(...xs), above = Math.min(...ys), below = Math.max(...ys);
  const gain = Math.max(.01, Math.min((width.value - 80) / (right - left), (height.value - 84) / (below - above)));
  return { gain, x: (width.value - (right - left) * gain) / 2 - left * gain,
    y: 55 + (height.value - 70 - (below - above) * gain) / 2 - above * gain };
});
const p = (v: V3): V2 => { const q = projectPlane(turn(v)); return [fit.value.x + q[0] * fit.value.gain, fit.value.y + q[1] * fit.value.gain]; };
const polygon = (vs: V3[]) => vs.map(v => p(v).join(',')).join(' ');
const faces = computed(() => [
  ...base.map((v, i) => ({ id: String(i), vertices: [v, base[(i + 1) % 4]!, top[(i + 1) % 4]!, top[i]!] })),
  { id: 'top', vertices: top },
].filter(f => dot3(cross3(sub3(turn(f.vertices[1]!), turn(f.vertices[0]!)), sub3(turn(f.vertices[2]!), turn(f.vertices[0]!))), camera) > 1e-9)
  .sort((a, b) => dot3(turn(a.vertices[0]!), camera) - dot3(turn(b.vertices[0]!), camera)));
const labels = computed(() => {
  const shapes = [table, ...faces.value.map(f => f.vertices), ...(props.plane && !props.datum ? [corners.value] : [])];
  const segments = shapes.flatMap(vs => vs.map((v, i) => [p(v), p(vs[(i + 1) % vs.length]!)]));
  const ends = axes.value.map(p), start = p(origin.value);
  segments.push(...ends.map(end => [start, end]));
  const occupied: Rect[] = props.tool ? [{ left: width.value - 110, right: width.value,
    top: toolY.value - 44, bottom: toolY.value + 44 }] : [];
  return ['X', 'Y', 'Z'].map((word, i) => {
    const end = ends[i]!;
    return { word, start, end, text: planeLabel([end[0] + (i === 2 ? -18 : 16), end[1] + (i === 2 ? -8 : 22)],
      segments, occupied, width.value, height.value, font.value) ?? [22 + i * 24, 48] };
  });
});
// Rotate around the glyph's middle so a short picture still contains both
// its holder and tip, including a tilted current head.
const toolY = computed(() => Math.min(height.value - 42, Math.max(76, height.value * .32)));
const toolTransform = computed(() => `translate(${width.value - 66} ${toolY.value}) rotate(${props.headNormal ? glyphAngle(props.headNormal) : 0}) translate(0 34.8)`);
</script>

<template>
  <div ref="host" class="planeScene" data-plane-picture>
    <svg :viewBox="`0 0 ${width} ${height}`" role="img" :aria-labelledby="id">
      <title :id="id">{{ label }}</title>
      <polygon class="table" :points="polygon(table)" />
      <polygon v-for="face in faces" :key="face.id" class="stock" :points="polygon(face.vertices)" />
      <polygon v-if="plane && !datum" class="plane" :class="{ draft }" :points="polygon(corners)" />
      <g v-for="axis in labels" :key="axis.word" :class="`planeAxis${axis.word}`">
        <path :d="guideArrow(axis.start, axis.end)" /><text :x="axis.text[0]" :y="axis.text[1]" text-anchor="middle">{{ axis.word }}</text>
      </g>
      <circle :cx="p(origin)[0]" :cy="p(origin)[1]" r="4" class="zero" />
      <g v-if="tool && headNormal" :transform="toolTransform"><ToolGlyph :kind="tool" :x="0" :tip="0" :scale=".6" /></g>
      <text x="20" y="26">{{ label }}</text>
    </svg>
  </div>
</template>

<style scoped>
.planeScene { width: 100%; height: 100%; min-height: 0; overflow: hidden; }
svg { display: block; width: 100%; height: 100%; stroke-linejoin: round; stroke-linecap: round; }
text { font: var(--fw-medium) var(--fs-base) var(--font-sans); fill: var(--fg); stroke: none; }
.table { fill: var(--panel); stroke: var(--fg-muted); }
.stock { fill: var(--pic-stock); stroke: var(--fg); stroke-width: 1.5; }
.plane { fill: color-mix(in oklab, var(--info) var(--tint-active), transparent); stroke: var(--info-text); stroke-width: 1.5; }
.draft { stroke-dasharray: 6 4; }
path { fill: none; stroke-width: 2; }
.planeAxisX path { stroke: var(--pic-axis-x); } .planeAxisX text { fill: var(--pic-axis-x); }
.planeAxisY path { stroke: var(--pic-axis-y); } .planeAxisY text { fill: var(--pic-axis-y); }
.planeAxisZ path { stroke: var(--pic-axis-z); } .planeAxisZ text { fill: var(--pic-axis-z); }
.zero { fill: var(--fg); }
</style>
