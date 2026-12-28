<script setup lang="ts">
// The scan grid seen from above (guided surface map, stage 3): the frame with
// its points, the program's cuts and the zero in one drawing. The finger takes
// a corner, one side or — inside — the whole frame; while it moves only the
// drawing follows — the frame is handed over ONCE, at the release. Held at the
// picture's edge the picture opens up. The fields beside it are the keyboard's
// way to the same numbers.
import { computed, onMounted, onUnmounted, shallowRef, useId, useTemplateRef } from "vue";
import { fmtNum } from "./format";
import { GRID_BODY, GRID_CORNERS, GRID_SIDES, dragGrip, dragStep, fromPx, DRAWN, drawnPoints, gridRefusal, gridView, inward, openView, pastEdge, toPx,
         type GridGrip, type GridJob, type GridRect, type GridView } from "./surfaceGrid";
import type { ProgramCuts } from "./surfaceProgram";
import { heightShare, nextPoint, scanLabelWidth, type ScanPoints } from "./scanRun";

const props = defineProps<{
  grid: GridJob;
  cuts: ProgramCuts | null;
  /** the active zero's name (G54) */
  zero: string;
  inch: boolean;
  /** the frame can be dragged now */
  editable: boolean;
  /** a scan over this grid: its points so far, and whether it goes on */
  scan?: { points: ScanPoints | null; runs: boolean } | null;
  /** where the scan before touched nothing: a frame laid around them misses again */
  missedAt?: readonly (readonly [number, number])[];
  /** the area the map was scanned over, its corners in the active zero */
  scanned?: readonly (readonly [number, number])[] | null;
}>();
const emit = defineEmits<{ (e: "change", rect: GridRect): void }>();

/** On the right the two Y numbers stand beside the frame. */
const PAD = { left: 44, right: 66, top: 16, bottom: 34 };
/** One unit of the drawing is one CSS px of the box it was given: a taller
 *  pane shows more of it, not a bigger margin. Before the first layout, the
 *  smallest box. */
const size = shallowRef({ w: 496, h: 167 });
const W = computed(() => size.value.w), H = computed(() => size.value.h);
const ZERO: GridRect = { x0: 0, x1: 0, y0: 0, y1: 0 };
const svg = useTemplateRef<SVGSVGElement>("svg");
const clip = useId();
let resize: ResizeObserver | null = null;
onMounted(() => {
  resize = new ResizeObserver(([e]) => {
    const w = Math.round(e!.contentRect.width), h = Math.round(e!.contentRect.height);
    if (w > 0 && h > 0 && (w !== size.value.w || h !== size.value.h)) size.value = { w, h };
  });
  resize.observe(svg.value!);
});

/** The press on the frame. Its window stands still while the finger is inside
 *  the picture, or the frame would run away from it. */
interface Drag {
  pointer: number; grip: GridGrip; view: GridView;
  /** the frame as the press found it, and as it is drawn */
  was: GridRect; rect: GridRect;
  /** where the finger went down and is, px; and what lay under it, in work units */
  pressed: [number, number]; finger: [number, number]; from: [number, number];
  /** a tap is no drag: it moves once the finger left where it went down */
  moved: boolean;
}
const drag = shallowRef<Drag | null>(null);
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
  ?? gridView([props.grid, ...(props.scan ? [] : [ZERO, ...(props.cuts ? [props.cuts.rect] : []), ...(props.missedAt ?? []).map(spot), ...(area.value ?? []).map(spot)])], W.value, H.value, PAD));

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
/** The handles: the square that is seen, and what the finger can take of it —
 *  44 px, but inside a small frame only its edge: its middle moves it. */
const grips = computed(() => {
  const { l, t, r, b } = box.value, ix = inward(r - l), iy = inward(b - t), OUT = 22;
  const along = (g: GridGrip) => g.x ? b - t : r - l;
  return [
    ...GRID_SIDES.map(g => {
      const x = g.x === "x0" ? l : g.x === "x1" ? r : (l + r) / 2, y = g.y === "y0" ? b : g.y === "y1" ? t : (t + b) / 2;
      const reach = g.x ? { x: g.x === "x0" ? l - OUT : r - ix, y: t + iy, w: OUT + ix, h: b - t - 2 * iy }
                        : { x: l + ix, y: g.y === "y0" ? b - iy : t - OUT, w: r - l - 2 * ix, h: OUT + iy };
      return { g, key: (g.x ?? g.y)!, x, y, reach, w: g.x ? 10 : 26, h: g.x ? 26 : 10, seen: along(g) >= 56 };
    }),
    ...GRID_CORNERS.map(g => {
      const x = g.x === "x0" ? l : r, y = g.y === "y0" ? b : t;
      return { g, key: g.x + g.y, x, y, w: 20, h: 20, seen: true,
               reach: { x: g.x === "x0" ? l - OUT : r - ix, y: g.y === "y0" ? b - iy : t - OUT, w: OUT + ix, h: OUT + iy } };
    }),
  ];
});
const label = (v: number) => fmtNum(v, props.inch ? 2 : 0);
/** Room for the longest of the frame's four numbers ("X −1234"). */
const END_W = 60;
/** Where the four numbers stand: whole in the picture, and on no line. */
const ends = computed(() => {
  const b = box.value, [ox, oy] = origin.value;
  const xAt = (x: number) => {
    const at = Math.min(Math.max(x, END_W / 2), W.value - END_W / 2), y = b.b + 28;
    // under the zero's own X stub (30 long) when it would lie on it
    const onStub = !props.scan && Math.abs(oy - (y - 4)) < 12 && at - 24 < ox + 32 && at + 24 > ox;
    return { x: at, y: Math.min(onStub ? oy + 18 : y, H.value - 5) };
  };
  // beside the frame's corners; dragged to the picture's edge: inside them
  const far = b.r + PAD.right > W.value + 1;
  const x = far ? Math.min(b.r - 18, W.value - 6) : b.r + 17;
  return { x0: xAt(b.l), x1: xAt(b.r), y0: { x, y: b.b + (far ? -14 : 4) }, y1: { x, y: far ? b.t + 22 : Math.max(b.t + 4, 14) }, side: far ? "end" as const : "start" as const };
});

function at(e: PointerEvent): [number, number] {
  const r = svg.value!.getBoundingClientRect();
  return [(e.clientX - r.left) * W.value / r.width, (e.clientY - r.top) * H.value / r.height];
}
function down(e: PointerEvent, grip: GridGrip) {
  if (!props.editable || drag.value || e.button !== 0) return;
  (e.currentTarget as Element).setPointerCapture(e.pointerId);
  const { x0, x1, y0, y1 } = props.grid, was = { x0, x1, y0, y1 }, finger = at(e);
  drag.value = { pointer: e.pointerId, grip, view: view.value, was, rect: was, pressed: finger, finger, from: fromPx(view.value, ...finger), moved: false };
}
/** The frame under the finger, in this window: past the edge the finger counts
 *  as at it — the picture opens up instead. */
function follow(d: Drag, view: GridView, finger: [number, number]) {
  if (!d.moved && Math.hypot(finger[0] - d.pressed[0], finger[1] - d.pressed[1]) < 4) return;
  const [x, y] = fromPx(view, Math.min(Math.max(finger[0], 0), W.value), Math.min(Math.max(finger[1], 0), H.value));
  drag.value = { ...d, moved: true, view, finger, rect: dragGrip(d.was, d.grip, x - d.from[0], y - d.from[1], dragStep(props.inch)) };
}
function past(d: Drag): [number, number] {
  const { grip: g, finger, pressed } = d, whole = !g.x && !g.y;
  return [whole || g.x ? pastEdge(finger[0], pressed[0], W.value) : 0, whole || g.y ? pastEdge(finger[1], pressed[1], H.value) : 0];
}
let frame = 0, last = 0;
function open(now: number) {
  const d = drag.value, [ex, ey] = d ? past(d) : [0, 0];
  if (!d || (!ex && !ey)) { frame = 0; return; }
  follow(d, openView(d.view, ex, ey, now - last, W.value, dragStep(props.inch)), d.finger);
  last = now;
  frame = requestAnimationFrame(open);
}
function move(e: PointerEvent) {
  const d = drag.value;
  if (!d || d.pointer !== e.pointerId) return;
  follow(d, d.view, at(e));
  if (!frame && past(drag.value!).some(v => v)) { last = performance.now(); frame = requestAnimationFrame(open); }
}
/** Released: the frame is the operator's. Cancelled (a second finger, the
 *  system): nothing happened. */
function end(e: PointerEvent, take: boolean) {
  const d = drag.value;
  if (!d || d.pointer !== e.pointerId) return;
  letGo();
  const was = props.grid;
  if (take && props.editable && (["x0", "x1", "y0", "y1"] as const).some(k => d.rect[k] !== was[k])) emit("change", d.rect);
}
function letGo() { drag.value = null; cancelAnimationFrame(frame); frame = 0; }
onUnmounted(() => { letGo(); resize?.disconnect(); });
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
      <!-- Inside the frame: the whole of it -->
      <rect class="frame" :class="{ takes: editable }" data-grip="body" :x="box.l" :y="box.t" :width="box.r - box.l" :height="box.b - box.t"
            @pointerdown="down($event, GRID_BODY)" @pointermove="move" @pointerup="end($event, true)" @pointercancel="end($event, false)" @lostpointercapture="end($event, false)" />
      <circle v-for="(p, i) in dots" :key="i" class="point" :cx="p[0]" :cy="p[1]" r="4" />
      <template v-if="scan">
        <g v-for="(p, i) in touched" :key="`h${i}`" class="touched">
          <circle :cx="p.at[0]" :cy="p.at[1]" r="6" :style="{ '--share': p.share }" />
          <text v-if="roomy" :x="p.at[0]" :y="p.at[1] + 18" text-anchor="middle">{{ p.z }}</text>
        </g>
        <circle v-if="next" class="nextPoint" :cx="next[0]" :cy="next[1]" r="11" />
      </template>
      <g class="ends">
        <text v-if="!(scan && roomy)" :x="ends.x0.x" :y="ends.x0.y" text-anchor="middle">X {{ label(shown.x0) }}</text>
        <text v-if="!(scan && roomy)" :x="ends.x1.x" :y="ends.x1.y" text-anchor="middle">X {{ label(shown.x1) }}</text>
        <text :x="ends.y0.x" :y="ends.y0.y" :text-anchor="ends.side">Y {{ label(shown.y0) }}</text>
        <text :x="ends.y1.x" :y="ends.y1.y" :text-anchor="ends.side">Y {{ label(shown.y1) }}</text>
      </g>
      <!-- What is seen of a handle, and what the finger can take around it -->
      <g v-for="k in grips" v-show="editable" :key="k.key" class="gridGrip" :data-grip="k.key"
         @pointerdown="down($event, k.g)" @pointermove="move" @pointerup="end($event, true)" @pointercancel="end($event, false)" @lostpointercapture="end($event, false)">
        <rect class="reach" :x="k.reach.x" :y="k.reach.y" :width="Math.max(k.reach.w, 0)" :height="Math.max(k.reach.h, 0)" />
        <rect v-if="k.seen" class="knob" :x="k.x - k.w / 2" :y="k.y - k.h / 2" :width="k.w" :height="k.h" rx="4" />
      </g>
      <!-- over the squares: a corner that missed is the one to drag -->
      <path v-for="(p, i) in missed" :key="`m${i}`" class="missedPoint" :d="`M${p[0] - 6} ${p[1] - 6}l12 12m0 -12l-12 12`" />
    </template>
  </svg>
</template>

<style scoped>
/* The pane must not scroll under a dragged frame. */
.gridPicture { display: block; width: 100%; height: 100%; touch-action: none; }
/* Only the frame and its handles take a press: a point lies on the frame. */
.gridPicture :is(text, circle, path) { pointer-events: none; }
.gridPicture text { font-family: var(--font-sans); font-size: var(--fs-base); font-variant-numeric: tabular-nums; fill: var(--fg); }
.gridPicture .ends text { paint-order: stroke; stroke: var(--bg); stroke-width: 4; }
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
.missedPoint { fill: none; stroke: var(--danger-text); stroke-width: 4; filter: drop-shadow(0 0 1px var(--panel)) drop-shadow(0 0 1px var(--panel)); }
.nextPoint { fill: none; stroke: var(--fg); stroke-width: 3; }
.gridGrip, .frame.takes { cursor: grab; }
:is(.gridGrip, .frame.takes):active { cursor: grabbing; }
.reach { fill: transparent; }
.knob { fill: var(--info-text); }
</style>
