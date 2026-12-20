/** One override row's value against the machine's echo (speeds plan v5 S2,
 *  Q-S-2, Codex R719 MT719-04): the row shows `pending ?? status` — the
 *  rules are `pendingRate.ts`; this owns the hand-over, the 1 s hold's timer
 *  and the two edges that end a pending value (its echo, a connection
 *  change). The ONE writer of its override: `commit` sends and nothing else
 *  does (App.vue mounts one per override). */
import { computed, onScopeDispose, ref, watch, type ComputedRef, type Ref } from "vue";
import {
  NO_PENDING, PENDING_HOLD_MS, pendingDropped, pendingExpired, pendingSent, pendingStatus, shownRate,
  type PendingRate,
} from "./pendingRate";

export interface OverrideRate {
  /** Whole percent the row shows: the value handed over, else the status; null: unknown. */
  shown: ComputedRef<number | null>;
  /** A value handed over and not yet echoed. */
  pending: ComputedRef<boolean>;
  /** Send `percent`; it is the row's value until its echo or the hold. */
  commit(percent: number): void;
}

/** `scale`: the status' override (1.0 = 100 %; null: not reported).
 *  `link`: the connection — any change drops a pending value.
 *  `sendScale`: hands the value over; its req_id, or null when nothing went out. */
export function useOverrideRate(
  scale: Ref<number | null>,
  link: Ref<unknown>,
  sendScale: (scale: number) => string | null,
): OverrideRate {
  const p = ref<PendingRate>(NO_PENDING);
  const statusPct = computed(() => (scale.value == null ? null : Math.round(scale.value * 100)));
  let timer: ReturnType<typeof setTimeout> | null = null;
  const clearTimer = () => { if (timer != null) { clearTimeout(timer); timer = null; } };

  watch(statusPct, s => {
    p.value = pendingStatus(p.value, s);
    if (p.value.value == null) clearTimer();
  });
  watch(link, () => { p.value = pendingDropped(p.value); clearTimer(); });
  onScopeDispose(clearTimer);

  function commit(percent: number) {
    // Nothing handed over (no socket): the status stays what the row shows.
    if (sendScale(percent / 100) == null) return;
    // The status already shows it and nothing else is on the way: no echo
    // will change the status — a hold would only mute the value for 1 s.
    if (p.value.value == null && statusPct.value === percent) return;
    p.value = pendingSent(p.value, percent);
    const gen = p.value.gen;
    clearTimer();
    timer = setTimeout(() => { timer = null; p.value = pendingExpired(p.value, gen); }, PENDING_HOLD_MS);
  }

  return {
    shown: computed(() => shownRate(p.value, statusPct.value)),
    pending: computed(() => p.value.value != null),
    commit,
  };
}
