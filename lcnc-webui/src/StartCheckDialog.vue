<script setup lang="ts">
// The start question (start message, plans v2 + v3, Codex R502–R504): a
// machine flow — it closes by its own buttons only, focus starts on the
// container (no button under Enter or Space), its action is a HOLD (never a
// key) in its own slot whose box never moves when its words change
// (stable-width). What it shows and sends comes from startCheck.ts; App owns
// the attempt (startAttempt.ts) and opens it held through the press that
// caused it (heldThroughPress).
import DialogFrame from "./DialogFrame.vue";
import MachineBtn from "./MachineBtn.vue";
import HelpIcon from "./HelpIcon.vue";
import Gate from "./Gate.vue";
import { fmtPct } from "./format";
import type { StartLine, StartLineTone } from "./startCheck";

defineProps<{
  title: string;
  help: string;
  lines: StartLine[];
  consequence: string | null;
  /** The action: its words, the ones it may become (the slot keeps the
   *  widest), its catalog type and its hold binding. */
  label: string;
  labels: string[];
  type: "start" | "startAsk" | "step" | "stepAsk";
  holdKey: string;
}>();
const emit = defineEmits<{ (e: "cancel"): void; (e: "confirm"): void }>();

const TONE: Record<StartLineTone, string> = { muted: "", warn: "text-warn", ok: "text-ok", danger: "text-danger" };
</script>

<template>
  <DialogFrame kind="flow" initial-focus="container" data-start-ask>
    <template #title>{{ title }}<HelpIcon label="Start before the check">{{ help }}</HelpIcon></template>
    <div class="dialogBody stack-tight">
      <div v-for="(l, i) in lines" :key="i" class="stack-micro" data-start-line>
        <span :class="TONE[l.tone]">{{ l.text }}</span>
        <div v-if="l.frac != null" class="row-tight">
          <div class="progressTrack" role="progressbar" :aria-label="l.text"
               :aria-valuenow="Math.round(l.frac * 100)" aria-valuemin="0" aria-valuemax="100">
            <div class="progressFill" :style="{ width: `${l.frac * 100}%` }"></div>
          </div>
          <span class="mono">{{ fmtPct(l.frac) }}</span>
        </div>
      </div>
      <span v-if="consequence" class="text-muted" data-start-consequence>{{ consequence }}</span>
    </div>
    <template #actions>
      <MachineBtn type="dialogCancel" @click="emit('cancel')">Cancel</MachineBtn>
      <!-- A program start under its own gate like every start dialog's
           confirm (GcodePanel's run from line): `step` for a step, else `run` -->
      <Gate :gate="type === 'step' || type === 'stepAsk' ? 'step' : 'run'" class="row-controls">
        <MachineBtn :type="type" :hold-key="holdKey" data-start-action @click="emit('confirm')">
          <span class="stable-width"><span v-for="w in labels" :key="w" :class="{ alt: w !== label }">{{ w }}</span></span>
        </MachineBtn>
      </Gate>
    </template>
  </DialogFrame>
</template>
