// "Keep Zero" is the operator's word for the zero in effect at that press. It
// holds for this page and for exactly that zero (surfaceGuide.ts zeroKey); the
// guide's view comes and goes with its tab, the word does not.
import { ref } from "vue";
export const keptZero = ref<string | null>(null);
/** The zero in effect while this page saw a scan run: the run names none, so
 *  its points have a place in the part only as long as that is known. */
export const scanZero = ref<{ n: string; key: string | null } | null>(null);
