<script setup lang="ts">
// A radio group outside a FormField (Settings' sections have their own
// heading): its name, and its state against the server like any field's
// (fieldState.ts, settings package 5c).
import { stateAttrs, type FieldState } from "./fieldState";
defineProps<{ label: string; state?: FieldState }>();
</script>

<template>
  <div class="radioGroup" role="radiogroup" :aria-label="label" v-bind="stateAttrs(state)"><slot /></div>
</template>
