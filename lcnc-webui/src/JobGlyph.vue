<script setup lang="ts">
// What a zero's job touches, in its button: the corner from both sides and
// from above, or the top alone.
defineProps<{ job: "corner" | "z" }>();
</script>

<template>
  <svg class="jobGlyph" viewBox="0 0 28 22" aria-hidden="true">
    <path d="M10 11h17M10 11v10" /><path v-if="job === 'z'" d="M10 11H1" />
    <path d="M18 1v7M15 5l3 3 3-3" class="glyphMove" />
    <path v-if="job === 'corner'" d="M0 16h7M4 13l3 3-3 3" class="glyphMove" />
  </svg>
</template>

<style scoped>
.jobGlyph { width: 25px; height: 20px; margin-right: var(--gap-tight); fill: none; stroke: currentColor; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.glyphMove { stroke: var(--info-text); }
</style>
