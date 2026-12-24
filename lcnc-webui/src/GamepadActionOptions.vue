<script setup lang="ts">
// The fixed choices of a pad button, as a component of their own: a row that
// renders again for its STATE never writes the options again — Firefox
// rebuilds an OPEN dropdown on any change inside it (Codex R792 MT792-03:
// 12 writes per row and state otherwise).
import { GAMEPAD_ACTIONS } from "./defaults";
</script>

<template>
  <option v-for="a in GAMEPAD_ACTIONS" :key="a.value" :value="a.value">{{ a.label }}</option>
</template>
