<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import ToolGlyph from './ToolGlyph.vue';
import { glyphAngle, guideArrow, type V3 } from './planeGraphic';
const props = defineProps<{ tool: 'probe' | 'mill' | null; from: V3 | null; to: V3 | null; retract: boolean | null }>();
const host = ref<HTMLElement | null>(null), w = ref(480), h = ref(280), id = useId();
let resize: ResizeObserver | null = null;
onMounted(() => { resize = new ResizeObserver(([e]) => { if (e) { w.value = e.contentRect.width; h.value = e.contentRect.height; } }); resize.observe(host.value!); });
onBeforeUnmount(() => resize?.disconnect());
const lift = computed(() => props.retract === true ? 28 : 0);
const size = computed(() => Math.max(.3, Math.min(2.2, w.value / 240, (h.value - 96 - lift.value) / 116)));
const top = 78;
const start = computed(() => props.from ? glyphAngle(props.from) : null), end = computed(() => props.to ? glyphAngle(props.to) : null);
const pose = (x: number, y: number, angle: number) => `translate(${x} ${y}) rotate(${angle}) translate(0 ${116 * size.value})`;
const swing = computed(() => {
  if (start.value === null || end.value === null || Math.abs(start.value - end.value) < .01) return '';
  const a = start.value * Math.PI / 180, b = end.value * Math.PI / 180, r = 116 * size.value + 12, sign = Math.sign(b - a);
  const at = (v: number): [number, number] => [w.value * .71 - r * Math.sin(v), top + r * Math.cos(v)];
  const e = at(b);
  return `M${at(a)}A${r} ${r} 0 0 ${b > a ? 1 : 0} ${e}` + guideArrow([e[0] + 9 * Math.cos(b) * sign, e[1] + 9 * Math.sin(b) * sign], e);
});
</script>
<template>
  <div ref="host" class="motionScene" data-plane-motion>
    <svg :viewBox="`0 0 ${w} ${h}`" role="img" :aria-labelledby="id">
      <title :id="id">Machine Z up, then the head joints B and C; path not checked</title>
      <text :x="w * .25" y="26" text-anchor="middle">1 · Z to Top</text>
      <text :x="w * .75" y="26" text-anchor="middle">2 · B + C</text>
      <text :x="w * .25" y="52" text-anchor="middle">{{ retract === false ? 'Already at top' : 'Machine Z top' }}</text>
      <path class="divider" :d="`M${w / 2} 66V${h - 12}`" />
      <path class="top" :d="`M${w * .08} ${top}H${w * .44}`" />
      <template v-if="tool && start !== null">
        <g v-if="retract" class="ghost" :transform="pose(w * .2, top + lift, start)"><ToolGlyph :kind="tool" :x="0" :tip="0" :scale="size" /></g>
        <g :transform="pose(w * .2, top, start)"><ToolGlyph :kind="tool" :x="0" :tip="0" :scale="size" /></g>
        <path v-if="retract" class="motion" :d="guideArrow([w * .43, top + 116 * size + lift], [w * .43, top + 6])" />
        <g class="ghost" :transform="pose(w * .71, top, start)"><ToolGlyph :kind="tool" :x="0" :tip="0" :scale="size" /></g>
        <g v-if="end !== null" :transform="pose(w * .71, top, end)"><ToolGlyph :kind="tool" :x="0" :tip="0" :scale="size" /></g>
        <path class="motion" :d="swing" />
      </template>
    </svg>
  </div>
</template>
<style scoped>
.motionScene { width: 100%; height: 100%; min-height: 0; overflow: hidden; }
svg { display: block; width: 100%; height: 100%; stroke-linejoin: round; stroke-linecap: round; }
text { font: var(--fw-medium) var(--fs-base) var(--font-sans); fill: var(--fg); }
path { fill: none; stroke-width: 2; }
.divider { stroke: var(--border); stroke-width: 1; }
.top { stroke: var(--fg-muted); stroke-dasharray: 4 4; }
.motion { stroke: var(--info-text); }
.ghost { opacity: var(--opacity-muted); stroke-dasharray: 4 3; }
</style>
