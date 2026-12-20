<script setup lang="ts">
import { computed, reactive } from "vue";
import Gate from "./Gate.vue";
import MachineBtn from "./MachineBtn.vue";
import MachineSlider from "./MachineSlider.vue";
import { fmtPct } from "./format";
import { STEP_OVERRIDE, STEP_RAPID_OVERRIDE } from "./defaults";

const props = defineProps<{
  feedSlider: number;
  spindleSlider: number;
  rapidSlider: number;
  feedOvrEnabled: boolean;
  spindleOvrEnabled: boolean;
  rapidOvrAvailable: boolean;
  maxFeedOverride: number;
  minSpindleOverride: number;
  maxSpindleOverride: number;
}>();

const emit = defineEmits<{
  (e: "update:feedSlider", v: number): void;
  (e: "update:spindleSlider", v: number): void;
  (e: "update:rapidSlider", v: number): void;
  (e: "feedChange"): void;
  (e: "spindleSliderChange"): void;
  (e: "rapidChange"): void;
  (e: "overridePreset", type: "feed" | "spindle" | "rapid", percent: number): void;
}>();

// A touch drag's draft (MachineSlider `draft`): what the row shows while the
// finger moves — the model, and with it the machine, changes at the release.
const drafts = reactive({ feed: null as number | null, spindle: null as number | null, rapid: null as number | null });
const feedShown = computed(() => drafts.feed ?? props.feedSlider);
const spindleShown = computed(() => drafts.spindle ?? props.spindleSlider);
const rapidShown = computed(() => drafts.rapid ?? props.rapidSlider);
function onFeedSlider(v: number) { emit('update:feedSlider', v); }
function onSpindleSlider(v: number) { emit('update:spindleSlider', v); }
function onRapidSlider(v: number) { emit('update:rapidSlider', v); }
</script>

<template>
  <Gate gate="override" class="stripSection">
    <div class="sub">Overrides</div>
    <div class="ovrSection row-sections strip-slider-group">
      <div class="ovrCol stack-controls strip-slider-row">
        <span class="label-muted">Feed</span>
        <span class="val-mono val-slot" :class="{ warn: feedShown !== 100 }">{{ fmtPct(feedShown / 100) }}</span>
        <MachineSlider drag="relative" gate="feedOverride" aria-label="Feed override" :aria-valuetext="fmtPct(feedShown / 100)" @draft="drafts.feed = $event" :modelValue="feedSlider" @update:model-value="onFeedSlider(Number($event))" @change="emit('feedChange')" :min="0" :max="maxFeedOverride" :step="STEP_OVERRIDE" :disabled="!feedOvrEnabled" class="vSlider" />
        <MachineBtn type="overrideReset" aria-label="Reset feed override to 100 %" title="Reset feed override to 100 %" @click="emit('overridePreset', 'feed', 100)">100 %</MachineBtn>
      </div>
      <div class="ovrCol stack-controls strip-slider-row">
        <span class="label-muted">Spindle</span>
        <span class="val-mono val-slot" :class="{ warn: spindleShown !== 100 }">{{ fmtPct(spindleShown / 100) }}</span>
        <MachineSlider drag="relative" gate="spindleOverride" aria-label="Spindle override" :aria-valuetext="fmtPct(spindleShown / 100)" @draft="drafts.spindle = $event" :modelValue="spindleSlider" @update:model-value="onSpindleSlider(Number($event))" @change="emit('spindleSliderChange')" :min="minSpindleOverride" :max="maxSpindleOverride" :step="STEP_OVERRIDE" :disabled="!spindleOvrEnabled" class="vSlider" />
        <MachineBtn type="overrideReset" aria-label="Reset spindle override to 100 %" title="Reset spindle override to 100 %" @click="emit('overridePreset', 'spindle', 100)">100 %</MachineBtn>
      </div>
      <div class="ovrCol stack-controls strip-slider-row">
        <span class="label-muted">Rapid</span>
        <span class="val-mono val-slot" :class="{ warn: rapidShown !== 100 }">{{ fmtPct(rapidShown / 100) }}</span>
        <MachineSlider drag="relative" gate="rapidOverride" aria-label="Rapid override" :aria-valuetext="fmtPct(rapidShown / 100)" @draft="drafts.rapid = $event" :modelValue="rapidSlider" @update:model-value="onRapidSlider(Number($event))" @change="emit('rapidChange')" :min="25" :max="100" :step="STEP_RAPID_OVERRIDE" :disabled="!rapidOvrAvailable" class="vSlider" />
        <MachineBtn type="overrideReset" aria-label="Reset rapid override to 100 %" title="Reset rapid override to 100 %" @click="emit('overridePreset', 'rapid', 100)">100 %</MachineBtn>
      </div>
    </div>
  </Gate>
</template>

<style scoped>
.ovrSection > * { flex-shrink: 0; }
.ovrCol {
  align-items: center;
  height: 100%;
  justify-content: center;
}
/* Override percents tick while dragging — fixed slot ("120 %" = 5ch + slack)
   keeps the readout from re-centering on every digit-count change. */
.ovrCol .val-slot { --slot-w: 5.5ch; }
.vSlider {
  flex: 1;
  min-height: 0;
}

@media (orientation: portrait) {
  /* dissolve into ovrSection's shared 4-column grid
     (global strip-slider-group activates display:grid in portrait) */
  .ovrCol { display: contents; }
}
</style>
