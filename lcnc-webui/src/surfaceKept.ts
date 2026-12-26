// "Keep Zero" is the operator's word for the zero in effect at that press. It
// holds for this page and for exactly that zero (surfaceGuide.ts zeroKey); the
// guide's view comes and goes with its tab, the word does not.
import { computed, ref, watch } from "vue";
import { status } from "./lcncWs";
import { zeroKey } from "./surfaceGuide";
/** The zero in effect now (zeroKey); null = not read. */
export const zeroNow = computed(() => {
  const d = status.value?.data;
  return zeroKey({ fixture: d?.g5x_index ?? null, g5x: d?.g5x_offset, g92: d?.g92_offset, rotation: d?.rotation_xy ?? null });
});
export const keptZero = ref<string | null>(null);
// Another zero ends it for good, whoever looks: one that came back unseen was
// not kept (Codex R829 MT-I328).
watch(() => keptZero.value !== null && zeroNow.value !== null && zeroNow.value !== keptZero.value,
      moved => { if (moved) keptZero.value = null; }, { flush: "sync" });
/** The zero in effect while this page saw a scan run: the run names none, so
 *  its points have a place in the part only as long as that is known. */
export const scanZero = ref<{ n: string; key: string | null } | null>(null);
