<script setup lang="ts">
// The loaded tool's details under the HUD's tool line (plan speeds S3: the
// Tool block left the strip; operator 2026-12-19 "ein button im headup …
// der es erweitert"). Renders only: the row, the read failure and the
// re-read come from the always-mounted HUD card (hudTool.ts). Diameter and
// length stand in the tool line above (Ø / L) — one fact, one place.
import { computed } from "vue";
import { toolOffsetWord, type ToolOffsetState } from "./viewer/toolOffsetState";
import { toolTypeLabel } from "./toolTypes";
import { NO_VALUE } from "./format";
import MachineBtn from "./MachineBtn.vue";
import type { HudToolRow } from "./hudTool";

const props = defineProps<{
  toolNumber: number | null;
  row: HudToolRow | null;
  tableError: string | null;
  offsetState: ToolOffsetState;
}>();
const emit = defineEmits<{ (e: "retry"): void }>();

const offsetWarn = computed(() => props.offsetState.kind === "off" || props.offsetState.kind === "other");
const offsetWord = computed(() => toolOffsetWord(props.offsetState));
</script>

<template>
  <div class="hudToolDetails stack-tight">
    <div v-if="tableError" class="statusNote error hudToolNote" role="alert">
      <span>Tool table: {{ tableError }}</span>
      <MachineBtn type="retry" @click="emit('retry')">Retry</MachineBtn>
    </div>
    <div v-if="(toolNumber ?? 0) > 0" class="hudToolRows">
      <span class="hudToolLabel">Pocket</span><span class="mono">{{ row?.P ?? NO_VALUE }}</span>
      <span class="hudToolLabel">In effect</span><span data-tool-offset :class="{ 'text-warn': offsetWarn }">{{ offsetWord ?? NO_VALUE }}</span>
      <span class="hudToolLabel">Type</span><span>{{ row ? toolTypeLabel(row.type) : NO_VALUE }}</span>
      <span class="hudToolLabel">Description</span><span class="hudToolDesc">{{ row?.description || NO_VALUE }}</span>
    </div>
    <div v-else class="hudToolLabel">No tool loaded</div>
  </div>
</template>

<style scoped>
/* The HUD card's type scale (ThreeViewer .hudCard: every size × --hud-scale). */
.hudToolRows {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  column-gap: var(--gap-controls);
  row-gap: var(--gap-micro);
  align-items: baseline;
  font-size: calc(var(--fs-sm) * var(--hud-scale, 1));
}
.hudToolLabel {
  color: var(--fg-muted);
  font-size: calc(var(--fs-sm) * var(--hud-scale, 1));
}
.hudToolDesc {
  white-space: normal;
  overflow-wrap: anywhere;
}
/* The card ignores the pointer (the camera works through it): the re-read takes it. */
.hudToolNote { pointer-events: auto; }
</style>
