<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import ToolGlyph from './ToolGlyph.vue';
import type { PlaneDefinition, PlaneWay } from './planeGuide';
import { add3, camera, cross3, dot3, glyphAngle, guideArrow, planeLabel, projectPlane, scale3, sub3, tableTurn, type Rect, type V2, type V3 } from './planeGraphic';

const props = defineProps<{ label: string; plane: PlaneDefinition | null; tableA: number | null;
  draft?: boolean; datum?: boolean; example?: PlaneWay; tool: 'probe' | 'mill' | null; headNormal: V3 | null }>();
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
const contacts = computed<V3[]>(() => props.example === 'probe'
  ? [[15, 15], [55, 15], [35, 45]].map(([x, y]) => [x!, y!, 35 + Math.tan(Math.PI / 9) * y!]) : []);
const exampleTip = computed(() => p(contacts.value[0] ?? origin.value));
const exampleToolBox = computed<Rect>(() => {
  const a = (props.headNormal ? glyphAngle(props.headNormal) : 0) * Math.PI / 180;
  const corners = [[-17, -74], [17, -74], [17, 4], [-17, 4]].map(([x, y]) =>
    [exampleTip.value[0] + x! * Math.cos(a) - y! * Math.sin(a), exampleTip.value[1] + x! * Math.sin(a) + y! * Math.cos(a)]);
  return { left: Math.min(...corners.map(v => v[0]!)), right: Math.max(...corners.map(v => v[0]!)),
    top: Math.min(...corners.map(v => v[1]!)), bottom: Math.max(...corners.map(v => v[1]!)) };
});
const angle = computed(() => {
  const radius = 42 / fit.value.gain;
  // At the other front corner, clear of the coordinate triad at zero.
  const centre = p([70, 0, 35]);
  const arc = Array.from({ length: 21 }, (_, degree) => p(add3([70, 0, 35],
    [0, radius * Math.cos(degree * Math.PI / 180), radius * Math.sin(degree * Math.PI / 180)])));
  return { points: arc, centre, arc: `M${arc.map(v => v.join(',')).join('L')}`, rays: `M${arc[0]}L${centre}L${arc[20]}` };
});
const labels = computed(() => {
  const shapes = [table, ...faces.value.map(f => f.vertices), ...(props.plane && !props.datum ? [corners.value] : [])];
  const segments = shapes.flatMap(vs => vs.map((v, i) => [p(v), p(vs[(i + 1) % vs.length]!)]));
  const ends = axes.value.map(p), start = p(origin.value);
  segments.push(...ends.map(end => [start, end]));
  if (props.example === 'angles') segments.push([angle.value.centre, angle.value.points[0]!],
    [angle.value.centre, angle.value.points[20]!], ...angle.value.points.slice(1).map((point, i) => [angle.value.points[i]!, point]));
  const occupied: Rect[] = props.tool ? props.example
    ? [exampleToolBox.value]
    : [{ left: width.value - 110, right: width.value, top: toolY.value - 44, bottom: toolY.value + 44 }] : [];
  for (const point of contacts.value) {
    const at = p(point);
    occupied.push({ left: at[0] - 7, right: at[0] + 7, top: at[1] - 7, bottom: at[1] + 7 });
  }
  const axisLabels = ['X', 'Y', 'Z'].map((word, i) => {
    const end = ends[i]!;
    return { word, start, end, text: planeLabel([end[0] + (i === 2 ? -18 : 16), end[1] + (i === 2 ? -8 : 22)],
      segments, occupied, width.value, height.value, font.value) ?? [22 + i * 24, 48] };
  });
  const pointLabels = contacts.value.map((point, i) => {
    const at = p(point);
    const preferred = [[-16, 18], [20, 10], [14, -14]][i]!;
    const text = planeLabel([at[0] + preferred[0]!, at[1] + preferred[1]!], segments, occupied,
      width.value, height.value, font.value) ?? [120 + i * 24, 48];
    const dx = at[0] - text[0]!, dy = at[1] - text[1]! + font.value * .35, distance = Math.hypot(dx, dy);
    const end = [text[0]! + dx / distance * font.value, text[1]! - font.value * .35 + dy / distance * font.value];
    return { at, text, leader: `M${at}L${end}` };
  });
  const angleText = props.example === 'angles'
    ? planeLabel([angle.value.points[10]![0] + 26, angle.value.points[10]![1] + 8],
      segments, occupied, width.value, height.value, font.value * 1.8) ?? [24, 26] : null;
  return { axes: axisLabels, points: pointLabels, angle: angleText };
});
// Rotate around the glyph's middle so a short picture still contains both
// its holder and tip, including a tilted current head.
const toolY = computed(() => Math.min(height.value - 42, Math.max(76, height.value * .32)));
const toolTransform = computed(() => props.example
  ? `translate(${exampleTip.value.join(' ')}) rotate(${props.headNormal ? glyphAngle(props.headNormal) : 0})`
  : `translate(${width.value - 66} ${toolY.value}) rotate(${props.headNormal ? glyphAngle(props.headNormal) : 0}) translate(0 34.8)`);
</script>

<template>
  <div ref="host" class="planeScene" data-plane-picture>
    <svg :viewBox="`0 0 ${width} ${height}`" role="img" :aria-labelledby="id">
      <title :id="id">{{ label }}</title>
      <polygon class="table" :points="polygon(table)" />
      <polygon v-for="face in faces" :key="face.id" class="stock" :points="polygon(face.vertices)" />
      <polygon v-if="plane && !datum" class="plane" :class="{ draft }" :points="polygon(corners)" />
      <g v-for="axis in labels.axes" :key="axis.word" :class="`planeAxis${axis.word}`">
        <path :d="guideArrow(axis.start, axis.end)" /><text :x="axis.text[0]" :y="axis.text[1]" text-anchor="middle">{{ axis.word }}</text>
      </g>
      <circle :cx="p(origin)[0]" :cy="p(origin)[1]" r="4" class="zero" />
      <g v-if="example === 'angles' && labels.angle" class="exampleAngle"><path class="rays" :d="angle.rays" /><path :d="angle.arc" /><text :x="labels.angle[0]" :y="labels.angle[1]" text-anchor="middle">20°</text></g>
      <g v-for="(point, i) in labels.points" :key="i" class="exampleContact">
        <path :d="point.leader" />
        <circle :cx="point.at[0]" :cy="point.at[1]" r="4" />
        <text :x="point.text[0]" :y="point.text[1]" text-anchor="middle">{{ i + 1 }}</text>
      </g>
      <g v-if="tool && headNormal" :transform="toolTransform"><ToolGlyph :kind="tool" :x="0" :tip="0" :scale=".6" /></g>
      <text v-if="!example" x="20" y="26">{{ label }}</text>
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
.exampleAngle path { stroke: var(--info-text); }
.exampleAngle .rays { stroke: var(--fg-muted); stroke-dasharray: 4 4; }
.exampleContact circle { fill: var(--info-text); }
.exampleContact path { stroke: var(--info-text); stroke-width: 1; }
</style>
