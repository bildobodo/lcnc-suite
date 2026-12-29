// The page's measured layout and the place held through a press.
// DOM anchors stay in App; both factories run at their original setup sites: observer, watcher
// and lifecycle registration keep the order they had in App.vue.
import { computed, onMounted, onUnmounted, ref, shallowRef, watch, type Ref } from "vue";
import { NARROW_PANE_PX } from "./sidePaneNarrow";
import { keypadState } from "./useNumberKeypad";
import { activeKind, heldThroughPress, pressHolds } from "./inputSession";
import { measureStripColumn, safetyFoldNeeded } from "./safetyFold";

export function useSidePaneLayout(sidePaneEl: Ref<HTMLElement | null>) {
  // The side pane below NARROW_PANE_PX of content width is NARROW (DR
  // decision 2026-09-24; 430 px since the sixth tab, measured — see
  // sidePaneNarrow.ts): the area and the procedure become two selects on one
  // row; at 150 % portrait (271 px) tabs left fewer than two form rows of
  // content. clientWidth: layout px, the same under the tests' CSS zoom.
  const sideNarrow = ref(false);
  let sidePaneRo: ResizeObserver | null = null;
  function measureSidePane() {
    const el = sidePaneEl.value;
    if (!el) return;
    const cs = getComputedStyle(el);
    const inner = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    sideNarrow.value = inner > 0 && inner < NARROW_PANE_PX;
  }
  onMounted(() => {
    sidePaneRo = new ResizeObserver(measureSidePane);
    if (sidePaneEl.value) sidePaneRo.observe(sidePaneEl.value);
    measureSidePane();
  });
  onUnmounted(() => sidePaneRo?.disconnect());

  return { sideNarrow };
}

export function useStripLayout(isPortrait: Readonly<Ref<boolean>>, stripEl: Ref<HTMLElement | null>) {
  // Number keypad swap-in: it replaces the strip sections except the section
  // that owns the trigger field (data-strip on each strip component), which
  // stays visible so the operator keeps context and can retarget between its
  // fields. Sidepanel/dialog triggers have no owning section → only
  // SafetyStrip + keypad remain. The text keyboard replaces every section.
  const numKeypadOwner = computed(() =>
    keypadState.open
      ? keypadState.trigger?.closest("[data-strip]")?.getAttribute("data-strip") ?? null
      : null
  );
  // What the strip shows follows the session, except that nothing changes
  // under a press (inputSession.ts `heldThroughPress`): a helper closing waits
  // until the press has ended — after its click —, a helper another pointer
  // opened until every press has had its click. The press lands on the control
  // it began on (operator 2026-10-28, safety-during-edit.spec).
  const stripLayout = heldThroughPress(
    () => ({ kind: activeKind.value, numOwner: numKeypadOwner.value }),
    (v) => v.kind === null,
  );
  // The helpers render from the held layout too: a helper whose session ended
  // under a press leaves at once (UI-15a) but its PLACE stays — an empty box of
  // its laid-out size — and a helper another pointer opened appears only when
  // the layout follows (Codex R225: a touch opening MDI hid Setup under the
  // mouse still holding G55). Without the place the strip's scroll range
  // shrank under the finger and the browser clamped a sideways scroll: G55
  // slid 150 px under a 100 ms click (R224 SDE-03). Measured when a RENDERED
  // helper leaves, before Vue removes it (a sync watcher in that same task); a
  // queued helper was never rendered and owns no place — closing it again
  // keeps the shown one's (R226: its missing measurement dropped the keypad's
  // place under the held mouse).
  type HelperSlot = "text" | "number";
  const slotOf = (k: string | null): HelperSlot | null =>
    k === "code" || k === "text" ? "text" : k === "number" ? "number" : null;
  const shownHelper = computed(() => slotOf(activeKind.value));
  const heldHelper = computed(() => slotOf(stripLayout.value.kind));
  const helperPlace = shallowRef<{ at: HelperSlot; style: { width: string; height: string } } | null>(null);
  function measureHelperPlace(at: HelperSlot): typeof helperPlace.value {
    const el = stripEl.value?.querySelector<HTMLElement>(at === "text" ? ".tkStrip" : ".nkStrip");
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const z = (el as HTMLElement & { currentCSSZoom?: number }).currentCSSZoom || 1;   // rects are zoomed, styles are not
    return { at, style: { width: `${r.width / z}px`, height: `${r.height / z}px` } };
  }
  const renderedHelper = computed(() => (heldHelper.value === shownHelper.value ? heldHelper.value : null));
  watch(renderedHelper, (now, before) => {
    if (before === null || now === before || !pressHolds.value) return;
    const place = measureHelperPlace(before);
    if (place) helperPlace.value = place;
  }, { flush: "sync" });
  watch(pressHolds, (p) => { if (!p) helperPlace.value = null; }, { flush: "sync" });
  // The keypad section sits LAST in the strip DOM: with every non-owner
  // section hidden, it lands directly right of the owner (or of SafetyStrip)
  // without any reordering logic.
  function stripVis(section: string): boolean {
    const k = stripLayout.value.kind;
    if (k === "code" || k === "text") return false;
    if (k === "number") return stripLayout.value.numOwner === section;
    return true;
  }

  // Portrait: the Safety section keeps its machine info while a helper is open
  // wherever the column holds the helper with it (safetyFold.ts). Measured in
  // the frame after the layout changed (before its paint: no frame shows the
  // helper cut off), on a strip or section resize too (a zoom, a page switch).
  // An unfold waits for a press like a close — it would move the owner section
  // down under the finger.
  const safetyFoldNow = ref(false);
  let safetyInfoAdds: number | null = null;
  let safetyFoldRaf = 0;
  const safetyFoldWatched = new WeakSet<Element>();
  let safetyFoldRo: ResizeObserver | null = null;
  function measureSafetyFold() {
    const strip = stripEl.value;
    if (!strip || !isPortrait.value || stripLayout.value.kind === null) { safetyFoldNow.value = false; return; }
    for (const child of strip.children) if (!safetyFoldWatched.has(child)) { safetyFoldWatched.add(child); safetyFoldRo?.observe(child); }
    const column = measureStripColumn(strip);
    if (column.infoAdds != null) safetyInfoAdds = column.infoAdds;
    safetyFoldNow.value = safetyFoldNeeded(column, safetyInfoAdds);
  }
  function scheduleSafetyFold() {
    cancelAnimationFrame(safetyFoldRaf);
    safetyFoldRaf = requestAnimationFrame(measureSafetyFold);
  }
  const safetyCompact = heldThroughPress(() => safetyFoldNow.value, (fold) => !fold);
  watch([stripLayout, isPortrait], scheduleSafetyFold);
  onMounted(() => {
    safetyFoldRo = new ResizeObserver(scheduleSafetyFold);
    if (stripEl.value) safetyFoldRo.observe(stripEl.value);
  });
  onUnmounted(() => {
    cancelAnimationFrame(safetyFoldRaf);
    safetyFoldRo?.disconnect();
    safetyFoldRo = null;
  });

  return { stripLayout, shownHelper, heldHelper, helperPlace, stripVis, safetyCompact };
}
