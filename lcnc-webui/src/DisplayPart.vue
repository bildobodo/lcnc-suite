<script setup lang="ts">
// A part of the page that updates — and fails — on its own (isolation,
// 2026-12-26). On the milling machine a throw inside the timeline's update
// went raw through App's own patch: every part after the viewer kept its last
// state. Vue updates a child INSIDE its parent's patch, so everything App's
// template named hung on everything before it.
//
// What stands in this component's slot is evaluated and patched by THIS
// component's own update: a job of its own in the same flush. App's template
// holds the slot function only and never patches into it (a stable compiled
// slot, a static name). A throw in there — an expression of the slot, a
// watcher's source, a failed DOM step — ends this job, reported through
// app.config.errorHandler; every other part goes on.
//
// Conditions belong INSIDE (`<DisplayPart><X v-if /></DisplayPart>`): a part
// that comes and goes is mounted and unmounted by its parent's patch, and
// taking a broken one away may throw there.
//
// The mark is the last thing it updates (displayGuard.ts): one that stays
// behind the beat names the part that stopped.
import { onUnmounted } from "vue";
import { displayBeat, partLeft } from "./displayGuard";
const props = defineProps<{ name: string }>();
defineSlots<{ default(): unknown }>();
onUnmounted(() => partLeft(props.name));   // taken away by its parent (a tab switched off): no stop
</script>

<template>
  <slot />
  <span hidden :data-display-part="name" :data-display-beat="displayBeat"></span>
</template>
