<script setup lang="ts">
// THE probe and THE cutter of every guided picture and step glyph (operator
// 2026-12-26: one shape each, not another one per picture): one holder, its
// tip at (x, tip) of the drawing it stands in, one line width at any size.
withDefaults(defineProps<{ kind: "probe" | "mill"; x: number; tip: number; scale?: number; label?: string; lit?: boolean; touched?: boolean; line?: number }>(),
  { scale: 0.85, line: 3 });
/** From the holder's top to the tip, both kinds. */
const TIP = 116;
</script>

<template>
  <g class="toolGlyph" :class="{ lit, touched }" :transform="`translate(${x} ${tip - TIP * scale}) scale(${scale})`" :stroke-width="line / scale">
    <template v-if="kind === 'probe'"><path d="M0 60v44" /><circle class="ball" cx="0" cy="108" r="8" /></template>
    <path v-else class="body" d="M-8 60v56h16v-56M-8 74l16 9M-8 89l16 9M-8 104l16 9" />
    <path class="body" d="M-22 0h44v46l-11 14h-22l-11-14z" />
    <text v-if="label" x="0" y="33" text-anchor="middle">{{ label }}</text>
  </g>
</template>

<style scoped>
.toolGlyph { stroke: currentColor; fill: none; stroke-linejoin: round; stroke-linecap: round; }
.body { fill: var(--panel); }
.ball { fill: currentColor; }
.touched .ball { fill: var(--warn); stroke: var(--warn-text); }
.lit .body { fill: color-mix(in oklab, var(--ok) var(--tint-active), var(--panel)); }
.toolGlyph text { font: var(--fw-bold) var(--fs-lg) var(--font-sans); fill: var(--fg); stroke: none; }
</style>
