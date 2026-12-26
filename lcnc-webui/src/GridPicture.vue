<script setup lang="ts">
// The scan grid seen from above (guided surface map, stage 3): the frame with
// its points, the program's cuts and the zero in one drawing. A corner is
// dragged with the finger; while it moves only the drawing follows — the
// frame is handed over ONCE, at the release. The fields beside it are the
// keyboard's way to the same numbers.
import { computed, onUnmounted, ref, useId, useTemplateRef } from "vue";
import { fmtNum } from "./format";
import { GRID_CORNERS, dragCorner, dragStep, fromPx, gridPoints, gridRefusal, gridView, toPx,
         type GridCorner, type GridJob, type GridRect, type GridView } from "./surfaceGrid";
import type { ProgramCuts } from "./surfaceProgram";

const props = defineProps<{
  grid: GridJob;
  cuts: ProgramCuts | null;
  /** the active zero's name (G54) */
  zero: string;
  inch: boolean;
  /** the corners can be dragged now */
  editable: boolean;
}>();
const emit = defineEmits<{ (e: "change", rect: GridRect): void }>();

const W = 496, H = 176, PAD = { x: 44, top: 16, bottom: 34 };
const ZERO: GridRect = { x0: 0, x1: 0, y0: 0, y1: 0 };
const svg = useTemplateRef<SVGSVGElement>("svg");
const clip = useId();

/** The press on a corner: its window stands still, or the frame would run
 *  away from the finger. */
const drag = ref<{ pointer: number; corner: GridCorner; view: GridView; rect: GridRect } | null>(null);
const shown = computed<GridJob>(() => ({ ...props.grid, ...(drag.value?.rect ?? {}) }));
const view = computed(() => drag.value?.view
  ?? gridView([props.grid, ZERO, ...(props.cuts ? [props.cuts.rect] : [])], W, H, PAD));

const box = computed(() => {
  const g = shown.value, [l, b] = toPx(view.value, g.x0, g.y0), [r, t] = toPx(view.value, g.x1, g.y1);
  return { l, t, r, b, ok: gridRefusal(g) === null };
});
const points = computed(() => gridPoints(shown.value).map(([x, y]) => toPx(view.value, x, y)));
/** Few enough to be told apart: past that they would be one dark field. */
const dots = computed(() => points.value.length <= 2000 ? points.value : []);
const program = computed(() => (props.cuts?.lines ?? []).map(l => {
  let d = "";
  for (let i = 0; i + 1 < l.length; i += 2) { const [x, y] = toPx(view.value, l[i]!, l[i + 1]!); d += `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`; }
  return d;
}).join(""));
const programAt = computed(() => { const r = props.cuts?.rect; return r ? toPx(view.value, (r.x0 + r.x1) / 2, r.y1) : null; });
const origin = computed(() => toPx(view.value, 0, 0));
const corners = computed(() => GRID_CORNERS.map(c => ({ c, key: c.x + c.y, x: c.x === "x0" ? box.value.l : box.value.r, y: c.y === "y0" ? box.value.b : box.value.t })));
const label = (v: number) => fmtNum(v, props.inch ? 2 : 0);

function at(e: PointerEvent): [number, number] {
  const r = svg.value!.getBoundingClientRect();
  return [(e.clientX - r.left) * W / r.width, (e.clientY - r.top) * H / r.height];
}
function down(e: PointerEvent, corner: GridCorner) {
  if (!props.editable || drag.value || e.button !== 0) return;
  (e.currentTarget as Element).setPointerCapture(e.pointerId);
  drag.value = { pointer: e.pointerId, corner, view: view.value, rect: { x0: props.grid.x0, x1: props.grid.x1, y0: props.grid.y0, y1: props.grid.y1 } };
}
function move(e: PointerEvent) {
  const d = drag.value;
  if (!d || d.pointer !== e.pointerId) return;
  const [px, py] = at(e), [x, y] = fromPx(d.view, Math.min(Math.max(px, 0), W), Math.min(Math.max(py, 0), H));
  drag.value = { ...d, rect: dragCorner(d.rect, d.corner, x, y, dragStep(props.inch)) };
}
/** Released: the frame is the operator's. Cancelled (a second finger, the
 *  system): nothing happened. */
function end(e: PointerEvent, take: boolean) {
  const d = drag.value;
  if (!d || d.pointer !== e.pointerId) return;
  drag.value = null;
  const was = props.grid;
  if (take && props.editable && (["x0", "x1", "y0", "y1"] as const).some(k => d.rect[k] !== was[k])) emit("change", d.rect);
}
onUnmounted(() => { drag.value = null; });
</script>

<template>
  <svg ref="svg" class="gridPicture no-drag-scroll" :viewBox="`0 0 ${W} ${H}`" role="img" aria-label="Scan grid seen from above">
    <!-- What lies beside the grid is cut without the map: said by its colour -->
    <defs><clipPath :id="clip"><rect v-if="box.ok" :x="box.l" :y="box.t" :width="box.r - box.l" :height="box.b - box.t" /></clipPath></defs>
    <path v-if="program" class="program beside" :d="program" />
    <path v-if="program" class="program" :d="program" :clip-path="`url(#${clip})`" />
    <text v-if="programAt" class="programName" :x="programAt[0]" :y="programAt[1] - 6" text-anchor="middle">Program</text>
    <g class="zero">
      <path :d="`M${origin[0]} ${origin[1]}h30`" class="axisX" />
      <path :d="`M${origin[0]} ${origin[1]}v-30`" class="axisY" />
      <circle :cx="origin[0]" :cy="origin[1]" r="4" />
      <text :x="origin[0] - 9" :y="origin[1] + 5" text-anchor="end">{{ zero }}</text>
    </g>
    <template v-if="box.ok">
      <rect class="frame" :x="box.l" :y="box.t" :width="box.r - box.l" :height="box.b - box.t" />
      <circle v-for="(p, i) in dots" :key="i" class="point" :cx="p[0]" :cy="p[1]" r="4" />
      <text :x="box.l" :y="box.b + 28" text-anchor="middle">X {{ label(shown.x0) }}</text>
      <text :x="box.r" :y="box.b + 28" text-anchor="middle">X {{ label(shown.x1) }}</text>
      <text :x="box.r + 17" :y="box.b + 4">Y {{ label(shown.y0) }}</text>
      <text :x="box.r + 17" :y="box.t + 4">Y {{ label(shown.y1) }}</text>
      <!-- The visible square, and the finger's 44 px around it -->
      <g v-for="k in corners" v-show="editable" :key="k.key" class="gridCorner" :data-corner="k.key"
         @pointerdown="down($event, k.c)" @pointermove="move" @pointerup="end($event, true)" @pointercancel="end($event, false)" @lostpointercapture="end($event, false)">
        <rect class="reach" :x="k.x - 22" :y="k.y - 22" width="44" height="44" />
        <rect class="knob" :x="k.x - 10" :y="k.y - 10" width="20" height="20" rx="4" />
      </g>
    </template>
  </svg>
</template>

<style scoped>
/* The pane must not scroll under a dragged corner. */
.gridPicture { display: block; width: 100%; height: 100%; touch-action: none; }
.gridPicture text { font-family: var(--font-sans); font-size: var(--fs-base); font-variant-numeric: tabular-nums; fill: var(--fg); }
.program { fill: none; stroke: var(--pic-program); stroke-width: 1.5; }
.program.beside { stroke: var(--warn-text); }
.gridPicture .programName { fill: var(--pic-program); font-weight: var(--fw-semibold); }
.zero path { fill: none; stroke-width: 4; }
.zero .axisX { stroke: var(--pic-axis-x); }
.zero .axisY { stroke: var(--pic-axis-y); }
.zero circle { fill: var(--fg); }
.frame { fill: color-mix(in oklab, var(--info) var(--tint-faint), transparent); stroke: var(--info-text); stroke-width: 2; }
.point { fill: var(--panel); stroke: var(--fg); stroke-width: 1.5; }
.gridCorner { cursor: grab; }
.gridCorner:active { cursor: grabbing; }
.reach { fill: transparent; }
.knob { fill: var(--info-text); }
</style>
