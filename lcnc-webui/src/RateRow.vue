<script setup lang="ts">
// One rate of the Speeds block (speeds plan v5 S2, operator variant C
// 2026-12-19): row 1 the name and the value, row 2 − | slider | + | reset —
// one template in both orientations. The slider drags RELATIVELY on touch
// (MachineSlider, S1); − / + step once per PRESS (`rateStepFrom`: never the
// wrong way from a value outside the range); the reset returns to its value.
// The row decides nothing about sending: it emits `commit` with the new
// value and `reset`; the owner sends (overrides) or stores (jog speeds).
import { computed, ref } from "vue";
import { Minus, Plus } from "lucide-vue-next";
import MachineBtn from "./MachineBtn.vue";
import MachineSlider from "./MachineSlider.vue";
import type { InputType } from "./machineControls";
import { rateStepFrom } from "./sliderGesture";
import { NO_VALUE } from "./format";

const props = defineProps<{
  /** The row's visible name ("Feed", "Jog"). */
  label: string;
  /** What − / + and the slider are named for ("feed override", "jog speed"). */
  name: string;
  /** Jog rows are preselections (gate always, BG-05); override rows act. */
  kind: "jog" | "override";
  /** The slider's catalog input (its gate). */
  gate: InputType;
  /** The value the row stands at (the owner's pending ?? status); null: not
   *  reported — the text reads "—" and the bar stands at the reset value. */
  modelValue: number | null;
  /** The value's text ("100 %", "3000 mm/min"). */
  format: (v: number) => string;
  /** The value the reset returns to — the value text warns away from it. */
  resetValue: number;
  /** The reset button's text and its name. */
  resetText: string;
  resetLabel: string;
  min: number;
  max: number;
  /** The slider's resolution. */
  step: number;
  /** One − / + press. */
  pressStep: number;
  disabled?: boolean;
  /** A value handed over and not yet echoed: the value text reads muted. */
  pending?: boolean;
}>();

const emit = defineEmits<{
  (e: "commit", v: number): void;
  (e: "reset"): void;
}>();

// A touch drag's draft (MachineSlider `draft`) and a native drag's value
// (mouse, keyboard): what the row shows until the change commits it. The
// native value goes back INTO the slider as its model: the slider binds
// `:value` from its model, and any re-render of it (the value text follows
// the drag) would patch the input back to the status value under the mouse.
const draft = ref<number | null>(null);
const local = ref<number | null>(null);
const shown = computed(() => draft.value ?? local.value ?? props.modelValue);
const text = computed(() => (shown.value == null ? NO_VALUE : props.format(shown.value)));
// An override away from 100 % warns; a jog speed is a preselection — any
// value is normal.
const warn = computed(() => props.kind === "override" && !props.pending
  && shown.value != null && shown.value !== props.resetValue);

function onChange() {
  const v = local.value;
  local.value = null;
  if (v != null && v !== props.modelValue) emit("commit", v);
}

function press(dir: 1 | -1) {
  // Unknown: a step has nothing to step from (the controls are closed then).
  const from = shown.value;
  if (from == null) return;
  const v = rateStepFrom(from, dir, props.min, props.max, props.pressStep);
  if (v !== from) emit("commit", v);
}

/** − / + step once per PRESS: a held key repeats the activation of a focused
 *  button — a repeat is no new press (as Spindle ±, F4). */
function noRepeat(e: KeyboardEvent) {
  if (e.repeat && (e.key === "Enter" || e.key === " ")) e.preventDefault();
}

const lowerName = computed(() => `Lower ${props.name}`);
const raiseName = computed(() => `Raise ${props.name}`);
const sliderName = computed(() => props.name.charAt(0).toUpperCase() + props.name.slice(1));
</script>

<template>
  <div class="rateRow">
    <span class="label-muted rateLabel">{{ label }}</span>
    <span class="val-mono rateValue" :class="{ warn, 'text-muted': pending }">{{ text }}</span>
    <!-- a glyph names nothing: the name says the action -->
    <MachineBtn v-if="kind === 'jog'" type="jogSpeedStep" :aria-label="lowerName" :title="lowerName" @keydown="noRepeat" @click="press(-1)"><Minus :size="14" /></MachineBtn>
    <MachineBtn v-else type="rateStep" :disabled="disabled" :aria-label="lowerName" :title="lowerName" @keydown="noRepeat" @click="press(-1)"><Minus :size="14" /></MachineBtn>
    <MachineSlider drag="relative" :gate="gate" :aria-label="sliderName" :aria-valuetext="text"
                   :modelValue="local ?? modelValue ?? resetValue" :min="min" :max="max" :step="step" :disabled="disabled"
                   class="rateSlider"
                   @draft="draft = $event"
                   @update:modelValue="(v: number | undefined) => { if (v != null) local = v }"
                   @change="onChange" />
    <MachineBtn v-if="kind === 'jog'" type="jogSpeedStep" :aria-label="raiseName" :title="raiseName" @keydown="noRepeat" @click="press(1)"><Plus :size="14" /></MachineBtn>
    <MachineBtn v-else type="rateStep" :disabled="disabled" :aria-label="raiseName" :title="raiseName" @keydown="noRepeat" @click="press(1)"><Plus :size="14" /></MachineBtn>
    <!-- A reset shows the value it returns to and names it (N90) -->
    <MachineBtn v-if="kind === 'jog'" type="jogSpeedReset" class="rateReset" :aria-label="resetLabel" :title="resetLabel" @click="emit('reset')">{{ resetText }}</MachineBtn>
    <MachineBtn v-else type="overrideReset" class="rateReset" :aria-label="resetLabel" :title="resetLabel" @click="emit('reset')">{{ resetText }}</MachineBtn>
  </div>
</template>
