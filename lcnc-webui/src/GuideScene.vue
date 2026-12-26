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
}>();

/** The ONE arrow: one line width, one head. */
function arrow(x1: number, y1: number, x2: number, y2: number): string {
  const l = Math.hypot(x2 - x1, y2 - y1), ux = (x2 - x1) / l, uy = (y2 - y1) / l, h = 11, w = 8;
  return `M${x1} ${y1}L${x2} ${y2}M${x2 - ux * h - uy * w} ${y2 - uy * h + ux * w}L${x2} ${y2}L${x2 - ux * h + uy * w} ${y2 - uy * h - ux * w}`;
}
const named = (t: number) => `T${t}`;
/** Another tool stands in the spindle: from it to the probe. */
const other = computed(() => props.tool !== null && props.tool !== 0 && props.tool !== props.probeTool ? props.tool : null);

// The heights: Safe Z and the search's end stand still, the part's zero lies
// between them in proportion — below the search's end when it stops short of it.
const SAFE = 104, END = 256;
const zeroY = computed(() => {
  const y = SAFE + (END - SAFE) * props.safeZ / props.depth;
  return Number.isFinite(y) ? Math.min(Math.max(y, 62), 288) : 194;
});
const WAVE = "c60-70 110-10 170-50s120-30 250 10";
const TAG = computed(() => props.on === null ? { cls: "", text: NO_VALUE } : props.on ? { cls: "on", text: "ON" } : { cls: "off", text: "OFF" });
</script>

<template>
  <svg v-if="scene === 'probe'" class="guideScene" viewBox="0 0 496 310" role="img"
       :aria-label="other !== null ? `Change ${named(other)} for the probe ${named(probeTool)}` : `The probe ${named(probeTool)}`">
    <template v-if="other !== null">
      <ToolGlyph kind="mill" :x="148" :tip="262" :scale="2.1" :label="named(other)" />
      <path class="arrow" :d="arrow(218, 110, 282, 110)" />
    </template>
    <ToolGlyph kind="probe" :x="other !== null ? 352 : 248" :tip="262" :scale="2.1" :label="named(probeTool)" lit />
  </svg>

  <svg v-else-if="scene === 'zero'" class="guideScene" viewBox="0 0 496 310" role="img" aria-label="The probe above the part's front left corner">
    <g transform="translate(18 0)">
      <path class="stock" d="M70 170l170-70 170 70-170 80z" /><path class="solid" d="M70 170v45l170 82 170-82v-45M240 250v47" />
      <g class="axes"><path class="axisX" d="M240 250l62-29" /><path class="axisY" d="M240 250l-62-29" /><path class="axisZ" d="M240 250v-50" /></g>
      <g class="big"><text x="306" y="252">X</text><text x="158" y="252">Y</text><text x="250" y="206">Z</text></g>
      <g class="mark"><ellipse cx="240" cy="166" rx="34" ry="15" /><path d="M240 128v36" stroke-dasharray="4 5" /><path d="M275 160l62-52" /></g>
      <text class="strong" x="342" y="104">Probe here</text>
      <ToolGlyph kind="probe" :x="240" :tip="126" />
    </g>
  </svg>

  <svg v-else-if="scene === 'heights'" class="guideScene" viewBox="0 0 496 310" role="img"
       :aria-label="`The probe crosses at Safe Z ${safeZ} and searches ${depth} down`">
    <g :transform="`translate(0 ${zeroY - 194})`">
      <path class="clamp" d="M306 230v-76h44v76z" />
      <path class="stock" d="M40 236c60-50 110-10 160-40s110-24 180 2V600H40z" />
      <path class="zeroLine" d="M40 194H470" /><circle class="dot" cx="40" cy="194" r="6" />
      <text x="6" y="182">Z 0</text>
      <text x="328" y="146" text-anchor="middle">Your clamps?</text>
    </g>
    <g class="mark"><path :d="`M40 ${SAFE}H470`" /><path :d="`M40 ${END}H470`" stroke-dasharray="8 6" /></g>
    <path class="arrow" :d="arrow(136, 88, 216, 88) + arrow(230, 108, 230, 178) + arrow(450, 108, 450, 252)" />
    <ToolGlyph kind="probe" :x="113" :tip="103" />
    <text x="410" y="96" text-anchor="middle">Safe Z {{ safeZ }}</text>
    <text x="442" y="236" text-anchor="end">Depth {{ depth }}</text>
  </svg>

  <svg v-else class="guideScene" viewBox="0 0 496 310" role="img" :aria-label="`Compensation ${TAG.text}`">
    <defs><clipPath id="guideHump"><path :d="`M20 200${WAVE}V300H20z`" /></clipPath></defs>
    <g transform="translate(18 0)">
      <path class="stock" :d="`M20 200${WAVE}V300H20z`" />
      <path v-if="on === true" class="follows" :d="`M20 208${WAVE}`" />
      <template v-else-if="on === false">
        <path class="straight" d="M20 168H440" />
        <g clip-path="url(#guideHump)"><rect class="tooDeep" x="20" y="120" width="420" height="48" /><path class="cutsIn" d="M20 168H440" /></g>
      </template>
      <ToolGlyph kind="mill" :x="on === false ? 90 : 190" :tip="on === false ? 168 : on === true ? 158 : 118" />
      <g class="tag" :class="TAG.cls">
        <rect x="322" y="14" width="124" height="54" rx="8" />
        <text class="small" x="384" y="34" text-anchor="middle">Compensation</text>
        <text class="big" x="384" y="58" text-anchor="middle">{{ TAG.text }}</text>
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
.stock { fill: var(--pic-stock); stroke: currentColor; stroke-width: 3; }
.solid { fill: none; stroke: currentColor; stroke-width: 3; }
.arrow { fill: none; stroke: var(--info-text); stroke-width: 3.5; }
.mark { fill: none; stroke: var(--info-text); stroke-width: 3; }
.mark ellipse { fill: color-mix(in oklab, var(--info) var(--tint-active), transparent); }
.axes path { fill: none; stroke-width: 7; }
.axes .axisX { stroke: var(--pic-axis-x); }
.axes .axisY { stroke: var(--pic-axis-y); }
.axes .axisZ { stroke: var(--pic-axis-z); }
.clamp { fill: none; stroke: var(--fg-muted); stroke-width: 2.5; stroke-dasharray: 6 5; }
.zeroLine { fill: none; stroke: currentColor; stroke-width: 2; stroke-dasharray: 2 5; }
.dot { fill: currentColor; }
.follows { fill: none; stroke: var(--pic-program); stroke-width: 5; }
.straight { fill: none; stroke: var(--fg-muted); stroke-width: 5; stroke-dasharray: 9 9; }
.tooDeep { fill: color-mix(in oklab, var(--danger) var(--tint-heavy), transparent); }
.cutsIn { fill: none; stroke: var(--danger); stroke-width: 7; }
.tag rect { fill: var(--panel); stroke: var(--border); stroke-width: 2; }
.tag.on rect { fill: color-mix(in oklab, var(--ok) var(--tint-active), var(--panel)); stroke: var(--ok); }
.tag.off rect { fill: color-mix(in oklab, var(--danger) var(--tint-active), var(--panel)); stroke: var(--danger); }
</style>
