<script setup lang="ts">
// The scan grid seen from above (guided surface map, stage 3): the frame with
// its points, the program's cuts and the zero in one drawing. A corner is
// dragged with the finger; while it moves only the drawing follows — the
// frame is handed over ONCE, at the release. The fields beside it are the
// keyboard's way to the same numbers.
import { computed, onUnmounted, ref, useId, useTemplateRef } from "vue";
import { fmtNum } from "./format";
import { GRID_CORNERS, dragCorner, dragStep, fromPx, DRAWN, drawnPoints, gridRefusal, gridView, toPx,
         type GridCorner, type GridJob, type GridRect, type GridView } from "./surfaceGrid";
import type { ProgramCuts } from "./surfaceProgram";
import { heightShare, nextPoint, scanLabelWidth, type ScanPoints } from "./scanRun";

const props = defineProps<{
  grid: GridJob;
  cuts: ProgramCuts | null;
  /** the active zero's name (G54) */
  zero: string;
  inch: boolean;
  /** the corners can be dragged now */
  editable: boolean;
  /** a scan over this grid: its points so far, and whether it goes on */
  scan?: { points: ScanPoints | null; runs: boolean } | null;
  /** where the scan before touched nothing: a frame laid around them misses again */
  missedAt?: readonly (readonly [number, number])[];
  /** the area the map was scanned over, its corners in the active zero */
  scanned?: readonly (readonly [number, number])[] | null;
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
const spot = ([x, y]: readonly [number, number]): GridRect => ({ x0: x, x1: x, y0: y, y1: y });
/** Drawn only where it is another than the frame, and near enough to be seen
 *  with it: another part's map would make everything else a dot. */
const area = computed(() => {
  const at = props.scanned, g = props.grid;
  if (!at || props.scan) return null;
  const xs = at.map(p => p[0]), ys = at.map(p => p[1]);
  const same = at.every(([x, y]) => Math.min(Math.abs(x - g.x0), Math.abs(x - g.x1)) < 0.01 && Math.min(Math.abs(y - g.y0), Math.abs(y - g.y1)) < 0.01);
  const near = Math.min(...xs) <= g.x1 && Math.max(...xs) >= g.x0 && Math.min(...ys) <= g.y1 && Math.max(...ys) >= g.y0;
  return near && !same ? at : null;
});
const areaPx = computed(() => area.value?.map(([x, y]) => toPx(view.value, x, y)) ?? null);
/** While it is scanned the grid fills the picture: its points are what counts. */
const view = computed(() => drag.value?.view
  ?? gridView([props.grid, ...(props.scan ? [] : [ZERO, ...(props.cuts ? [props.cuts.rect] : []), ...(props.missedAt ?? []).map(spot), ...(area.value ?? []).map(spot)])], W, H, PAD));

const box = computed(() => {
  const g = shown.value, [l, b] = toPx(view.value, g.x0, g.y0), [r, t] = toPx(view.value, g.x1, g.y1);
  return { l, t, r, b, ok: gridRefusal(g) === null };
});
const dots = computed(() => drawnPoints(shown.value).map(([x, y]) => toPx(view.value, x, y)));
// ── The scan's points: each where the grid has it ──
const cell = (c: number, r: number): [number, number] => {
  const g = shown.value;
  return toPx(view.value, g.x0 + c * (g.x1 - g.x0) / (g.nx - 1), g.y0 + r * (g.y1 - g.y0) / (g.ny - 1));
};
const NO_POINTS = { hits: [] as [number, number, number][], missed: [] as [number, number][] };
const touched = computed(() => {
  // of more than can be told apart the newest: where the probe is
  const hits = (props.scan?.points ?? NO_POINTS).hits.slice(-DRAWN), zs = hits.map(h => h[2]);
  const lo = zs.reduce((a, b) => Math.min(a, b), Infinity), hi = zs.reduce((a, b) => Math.max(a, b), -Infinity);
  return hits.map(([c, r, z]) => ({ at: cell(c, r), z: fmtNum(z, props.inch ? 3 : 2), share: `${Math.round(25 + 75 * heightShare(z, lo, hi))}%` }));
});
const missed = computed(() => props.scan ? (props.scan.points ?? NO_POINTS).missed.slice(-DRAWN).map(([c, r]) => cell(c, r))
  : (props.missedAt ?? []).map(([x, y]) => toPx(view.value, x, y)));
const next = computed(() => {
  const n = props.scan?.runs && shown.value.nx * shown.value.ny <= DRAWN ? nextPoint(shown.value, props.scan.points ?? NO_POINTS) : null;
  return n && cell(...n);
});
/** The heights are written where two points stand far enough apart for them. */
const roomy = computed(() => {
  const g = shown.value, b = box.value;
  const wide = touched.value.reduce((w, p) => Math.max(w, scanLabelWidth(p.z)), 0);
  return (b.r - b.l) / (g.nx - 1) >= wide + 2 && (b.b - b.t) / (g.ny - 1) >= 26;
});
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
  <svg ref="svg" class="gridPicture no-drag-scroll" :viewBox="`0 0 ${W} ${H}`" role="img" :aria-label="scan ? 'The scan seen from above' : 'Scan grid seen from above'">
    <!-- What lies beside the grid is cut without the map: said by its colour -->
    <defs><clipPath :id="clip"><rect v-if="box.ok" :x="box.l" :y="box.t" :width="box.r - box.l" :height="box.b - box.t" /></clipPath></defs>
    <path v-if="program" class="program beside" :d="program" />
    <path v-if="program" class="program" :d="program" :clip-path="`url(#${clip})`" />
    <text v-if="programAt && !scan" class="programName" :x="programAt[0]" :y="programAt[1] - 6" text-anchor="middle">Program</text>
    <g v-if="!scan" class="zero">
      <path :d="`M${origin[0]} ${origin[1]}h30`" class="axisX" />
      <path :d="`M${origin[0]} ${origin[1]}v-30`" class="axisY" />
      <circle :cx="origin[0]" :cy="origin[1]" r="4" />
      <text :x="origin[0] - 9" :y="origin[1] + 5" text-anchor="end">{{ zero }}</text>
    </g>
    <g v-if="areaPx" class="scannedArea">
      <path :d="`M${areaPx.map(p => p.join(' ')).join('L')}z`" />
      <text :x="Math.min(...areaPx.map(p => p[0])) + 6" :y="Math.min(...areaPx.map(p => p[1])) + 16">Scanned</text>
    </g>
    <template v-if="box.ok">
      <rect class="frame" :x="box.l" :y="box.t" :width="box.r - box.l" :height="box.b - box.t" />
      <circle v-for="(p, i) in dots" :key="i" class="point" :cx="p[0]" :cy="p[1]" r="4" />
      <template v-if="scan">
        <g v-for="(p, i) in touched" :key="`h${i}`" class="touched">
          <circle :cx="p.at[0]" :cy="p.at[1]" r="6" :style="{ '--share': p.share }" />
          <text v-if="roomy" :x="p.at[0]" :y="p.at[1] + 18" text-anchor="middle">{{ p.z }}</text>
        </g>
        <circle v-if="next" class="nextPoint" :cx="next[0]" :cy="next[1]" r="11" />
      </template>
      <text v-if="!(scan && roomy)" :x="box.l" :y="box.b + 28" text-anchor="middle">X {{ label(shown.x0) }}</text>
      <text v-if="!(scan && roomy)" :x="box.r" :y="box.b + 28" text-anchor="middle">X {{ label(shown.x1) }}</text>
      <text :x="box.r + 17" :y="box.b + 4">Y {{ label(shown.y0) }}</text>
      <text :x="box.r + 17" :y="box.t + 4">Y {{ label(shown.y1) }}</text>
      <!-- The visible square, and the finger's 44 px around it -->
      <g v-for="k in corners" v-show="editable" :key="k.key" class="gridCorner" :data-corner="k.key"
         @pointerdown="down($event, k.c)" @pointermove="move" @pointerup="end($event, true)" @pointercancel="end($event, false)" @lostpointercapture="end($event, false)">
        <rect class="reach" :x="k.x - 22" :y="k.y - 22" width="44" height="44" />
        <rect class="knob" :x="k.x - 10" :y="k.y - 10" width="20" height="20" rx="4" />
      </g>
      <!-- over the squares: a corner that missed is the one to drag -->
      <path v-for="(p, i) in missed" :key="`m${i}`" class="missedPoint" :d="`M${p[0] - 6} ${p[1] - 6}l12 12m0 -12l-12 12`" />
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
.scannedArea path { fill: none; stroke: var(--fg-muted); stroke-width: 2; stroke-dasharray: 6 5; }
.gridPicture .scannedArea text { fill: var(--fg-muted); font-size: var(--fs-sm); }
.point { fill: var(--panel); stroke: var(--fg); stroke-width: 1.5; }
.touched circle { fill: color-mix(in oklab, var(--info-text) var(--share), var(--panel)); stroke: var(--info-text); stroke-width: 1.5; }
.gridPicture .touched text { font-size: var(--fs-sm); paint-order: stroke; stroke: var(--bg); stroke-width: 3; }
.missedPoint { fill: none; stroke: var(--danger-text); stroke-width: 4; pointer-events: none; filter: drop-shadow(0 0 1px var(--panel)) drop-shadow(0 0 1px var(--panel)); }
.nextPoint { fill: none; stroke: var(--fg); stroke-width: 3; }
.gridCorner { cursor: grab; }
.gridCorner:active { cursor: grabbing; }
.reach { fill: transparent; }
.knob { fill: var(--info-text); }
</style>
