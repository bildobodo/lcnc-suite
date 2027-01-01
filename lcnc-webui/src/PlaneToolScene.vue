<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import ToolGlyph from './ToolGlyph.vue';
import { glyphAngle, guideArrow, type V3 } from './planeGraphic';
const props = defineProps<{ tool: 'probe' | 'mill' | null; normal: V3 | null; phase: string }>();
const host = ref<HTMLElement | null>(null), w = ref(480), h = ref(250), id = useId();
let resize: ResizeObserver | null = null;
onMounted(() => { resize = new ResizeObserver(([e]) => { if (e) { w.value = e.contentRect.width; h.value = e.contentRect.height; } }); resize.observe(host.value!); });
onBeforeUnmount(() => resize?.disconnect());
const size = computed(() => {
  const a = tilt.value * Math.PI / 180;
  // Keep the rotated holder AND the tip inside their third. Every stage
  // shares this scale, including a tall pane with room to grow vertically.
  const extent = 22 * Math.abs(Math.cos(a)) + 116 * Math.abs(Math.sin(a));
  return Math.max(.2, Math.min(w.value / 300, (w.value / 6 - 8) / extent, (h.value - 40) / 150));
});
const top = computed(() => Math.max(30, (h.value - size.value * 130) / 2));
const tilt = computed(() => props.normal ? glyphAngle(props.normal) : 0);
const labels = ['Upright', 'Change + measure', 'Align again'];
const active = computed(() => props.phase === 'upright' ? 0 : ['change', 'confirm'].includes(props.phase) ? 1 : 2);
</script>
<template>
  <div class="toolScene stack-tight" data-plane-tool-scene>
    <div class="stageLabels"><span v-for="(label, i) in labels" :key="label" :class="{ current: i === active }">{{ label }}</span></div>
    <div ref="host" class="toolDrawing">
      <svg :viewBox="`0 0 ${w} ${h}`" role="img" :aria-labelledby="id">
        <title :id="id">Upright, change and measure the cutter, then align again; each motion needs its own hold</title>
        <text :x="w / 2" :y="top - 10" text-anchor="middle">Machine Z top</text>
        <path class="top" :d="`M8 ${top}H${w - 8}`" />
        <g :class="{ inactive: active !== 0 }"><ToolGlyph v-if="tool" :kind="tool" :x="w / 6" :tip="top + 116 * size" :scale="size" /></g>
        <g :class="{ inactive: active !== 1 }">
          <ToolGlyph kind="mill" :x="w / 2" :tip="top + 116 * size" :scale="size" />
          <path class="setter" :d="`M${w / 2 - 17 * size} ${top + 122 * size}h${34 * size}`" />
        </g>
        <text :x="w / 2" :y="top + 122 * size" dy="1.2em" text-anchor="middle">Tool setter</text>
        <g :class="{ inactive: active !== 2 }" :transform="`translate(${w * 5 / 6} ${top}) rotate(${tilt}) translate(0 ${116 * size})`">
          <ToolGlyph kind="mill" :x="0" :tip="0" :scale="size" />
        </g>
        <path v-for="part in [1, 2]" :key="part" class="motion"
          :d="guideArrow([w * part / 3 - 8, top + 90 * size], [w * part / 3 + 8, top + 90 * size])" />
      </svg>
    </div>
  </div>
</template>
<style scoped>
.toolScene { width: 100%; height: 100%; min-height: 0; padding: var(--gap-controls); }
.stageLabels { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--gap-controls); text-align: center; font-size: var(--fs-base); }
.current { color: var(--info-text); font-weight: var(--fw-bold); }
.inactive { opacity: var(--opacity-muted); }
.toolDrawing { flex: 1; min-height: 0; }
svg { display: block; width: 100%; height: 100%; stroke-linejoin: round; stroke-linecap: round; }
text { font: var(--fw-medium) var(--fs-base) var(--font-sans); fill: var(--fg); }
path { fill: none; stroke-width: 2; }
.top { stroke: var(--fg-muted); stroke-dasharray: 4 4; }
.setter { stroke: var(--fg-muted); }
.motion { stroke: var(--info-text); }
</style>
