// "Keep Zero" is the operator's word for the zero in effect at that press. It
// holds for this page and for exactly that zero (surfaceGuide.ts zeroKey); the
// guide's view comes and goes with its tab, the word does not.
import { ref } from "vue";
export const keptZero = ref<string | null>(null);
