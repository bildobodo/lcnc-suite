<script setup lang="ts">
// On-screen text / code keyboard for the bottom strip (WP8, UI-15) — the
// one helper for every text-like target: the MDI line, the G-code editor,
// search and description fields. It reads the input session; the OWNER
// decides what Enter means (Apply / newline) and which navigation keys
// it offers. Pages (Code · ABC · 123 · #+=) come from textKeyboardPages.ts;
// every page has the same cell count so switching never changes the
// strip's height. Landscape: 5 rows × 6 columns + three rails inside the
// 260.5 px budget; portrait: title → pages → actions → navigation → 6 rows.
// The close X is the helper's TOP-RIGHT key in both orientations, as in the
// number keypad (design wave D7): the top of the page rail in landscape,
// the end of the page row in portrait. Every page reads row by row; the
// Code page's blocks follow the grid's width (textKeyboardPages.ts).
import { computed } from "vue";
import { X, ArrowBigUp, Delete, CornerDownLeft, ArrowLeft, ArrowRight, Undo2, Redo2 } from "lucide-vue-next";
import MachineBtn from "./MachineBtn.vue";
import { inputSession, closeTextSessionByOperator } from "./inputSession";
import { pageKeys, PAGE_ORDER, PAGE_LABELS, type KeyPage } from "./textKeyboardPages";
import { useMediaMql } from "./useMediaMql";

const props = defineProps<{
  /** Axis letters from viewer_init (useAxes upstream) — never hardcoded. */
  axes: string[];
}>();

// The content grid is 6 keys wide in landscape, 5 in portrait (the CSS
// below); the Code page lays its blocks out for that width.
const portrait = useMediaMql("(orientation: portrait)");
const keys = computed(() => pageKeys(inputSession.page, props.axes, inputSession.shift, portrait.value ? 5 : 6));
const target = computed(() => inputSession.target);
// The name starts with the visible word (WCAG 2.5.3); the MDI line's Apply
// keeps the line — Send is a hold (the editor is the other "code" session:
// a newline).
const enterTitle = computed(() =>
  inputSession.enterLabel === "newline" ? "New line"
  : inputSession.kind === "code" ? "Apply — keep the line, hold Send to send" : "Apply");
const tabOrClear = computed<"tab" | "clear" | null>(() =>
  target.value?.tab ? "tab" : target.value?.clear ? "clear" : null);

// Keys act on CLICK — the one event a pointer (tap/click) and the keyboard
// (Enter/Space on a focused key) both produce, exactly once — with
// pointerdown default-prevented: the press must never take focus from the
// owner field (a focus change would be a "leave"). Acting on pointerdown
// left a focused key dead to Enter/Space (implementation review UI-I10).
function insert(k: string) { target.value?.insert(k); }
function setPage(p: KeyPage) { inputSession.page = p; }
function keyLabel(k: string): string {
  if (k === " ") return "Space";
  if (k === "\"") return "Double quote";
  if (k === "'") return "Apostrophe";
  if (k === "`") return "Backtick";
  return k;
}
</script>

<template>
  <div class="stripSection tkStrip" :class="`tkPage-${inputSession.page}`" :data-input-area="inputSession.ownerId">
    <div class="sub">{{ inputSession.context || 'Keyboard' }}</div>
    <div class="tkRows">
      <!-- Content: 30 cells, empty ones keep the grid full. -->
      <div class="tkContent" :data-page="inputSession.page">
        <template v-for="(k, i) in keys" :key="`${inputSession.page}-${i}`">
          <MachineBtn v-if="k !== null" type="numKey" class="tkKey" :aria-label="keyLabel(k)" :title="keyLabel(k)"
                      @pointerdown.prevent @click="insert(k)" @contextmenu.prevent>{{ k }}</MachineBtn>
          <span v-else class="tkEmpty" aria-hidden="true"></span>
        </template>
      </div>

      <!-- Action rail / row: shift, backspace, enter, space. -->
      <div class="tkActions">
        <MachineBtn type="numOp" class="tkKey tkShift" :selected="inputSession.shift" :aria-pressed="inputSession.shift"
                    aria-label="Shift" title="Shift (upper case)"
                    @pointerdown.prevent @click="inputSession.shift = !inputSession.shift" @contextmenu.prevent>
          <ArrowBigUp :size="16" />
        </MachineBtn>
        <MachineBtn type="numOp" class="tkKey tkBksp" aria-label="Backspace" title="Backspace"
                    @pointerdown.prevent @click="target?.backspace()" @contextmenu.prevent>
          <Delete :size="16" />
        </MachineBtn>
        <MachineBtn type="numKey" variant="primary" class="tkKey tkEnter" :aria-label="enterTitle" :title="enterTitle"
                    @pointerdown.prevent @click="target?.enter()" @contextmenu.prevent>
          <CornerDownLeft v-if="inputSession.enterLabel === 'newline'" :size="16" />
          <template v-else>{{ inputSession.enterLabel }}</template>
        </MachineBtn>
        <MachineBtn type="numOp" class="tkKey tkSpace" aria-label="Space" title="Space"
                    @pointerdown.prevent @click="insert(' ')" @contextmenu.prevent>Space</MachineBtn>
      </div>

      <!-- Navigation rail / row: cursor, undo/redo, Tab or Clr. Cells stay
           (disabled) when the owner does not offer the action. -->
      <div class="tkNav">
        <MachineBtn type="numOp" class="tkKey" :disabled="!target?.moveCursor" aria-label="Cursor left" title="Cursor left"
                    @pointerdown.prevent @click="target?.moveCursor?.(-1)" @contextmenu.prevent><ArrowLeft :size="16" /></MachineBtn>
        <MachineBtn type="numOp" class="tkKey" :disabled="!target?.moveCursor" aria-label="Cursor right" title="Cursor right"
                    @pointerdown.prevent @click="target?.moveCursor?.(1)" @contextmenu.prevent><ArrowRight :size="16" /></MachineBtn>
        <MachineBtn type="numOp" class="tkKey" :disabled="!target?.undo" aria-label="Undo" title="Undo"
                    @pointerdown.prevent @click="target?.undo?.()" @contextmenu.prevent><Undo2 :size="16" /></MachineBtn>
        <MachineBtn type="numOp" class="tkKey" :disabled="!target?.redo" aria-label="Redo" title="Redo"
                    @pointerdown.prevent @click="target?.redo?.()" @contextmenu.prevent><Redo2 :size="16" /></MachineBtn>
        <MachineBtn v-if="tabOrClear === 'tab'" type="numOp" class="tkKey" aria-label="Tab" title="Insert a tab"
                    @pointerdown.prevent @click="target?.tab?.()" @contextmenu.prevent>Tab</MachineBtn>
        <MachineBtn v-else type="numOp" class="tkKey" :disabled="tabOrClear !== 'clear'" aria-label="Clear line" title="Clear the line"
                    @pointerdown.prevent @click="target?.clear?.()" @contextmenu.prevent>Clr</MachineBtn>
      </div>

      <!-- Page rail / row: Code · ABC · 123 · #+= · close — the X placed
           top-right (CSS), last in the Tab order. -->
      <div class="tkPages">
        <MachineBtn v-for="p in PAGE_ORDER" :key="p" type="numOp" class="tkKey" :selected="inputSession.page === p"
                    :aria-pressed="inputSession.page === p" :aria-label="`${PAGE_LABELS[p]} keys`" :title="`${PAGE_LABELS[p]} keys`"
                    @pointerdown.prevent @click="setPage(p)" @contextmenu.prevent>{{ PAGE_LABELS[p] }}</MachineBtn>
        <MachineBtn type="numClose" class="tkKey tkClose" aria-label="Close keyboard" title="Close keyboard"
                    @pointerdown.prevent @click="closeTextSessionByOperator('closed by the operator')" @contextmenu.prevent>
          <X :size="20" />
        </MachineBtn>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Landscape: content block + three rails side by side, all within the
   5-row budget (5 × --key-size + 4 × --gap-tight = 236 px under the title). */
.tkRows {
  display: grid;
  grid-template-columns: auto auto auto auto;
  grid-template-areas: "content actions nav pages";
  gap: var(--gap-controls);
  flex: 1;
  min-height: 0;
}
.tkContent {
  grid-area: content;
  display: grid;
  grid-template-rows: repeat(5, var(--key-size));
  grid-template-columns: repeat(6, var(--key-size));
  gap: var(--gap-tight);
}
.tkActions {
  grid-area: actions;
  display: grid;
  grid-template-rows: repeat(5, var(--key-size));
  grid-template-columns: var(--key-action-w);
  gap: var(--gap-tight);
}
.tkShift { grid-row: 1; }
.tkBksp  { grid-row: 2; }
.tkEnter { grid-row: 3 / 5; }
.tkSpace { grid-row: 5; }
.tkNav, .tkPages {
  display: grid;
  grid-template-rows: repeat(5, var(--key-size));
  grid-template-columns: var(--key-size);
  gap: var(--gap-tight);
}
.tkNav { grid-area: nav; }
.tkPages { grid-area: pages; }
/* The X heads the page rail: the helper's top-right key (the pages fill
   rows 2–5 around it). */
.tkClose { grid-row: 1; }
.tkKey {
  min-height: 0; /* grid rows own the height — override the touch layer's button floor */
  padding-left: 0;
  padding-right: 0;
}
.tkEmpty { display: block; }

@media (orientation: portrait) {
  /* Width-limited (the strip column → 5 cells): pages, actions and
     navigation become full-width rows ABOVE six content rows, so page
     switch and Enter sit in the first three rows, never below the keys.
     The cells take EQUAL shares of the column, never narrower than
     --key-size — the four grids the same tracks, so their keys line up
     (operator 2026-11-16; plan leiste-tastatur K1). Rows stay --key-size. */
  .tkRows {
    grid-template-columns: repeat(5, minmax(var(--key-size), 1fr));
    grid-template-areas: "pages pages pages pages pages" "actions actions actions actions actions" "nav nav nav nav nav" "content content content content content";
    gap: var(--gap-tight);
  }
  .tkContent {
    grid-template-rows: repeat(6, var(--key-size));
    grid-template-columns: repeat(5, minmax(var(--key-size), 1fr));
  }
  .tkActions {
    grid-template-rows: var(--key-size);
    grid-template-columns: repeat(5, minmax(var(--key-size), 1fr));
  }
  .tkShift { grid-row: 1; grid-column: 1; }
  .tkSpace { grid-row: 1; grid-column: 2 / 4; }
  .tkBksp  { grid-row: 1; grid-column: 4; }
  .tkEnter { grid-row: 1; grid-column: 5; }
  .tkNav, .tkPages {
    grid-template-rows: var(--key-size);
    grid-template-columns: repeat(5, minmax(var(--key-size), 1fr));
    grid-auto-flow: column;
  }
  /* The end of the page row — the top-right key here too. */
  .tkClose { grid-row: 1; grid-column: 5; }
}
</style>
