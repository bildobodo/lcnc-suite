<script setup lang="ts">
// The compensation's question (compAsk.ts): one window, four states. The
// answer is the gateway's to carry out — switch, see it on the machine, go on —
// and its reply is said here; the window goes with the question.
import { computed, ref, watch } from "vue";
import { ArrowDown, ArrowUp } from "lucide-vue-next";
import DialogFrame from "./DialogFrame.vue";
import MachineBtn from "./MachineBtn.vue";
import { fmtQty } from "./format";
import { atRest, type CompAsk, type CompChoice } from "./compAsk";

const props = defineProps<{
  ask: CompAsk;
  eoffsetZ: number | null;
  /** A rotary axis or kinematics that switch: no ON there (the gateway refuses it), so none is offered. */
  canTilt: boolean;
  linearUnit: string;
  /** Sends the answer (App's fire) and resolves with its reply; null: none came. */
  send: (ask: number, choice: CompChoice) => Promise<{ ok?: boolean; error?: string } | null>;
}>();
const emit = defineEmits<{ (e: "abort"): void }>();

const sending = ref<CompChoice | null>(null);
const refusal = ref<string | null>(null);
watch(() => props.ask.id, () => { sending.value = null; refusal.value = null; });

const tool = computed(() => (props.ask.tool ? `T${props.ask.tool}` : "the tool"));
const title = computed(() => props.ask.kind === "measure" ? `Compensation off to measure ${tool.value}?`
  : props.ask.kind === "end" ? "Keep the compensation on?" : props.canTilt ? "Compensation stays off" : "Compensation on again?");
/** Switched off, Z gives the offset back. */
const move = computed(() => (props.eoffsetZ === null ? null : -props.eoffsetZ));

async function answer(choice: CompChoice) {
  if (sending.value) return;
  const id = props.ask.id;
  sending.value = choice;
  refusal.value = null;
  const r = await props.send(id, choice);
  if (props.ask.id !== id) return;
  sending.value = null;
  if (r?.ok !== true) refusal.value = r?.error ?? "No reply — outcome unknown";
}
</script>

<template>
  <DialogFrame kind="flow" initial-focus="container" :title="title">
    <div class="dialogBody">
      <div v-if="ask.kind === 'again'">{{ ask.tool ? `T${ask.tool} is` : "The tool is" }} measured.<template v-if="!canTilt"> Z moves onto the map.</template></div>
      <div v-else-if="ask.kind === 'back'">Off since measuring {{ tool }}.<template v-if="!canTilt"> On: Z moves onto the map.</template></div>
      <div v-else class="row-controls" data-move>
        <span>Off: Z</span>
        <template v-if="move === null">moves by an unknown amount</template>
        <template v-else>
          <component :is="move < 0 ? ArrowDown : ArrowUp" :size="20" role="img" :aria-label="move < 0 ? 'down' : 'up'" />
          <strong class="mono">{{ fmtQty(Math.abs(move), linearUnit, 3) }}</strong>
        </template>
      </div>
      <div v-if="refusal" class="statusNote error" role="alert">{{ refusal }}</div>
    </div>
    <template #actions>
      <MachineBtn v-if="!atRest(ask)" type="abort" @click="emit('abort')" />
      <template v-if="ask.kind === 'measure'">
        <MachineBtn type="compContinue" :holdKey="`${ask.id}`" :disabled="!!sending" @click="answer('off')">{{ sending ? "Switching off…" : "Off and continue" }}</MachineBtn>
      </template>
      <template v-else-if="ask.kind === 'again'">
        <MachineBtn type="compContinueOther" :holdKey="`${ask.id}`" :disabled="!!sending" @click="answer('without')">Continue without</MachineBtn>
        <MachineBtn v-if="!canTilt" type="compContinue" :holdKey="`${ask.id}`" :disabled="!!sending" @click="answer('on')">{{ sending === "on" ? "Switching on…" : "On and continue" }}</MachineBtn>
      </template>
      <template v-else-if="ask.kind === 'end'">
        <MachineBtn type="compAnswerOther" :disabled="!!sending" @click="answer('off')">Switch off</MachineBtn>
        <MachineBtn type="compAnswer" :disabled="!!sending" @click="answer('keep')">Keep on</MachineBtn>
      </template>
      <template v-else>
        <MachineBtn type="compAnswerOther" :disabled="!!sending" @click="answer('without')">Leave off</MachineBtn>
        <MachineBtn v-if="!canTilt" type="compAnswer" :disabled="!!sending" @click="answer('on')">Switch on</MachineBtn>
      </template>
    </template>
  </DialogFrame>
</template>
