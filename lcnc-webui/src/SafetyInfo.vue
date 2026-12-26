<script setup lang="ts">
// The machine info under the three safety keys (SafetyStrip's `info` slot): a
// part of its own (DisplayPart.vue), so nothing in here takes the keys along.
import { computed } from "vue";
import MachineBtn from "./MachineBtn.vue";
import { BookOpen } from "lucide-vue-next";
import { NO_VALUE } from "./format";
import { isEnabled, isEstop } from "./machineState";
import { statusCurrent } from "./ws/statusStore";
import {
  INTERP_IDLE, INTERP_READING, INTERP_PAUSED, INTERP_WAITING,
  TASK_MODE_MANUAL, TASK_MODE_AUTO, TASK_MODE_MDI,
} from "./lcnc";

const props = defineProps<{
  isHomed: boolean;
  isTeleop: boolean;
  taskMode: number;
  interpState: number;
  feedOverride: number | null;
  spindleOverride: number | null;
  rapidOverride: number | null;
  gcodes: string;
  mcodes: string;
  elapsed: string;
}>();
const emit = defineEmits<{ (e: "openActiveCodes"): void }>();

/** A status of THIS connection was adopted and is current: before it (first
 *  connect, a reconnect) every state word reads "—" — never OFF / CLEAR /
 *  UNHOMED from an empty or the old connection's status (central Abort, v2 §5). */
const known = statusCurrent;

const modeLabel = computed(() => {
  if (!known.value) return NO_VALUE;
  switch (props.taskMode) {
    case TASK_MODE_MANUAL: return "MANUAL";
    case TASK_MODE_AUTO: return "AUTO";
    case TASK_MODE_MDI: return "MDI";
    default: return NO_VALUE;
  }
});

const interpLabel = computed(() => {
  if (!known.value) return NO_VALUE;
  switch (props.interpState) {
    case INTERP_IDLE: return "IDLE";
    case INTERP_READING: return "RUNNING";
    case INTERP_PAUSED: return "PAUSED";
    case INTERP_WAITING: return "WAITING";
    default: return NO_VALUE;
  }
});

const overridesActive = computed(() =>
  (props.feedOverride != null && Math.round(props.feedOverride * 100) !== 100)
  || (props.spindleOverride != null && Math.round(props.spindleOverride * 100) !== 100)
  || (props.rapidOverride != null && Math.round(props.rapidOverride * 100) !== 100)
);

// Portrait with an input helper open: this info stays wherever the
// column holds the helper with it and folds only where it would not
// (operator 2026-10-29; App measures, safetyFold.ts). Folded, the section is
// its title and the three safety buttons: at 150 % on 900 × 1200 the
// detail (172 CSS px) left the keyboard below the fold (implementation
// review UI-I08), and a four-row form missed by 11 px whenever the header
// wrapped one line more. What the detail said stays readable meanwhile:
// the banner above names the machine state (IDLE / RUNNING / NOT HOMED /
// E-STOP / OFF), E-Stop and power are the buttons' own labels; Motion,
// Elapsed, overrides and the active codes return when the helper closes.
// The safety buttons never move (WP4 pinned controls) — the detail sits
// below them; landscape never folds (fixed section height).

// the block's name carries the codes it shows (WCAG 2.5.3), none before a status
const codesLabel = computed(() =>
  ["Active codes", props.gcodes, props.mcodes].filter(Boolean).join(" ") + " — open in the G-code reference");
</script>

<template>
  <!-- Machine Status Detail — state WORDS, the banner's vocabulary (ACTIVE/CLEAR,
       ON/OFF, HOMED/UNHOMED), never TRUE/FALSE (design wave D0, UI-N06) -->
  <div class="statusDetail inset-panel scroll-thin">
    <div class="statusCols">
      <div class="statusCol stack-tight">
        <div class="statusRow"><span class="label-muted md">E-Stop</span><span class="val-status md" :class="!known ? '' : isEstop ? 'bad' : 'ok'"><span class="stable-width"><span :class="{ alt: !known || !isEstop }">ACTIVE</span><span :class="{ alt: !known || isEstop }">CLEAR</span><span :class="{ alt: known }">{{ NO_VALUE }}</span></span></span></div>
        <div class="statusRow"><span class="label-muted md">Power</span><span class="val-status md" :class="!known ? '' : isEnabled ? 'ok' : 'muted'"><span class="stable-width"><span :class="{ alt: !known || !isEnabled }">ON</span><span :class="{ alt: !known || isEnabled }">OFF</span><span :class="{ alt: known }">{{ NO_VALUE }}</span></span></span></div>
        <div class="statusRow"><span class="label-muted md">Axes</span><span class="val-status md" :class="!known ? '' : isHomed ? 'ok' : 'bad'"><span class="stable-width"><span :class="{ alt: !known || !isHomed }">HOMED</span><span :class="{ alt: !known || isHomed }">UNHOMED</span><span :class="{ alt: known }">{{ NO_VALUE }}</span></span></span></div>
        <div class="statusRow"><span class="label-muted md">Overrides</span><span class="val-status md" :class="known && overridesActive ? 'warn' : ''"><span class="stable-width"><span :class="{ alt: !known || !overridesActive }">ACTIVE</span><span :class="{ alt: !known || overridesActive }">NONE</span><span :class="{ alt: known }">{{ NO_VALUE }}</span></span></span></div>
      </div>
      <div class="statusCol stack-tight">
        <div class="statusRow"><span class="label-muted md">Mode</span><span class="val-status md"><span class="stable-width"><span :class="{ alt: modeLabel !== 'MANUAL' }">MANUAL</span><span :class="{ alt: modeLabel !== 'AUTO' }">AUTO</span><span :class="{ alt: modeLabel !== 'MDI' }">MDI</span><span :class="{ alt: modeLabel !== NO_VALUE }">{{ NO_VALUE }}</span></span></span></div>
        <div class="statusRow"><span class="label-muted md">Interp</span><span class="val-status md"><span class="stable-width"><span :class="{ alt: interpLabel !== 'IDLE' }">IDLE</span><span :class="{ alt: interpLabel !== 'RUNNING' }">RUNNING</span><span :class="{ alt: interpLabel !== 'PAUSED' }">PAUSED</span><span :class="{ alt: interpLabel !== 'WAITING' }">WAITING</span><span :class="{ alt: interpLabel !== NO_VALUE }">{{ NO_VALUE }}</span></span></span></div>
        <div class="statusRow"><span class="label-muted md">Motion</span><span class="val-status md"><span class="stable-width"><span :class="{ alt: !known || !isTeleop }">WORLD</span><span :class="{ alt: !known || isTeleop }">JOINT</span><span :class="{ alt: known }">{{ NO_VALUE }}</span></span></span></div>
        <div class="statusRow"><span class="label-muted md">Elapsed</span><span class="val-status md mono">{{ elapsed }}</span></div>
      </div>
    </div>
    <div class="sep"></div>
    <!-- One tap opens the G-code reference on "Active now" (operator
         2026-10-03, variant B: one big target, the strip unchanged). -->
    <MachineBtn type="activeCodes" class="codesRow" :aria-label="codesLabel"
                title="Open the active codes in the G-code reference"
                @click="emit('openActiveCodes')">
      <!-- G over M by a gap: a .sep is a SECTION rule, never inside a control -->
      <span class="stack-tight">
        <span class="codesHead"><span class="codes-value">{{ gcodes }}</span><BookOpen :size="14" class="codesIcon" aria-hidden="true" /></span>
        <span class="codes-value">{{ mcodes }}</span>
      </span>
    </MachineBtn>
  </div>
</template>

<style scoped>
/* ── Status detail ── */
.statusDetail {
  flex: 1;
  min-height: 0;
  min-width: 0;
  overflow: auto;
}
/* Portrait: the status columns need 240 px of the 280 px column's 236–246
   (see .statusCols in style.css); the side padding gives 8 of them back.
   Layout only — the inset panel keeps its look. */
@media (orientation: portrait) {
  .statusDetail { padding-inline: var(--gap-tight); }
}
.codesRow {
  /* Prevent codes from widening the strip — wrap within status column width.
     The button reaches into the detail's side padding, so its text lines up
     with the rows above and its tint has room. */
  width: 0;
  min-width: calc(100% + 2 * var(--gap-tight));
  margin-inline: calc(-1 * var(--gap-tight));
}
.codesHead { display: flex; align-items: flex-start; gap: var(--gap-tight); }
.codesHead .codes-value { flex: 1; min-width: 0; }
.codesIcon { flex: none; color: var(--fg-muted); }
.codes-value {
  word-break: keep-all;
  overflow-wrap: normal;
}
</style>
