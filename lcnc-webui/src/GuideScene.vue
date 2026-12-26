<script setup lang="ts">
// The surface map's four side pictures (operator 2026-12-26: the picture says
// what to do, not a text): the tool to change to, where the probe goes, the two
// heights of a scan, and what the compensation does to the cut. The numbers
// shown are the machine's and the fields' own.
import { computed } from "vue";
import { NO_VALUE } from "./format";
import ToolGlyph from "./ToolGlyph.vue";

const props = defineProps<{
  scene: "probe" | "zero" | "heights" | "cut";
  /** the tool in the spindle; null = not read, 0 = none */
  tool: number | null;
  probeTool: number;
  /** the compensation's pin; null = not read */
  on: boolean | null;
  safeZ: number;
  depth: number;
  /** the probe's input is up */
  touched: boolean;
  /** where the corner probe may stand: this far in from both sides, and this
   *  far up — what the job runs with; null = not read */
  stepOff: number | null;
  maxZ: number | null;
  /** "mm" or "inch" */
  unit: string;
}>();

/** The ONE arrow: one line width, one head. */
function arrow(x1: number, y1: number, x2: number, y2: number): string {
  const l = Math.hypot(x2 - x1, y2 - y1), ux = (x2 - x1) / l, uy = (y2 - y1) / l, h = 11, w = 8;
  return `M${x1} ${y1}L${x2} ${y2}M${x2 - ux * h - uy * w} ${y2 - uy * h + ux * w}L${x2} ${y2}L${x2 - ux * h + uy * w} ${y2 - uy * h - ux * w}`;
}
const named = (t: number) => `T${t}`;
const reach = (v: number | null) => v === null ? NO_VALUE : `${v} ${props.unit}`;
/** Another tool stands in the spindle: from it to the probe. */
const other = computed(() => props.tool !== null && props.tool !== 0 && props.tool !== props.probeTool ? props.tool : null);

// The heights: Safe Z and the search's end stand still, the part's zero lies
// between them in proportion — below the search's end when it stops short of it.
const SAFE = 58, END = 148;
const zeroY = computed(() => {
  const y = SAFE + (END - SAFE) * props.safeZ / props.depth;
  return Number.isFinite(y) ? Math.min(Math.max(y, 40), 166) : 112;
});
/** Where the search ends, over the part's zero. */
const end = computed(() => {
  const z = props.safeZ - props.depth;
  return Number.isFinite(z) ? `${z < 0 ? "−" : ""}${Number(Math.abs(z).toFixed(3))}` : null;
});
const WAVE = "c60-42 110-6 170-30s120-18 250 6";
const TAG = computed(() => props.on === null ? { cls: "", text: NO_VALUE } : props.on ? { cls: "on", text: "ON" } : { cls: "off", text: "OFF" });
</script>

<template>
  <svg v-if="scene === 'probe'" class="guideScene" viewBox="0 0 496 176" role="img"
       :aria-label="other !== null ? `Change ${named(other)} for the probe ${named(probeTool)}` : `The probe ${named(probeTool)}`">
    <template v-if="other !== null">
      <ToolGlyph kind="mill" :x="160" :tip="163" :scale="1.3" :label="named(other)" />
      <path class="arrow" :d="arrow(214, 72, 282, 72)" />
    </template>
    <ToolGlyph kind="probe" :x="other !== null ? 336 : 248" :tip="163" :scale="1.3" :label="named(probeTool)" lit :touched="touched" />
    <text v-if="touched" class="touchedText" :x="other !== null ? 372 : 284" y="156">Touched</text>
  </svg>

  <svg v-else-if="scene === 'zero'" class="guideScene" viewBox="0 0 496 176" role="img" :aria-label="`The probe above the part's front left corner: at most ${reach(stepOff)} from it and ${reach(maxZ)} above`">
    <path class="stock" d="M96 90l114-46 114 46-114 52z" /><path class="solid" d="M96 90v22l114 54 114-54v-22M210 142v24" />
    <g class="axes"><path class="axisX" d="M210 142l48-22" /><path class="axisY" d="M210 142l-48-22" /><path class="axisZ" d="M210 142v-34" /></g>
    <g class="big"><text x="270" y="160">X</text><text x="136" y="160">Y</text><text x="188" y="118">Z</text></g>
    <g class="mark"><ellipse cx="229" cy="122" rx="15" ry="7" /><path d="M229 98v20" stroke-dasharray="4 5" /><path d="M243 116l83-74" /></g>
    <text class="strong" x="332" y="38">Jog here first</text>
    <text x="332" y="58">≤ {{ reach(stepOff) }} from the corner</text>
    <text x="332" y="76">≤ {{ reach(maxZ) }} above</text>
    <ToolGlyph kind="probe" :x="229" :tip="94" :scale="0.52" />
  </svg>

  <svg v-else-if="scene === 'heights'" class="guideScene" viewBox="0 0 496 176" role="img"
       :aria-label="`The probe crosses at Safe Z ${safeZ} and searches ${depth} down`">
    <g :transform="`translate(0 ${zeroY})`">
      <path class="clamp" d="M306 22v-44h44v44z" />
      <path class="stock" d="M40 26c60-30 110-6 160-24s110-14 180 1V400H40z" />
      <path class="zeroLine" d="M40 0H470" /><circle class="dot" cx="40" cy="0" r="6" />
      <text x="6" y="-10">Z 0</text>
      <text x="328" y="-27" text-anchor="middle">Your clamps?</text>
    </g>
    <g class="mark"><path :d="`M40 ${SAFE}H470`" /><path :d="`M40 ${END}H470`" stroke-dasharray="8 6" /></g>
    <path class="arrow" :d="arrow(134, 42, 214, 42) + arrow(228, 64, 228, 102) + arrow(458, 64, 458, 144)" />
    <ToolGlyph kind="probe" :x="113" :tip="57" :scale="0.45" />
    <text x="420" y="50" text-anchor="middle">Safe Z {{ safeZ }}</text>
    <text x="446" y="108" text-anchor="end">Depth {{ depth }}</text>
    <text v-if="end !== null" x="420" y="167" text-anchor="middle">Z {{ end }}</text>
  </svg>

  <svg v-else class="guideScene" viewBox="0 0 496 176" role="img" :aria-label="`Compensation ${TAG.text}`">
    <defs><clipPath id="guideHump"><path :d="`M20 134${WAVE}V166H20z`" /></clipPath></defs>
    <g transform="translate(18 0)">
      <path class="stock" :d="`M20 134${WAVE}V166H20z`" />
      <path v-if="on === true" class="follows" :d="`M20 139${WAVE}`" />
      <template v-else-if="on === false">
        <path class="straight" d="M20 113H440" />
        <g clip-path="url(#guideHump)"><rect class="tooDeep" x="20" y="80" width="420" height="33" /><path class="cutsIn" d="M20 113H440" /></g>
      </template>
      <ToolGlyph kind="mill" :x="on === false ? 70 : 190" :tip="on === false ? 113 : on === true ? 108 : 76" :scale="0.6" />
      <g class="tag" :class="TAG.cls">
        <rect x="322" y="8" width="124" height="54" rx="8" />
        <text class="small" x="384" y="28" text-anchor="middle">Compensation</text>
        <text class="big" x="384" y="52" text-anchor="middle">{{ TAG.text }}</text>
      </g>
    </g>
  </svg>
</template>

<style scoped>
.guideScene { display: block; width: 100%; height: 100%; stroke-linejoin: round; stroke-linecap: round; }
.guideScene text { font: var(--fw-semibold) var(--fs-base) var(--font-sans); font-variant-numeric: tabular-nums; fill: var(--fg); }
.guideScene :is(.strong, .big) { font-weight: var(--fw-bold); font-size: var(--fs-lg); }
.guideScene :is(.big text, text.big) { font-weight: var(--fw-bold); font-size: var(--fs-2xl); }
.guideScene text.small { font-size: var(--fs-sm); }
.guideScene .touchedText { fill: var(--warn-text); font-weight: var(--fw-bold); }
.stock { fill: var(--pic-stock); stroke: currentColor; stroke-width: 3; }
.solid { fill: none; stroke: currentColor; stroke-width: 3; }
.arrow { fill: none; stroke: var(--info-text); stroke-width: 3.5; }
.mark { fill: none; stroke: var(--info-text); stroke-width: 3; }
.mark ellipse { fill: color-mix(in oklab, var(--info) var(--tint-active), transparent); }
.axes path { fill: none; stroke-width: 5; }
.axes .axisX { stroke: var(--pic-axis-x); }
.axes .axisY { stroke: var(--pic-axis-y); }
.axes .axisZ { stroke: var(--pic-axis-z); }
.clamp { fill: none; stroke: var(--fg-muted); stroke-width: 2.5; stroke-dasharray: 6 5; }
.zeroLine { fill: none; stroke: currentColor; stroke-width: 2; stroke-dasharray: 2 5; }
.dot { fill: currentColor; }
.follows { fill: none; stroke: var(--pic-program); stroke-width: 4; }
.straight { fill: none; stroke: var(--fg-muted); stroke-width: 4; stroke-dasharray: 9 9; }
.tooDeep { fill: color-mix(in oklab, var(--danger) var(--tint-heavy), transparent); }
.cutsIn { fill: none; stroke: var(--danger); stroke-width: 6; }
.tag rect { fill: var(--panel); stroke: var(--border); stroke-width: 2; }
.tag.on rect { fill: color-mix(in oklab, var(--ok) var(--tint-active), var(--panel)); stroke: var(--ok); }
.tag.off rect { fill: color-mix(in oklab, var(--danger) var(--tint-active), var(--panel)); stroke: var(--danger); }
</style>
