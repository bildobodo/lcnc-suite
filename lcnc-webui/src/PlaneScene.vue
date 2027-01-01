<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import ToolGlyph from './ToolGlyph.vue';
import type { PlaneDefinition, PlaneWay } from './planeGuide';
import { add3, camera, cross3, dot3, fitPlanePicture, glyphAngle, guideArrow, planeLabel, projectPlane, scale3, sub3, tableTurn, type Rect, type V2, type V3 } from './planeGraphic';

const props = defineProps<{ label: string; plane: PlaneDefinition | null; tableA: number | null;
  draft?: boolean; datum?: boolean; example?: PlaneWay; tool: 'probe' | 'mill' | null; headNormal: V3 | null }>();
const host = ref<HTMLElement | null>(null), width = ref(480), height = ref(280), font = ref(14), gap = ref(12), id = useId();
let observer: ResizeObserver | null = null;
onMounted(() => {
  observer = new ResizeObserver(([e]) => {
    if (!e) return;
    width.value = e.contentRect.width; height.value = e.contentRect.height;
    font.value = parseFloat(getComputedStyle(host.value!).getPropertyValue('--fs-base')) || parseFloat(getComputedStyle(host.value!).fontSize);
    gap.value = parseFloat(getComputedStyle(host.value!).getPropertyValue('--gap-section'));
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
const contacts = computed<V3[]>(() => props.example === 'probe'
  ? [[8, 10], [62, 8], [35, 52]].map(([x, y]) => [x!, y!, 35 + Math.tan(Math.PI / 9) * y!]) : []);
const anglePoints = Array.from({ length: 21 }, (_, degree) => add3([70, 0, 35],
  [0, 70 * Math.cos(degree * Math.PI / 180), 70 * Math.sin(degree * Math.PI / 180)]));
const toolAngle = computed(() => props.headNormal ? glyphAngle(props.headNormal) : 0);
// These are symbols: a tilted head has the same size as the vertical probe.
const rawToolHeight = 65 * Math.hypot(...projectPlane([0, 0, 1]));
const rawToolCorners = computed<V2[]>(() => {
  const tip = projectPlane(turn(contacts.value[0] ?? origin.value)), a = toolAngle.value * Math.PI / 180;
  return [[-22, -116], [22, -116], [22, 0], [-22, 0]].map(([x, y]) => {
    const u = x! * rawToolHeight / 116, v = y! * rawToolHeight / 116;
    return [tip[0] + u * Math.cos(a) - v * Math.sin(a), tip[1] + u * Math.sin(a) + v * Math.cos(a)];
  });
});
const all = computed(() => [...base, ...top, ...table, ...axes.value, origin.value, ...(props.plane && !props.datum ? corners.value : [])].map(turn));
const fit = computed(() => {
  if (props.example) {
    const vertices = [...base, ...top, ...table, ...(props.example === 'probe' ? contacts.value : [...axes.value, origin.value]),
      ...(props.plane && !props.datum ? corners.value : []), ...(props.example === 'angles' ? anglePoints : [])];
    const points = vertices.map(v => projectPlane(turn(v)));
    if (props.tool && props.headNormal) points.push(...rawToolCorners.value);
    const anchors = points.map(at => ({ at, box: { left: -2, right: 2, top: -2, bottom: 2 } }));
    // The angle stays next to its arc even in a narrow card. Reserve its
    // unscaled text footprint before fitting the geometry, not afterwards.
    if (props.example === 'angles') anchors.push({ at: projectPlane(turn(anglePoints[10]!)),
      box: { left: 0, right: font.value * 2.8, top: -font.value * 1.5, bottom: font.value } });
    return fitPlanePicture(anchors, width.value, height.value, gap.value);
  }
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
const exampleTip = computed(() => p(contacts.value[0] ?? origin.value));
const exampleToolBoxes = computed<Rect[]>(() => {
  // Reserve holder, stem and ball separately. The wide holder must not
  // push point 1's number away from the much narrower contact tip.
  const boxes = props.tool === 'probe' ? [[-22, 22, 0, 60], [-2, 2, 60, 104], [-8, 8, 100, 116]]
    : [[-22, 22, 0, 60], [-8, 8, 60, 116]];
  const a = toolAngle.value * Math.PI / 180, scale = rawToolHeight / 116 * fit.value.gain;
  return boxes.map(([left, right, top, bottom]) => {
    const corners = [[left!, top!], [right!, top!], [right!, bottom!], [left!, bottom!]].map(([x, y]) => {
      const u = x! * scale, v = (y! - 116) * scale;
      return [exampleTip.value[0] + u * Math.cos(a) - v * Math.sin(a), exampleTip.value[1] + u * Math.sin(a) + v * Math.cos(a)];
    });
    return { left: Math.min(...corners.map(v => v[0]!)) - 2, right: Math.max(...corners.map(v => v[0]!)) + 2,
      top: Math.min(...corners.map(v => v[1]!)) - 2, bottom: Math.max(...corners.map(v => v[1]!)) + 2 };
  });
});
const angle = computed(() => {
  const centre = p([70, 0, 35]);
  const arc = anglePoints.map(p);
  return { points: arc, centre, arc: `M${arc.map(v => v.join(',')).join('L')}`, rays: `M${arc[0]}L${centre}L${arc[20]}` };
});
const labels = computed(() => {
  const shapes = [table, ...faces.value.map(f => f.vertices), ...(props.plane && !props.datum ? [corners.value] : [])];
  const segments = shapes.flatMap(vs => vs.map((v, i) => [p(v), p(vs[(i + 1) % vs.length]!)]));
  const ends = axes.value.map(p), start = p(origin.value);
  if (props.example !== 'probe') segments.push(...ends.map(end => [start, end]));
  if (props.example === 'angles') segments.push([angle.value.centre, angle.value.points[0]!],
    [angle.value.centre, angle.value.points[20]!], ...angle.value.points.slice(1).map((point, i) => [angle.value.points[i]!, point]));
  const occupied: Rect[] = props.tool ? props.example
    ? exampleToolBoxes.value
    : [{ left: width.value - 110, right: width.value, top: toolY.value - 44, bottom: toolY.value + 44 }] : [];
  for (const point of contacts.value) {
    const at = p(point);
    occupied.push({ left: at[0] - 7, right: at[0] + 7, top: at[1] - 7, bottom: at[1] + 7 });
  }
  const axisLabels = (props.example === 'probe' ? [] : ['X', 'Y', 'Z']).map((word, i) => {
    const end = ends[i]!;
    const distance = Math.hypot(end[0] - start[0], end[1] - start[1]);
    const preferred: V2 = [end[0] + (end[1] - start[1]) / distance * font.value * 1.3,
      end[1] - (end[0] - start[0]) / distance * font.value * 1.3 + font.value * .35];
    return { word, start, end, text: props.example ? null : planeLabel(preferred,
      segments, occupied, width.value, height.value, font.value,
      { at: end, radius: font.value * 2, padding: 8, top: 55 }) ?? preferred };
  });
  const pointLabels = contacts.value.map((point, i) => {
    const at = p(point);
    const preferred: V2 = [at[0] + font.value * 1.3, at[1] + font.value * (i === 0 ? .35 : .8)];
    const text = planeLabel(preferred, segments, occupied, width.value, height.value, font.value,
      { at, radius: font.value * 2.4, padding: gap.value, top: gap.value }) ?? preferred;
    return { at, text };
  });
  const angleText = props.example === 'angles'
    ? planeLabel([angle.value.points[10]![0] + font.value * 1.4, angle.value.points[10]![1] + font.value * .35],
      segments, occupied, width.value, height.value, font.value * 1.8,
      { at: angle.value.points[10]!, radius: font.value * 3, padding: gap.value, top: gap.value })
      ?? [angle.value.points[10]![0] + font.value * 1.4, angle.value.points[10]![1] + font.value * .35] : null;
  return { axes: axisLabels, points: pointLabels, angle: angleText };
});
// Rotate around the glyph's middle so a short picture still contains both
// its holder and tip, including a tilted current head.
const toolY = computed(() => Math.min(height.value - 42, Math.max(76, height.value * .32)));
const toolTransform = computed(() => props.example
  ? `translate(${exampleTip.value.join(' ')}) rotate(${toolAngle.value})`
  : `translate(${width.value - 66} ${toolY.value}) rotate(${toolAngle.value}) translate(0 34.8)`);
</script>

<template>
  <div ref="host" class="planeScene" data-plane-picture>
    <svg :viewBox="`0 0 ${width} ${height}`" role="img" :aria-labelledby="id">
      <title :id="id">{{ label }}</title>
      <polygon class="table" :points="polygon(table)" />
      <polygon v-for="face in faces" :key="face.id" class="stock" :points="polygon(face.vertices)" />
      <polygon v-if="plane && !datum" class="plane" :class="{ draft }" :points="polygon(corners)" />
      <g v-for="axis in labels.axes" :key="axis.word" :class="`planeAxis${axis.word}`">
        <path :d="guideArrow(axis.start, axis.end)" /><text v-if="axis.text" :x="axis.text[0]" :y="axis.text[1]" text-anchor="middle">{{ axis.word }}</text>
      </g>
      <circle v-if="example !== 'probe'" :cx="p(origin)[0]" :cy="p(origin)[1]" r="4" class="zero" />
      <g v-if="example === 'angles' && labels.angle" class="exampleAngle"><path class="rays" :d="angle.rays" /><path :d="angle.arc" /><text :x="labels.angle[0]" :y="labels.angle[1]" text-anchor="middle">20°</text></g>
      <g v-for="(point, i) in labels.points" :key="i" class="exampleContact">
        <circle :cx="point.at[0]" :cy="point.at[1]" r="4" />
        <text :x="point.text[0]" :y="point.text[1]" text-anchor="middle">{{ i + 1 }}</text>
      </g>
      <g v-if="tool && headNormal" :transform="toolTransform"><ToolGlyph :kind="tool" :x="0" :tip="0" :scale="example ? rawToolHeight / 116 * fit.gain : .6" /></g>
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
.exampleAngle path { stroke: var(--accent); stroke-width: 3; }
.exampleAngle text { fill: var(--accent-text); }
.exampleAngle .rays { stroke: var(--fg-muted); stroke-dasharray: 4 4; }
.exampleContact circle { fill: var(--info-text); }
</style>
