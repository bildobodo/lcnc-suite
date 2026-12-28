// The RPM field of the strip's Spindle section: the PRESELECTION for the next
// Fwd / Rev (button gates BG-05), free in every state, and the commanded speed
// it follows while the spindle turns.
//
// LinuxCNC reports the commanded speed SIGNED: negative in reverse (canon
// sends `dir * speed`, motion stores it, SPINDLE_INCREASE counts on into the
// negative — measured on the sim 2026-12-09, F4). The direction is its own
// field (`spindle_direction`). ONE place takes the magnitude — the field, the
// "already taken" check and the strip's head read it; the wire, the direction
// and the actual speed keep their sign. Unknown stays unknown (never 0).
//
// While the spindle turns, the field follows the commanded speed — it follows
// + / − and leaves the last commanded value as the staging value after a Stop —
// UNLESS the operator holds a value there the controller has not taken: no
// status overwrites it (Codex R213 BG-27); the strip's head shows the commanded
// speed meanwhile. ONE end: the commanded speed reaches the field's value — a
// SENT Fwd / Rev is not a taken one (the gateway may refuse it), so sending
// ends nothing. The speed the spindle already turns at, entered again, is no
// draft. The rule itself, over a reload and a restart of LinuxCNC too, is
// preselections.ts'; here is what counts as the machine's speed: only a status
// of THIS connection says it — the last one of a closed connection stays
// readable, and its speed is no longer the machine's (R879 MT-I403).
import { computed, watch, type ComputedRef, type Ref } from "vue";

export interface RpmPreselect {
  /** |commanded speed|; null while unread. */
  commandedRpm: ComputedRef<number | null>;
  /** The operator sets the field. */
  set: (v: number) => void;
}

export function useRpmPreselect(opts: {
  /** The commanded speed as the status reports it (signed), null while unread. */
  speed: Ref<number | null>;
  /** The spindle turns (from its direction, not its speed). */
  spinning: Ref<boolean>;
  /** The status is this connection's (`statusFresh`). */
  fresh: Readonly<Ref<boolean>>;
  /** The operator's value goes into the field; `pending`: the machine does not turn at it. */
  choose: (v: number, pending: boolean) => void;
  /** The machine turns at this commanded speed. */
  turnsAt: (v: number) => void;
}): RpmPreselect {
  const { speed, spinning, fresh, choose, turnsAt } = opts;
  const commandedRpm = computed(() => speed.value == null ? null : Math.abs(speed.value));
  function set(v: number) {
    choose(v, !(fresh.value && spinning.value && v === commandedRpm.value));
  }
  watch([commandedRpm, spinning, fresh], ([v, on, now]) => {
    // standing (or a zero speed) leaves the last value as the staging value
    if (now && on && v) turnsAt(v);
  });
  return { commandedRpm, set };
}
