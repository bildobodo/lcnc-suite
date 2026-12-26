<script setup lang="ts">
// A step's glyph in the surface map's step row.
import type { GuideStep } from "./surfaceGuide";
import ToolGlyph from "./ToolGlyph.vue";
defineProps<{ step: GuideStep }>();
</script>

<template>
  <svg class="guideGlyph" viewBox="0 0 52 46" aria-hidden="true">
    <ToolGlyph v-if="step === 'probe'" kind="probe" :x="26" :tip="45" :scale="0.37" :line="2.5" />
    <template v-else-if="step === 'zero'">
      <path d="M8 20l18-8 18 8-18 9zM8 20v10l18 10 18-10V20M26 29v11" />
      <path class="glyphZ" d="M26 29v-22" /><circle class="origin" cx="26" cy="29" r="4" />
    </template>
    <template v-else-if="step === 'grid'">
      <rect x="6" y="4" width="40" height="38" rx="2" stroke-dasharray="4 4" />
      <template v-for="i in 3"><circle v-for="j in 3" :key="`${i}${j}`" class="dot" :cx="14 * i - 2" :cy="12 * j - 1" r="3" /></template>
    </template>
    <template v-else>
      <path d="M4 37c10-9 16 0 24-5s12-3 20 1v11H4z" />
      <ToolGlyph :kind="step === 'scan' ? 'probe' : 'mill'" :x="28" :tip="step === 'scan' ? 31 : 33" :scale="0.26" :line="2" />
    </template>
  </svg>
</template>

<style scoped>
.guideGlyph { width: 52px; height: 46px; stroke: currentColor; fill: none; stroke-width: 2.5; stroke-linejoin: round; stroke-linecap: round; }
.dot { fill: currentColor; stroke: none; }
.glyphZ { stroke: var(--pic-axis-z); }
.origin { fill: var(--pic-axis-x); stroke: none; }
</style>
