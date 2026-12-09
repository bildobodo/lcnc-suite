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
// While the spindle turns, the commanded speed is mirrored into the field —
// it follows + / − and leaves the last commanded value as the staging value
// after a Stop — UNLESS the operator holds a value there the controller has
// not taken (`pending`): no status overwrites it (Codex R213 BG-27); the
// strip's head shows the commanded speed meanwhile. ONE end: the commanded
// speed reaches the field's value — a SENT Fwd / Rev is not a taken one (the
// gateway may refuse it), so sending ends nothing. The speed the spindle
// already turns at, entered again, is no draft.
import { computed, ref, watch, type ComputedRef, type Ref } from "vue";

export interface RpmPreselect {
  /** |commanded speed|; null while unread. */
  commandedRpm: ComputedRef<number | null>;
  /** The field holds a value the controller has not taken. */
  pending: Ref<boolean>;
  /** The operator sets the field. */
  set: (v: number) => void;
}

export function useRpmPreselect(opts: {
  /** The commanded speed as the status reports it (signed), null while unread. */
  speed: Ref<number | null>;
  /** The spindle turns (from its direction, not its speed). */
  spinning: Ref<boolean>;
  /** The field's value. */
  field: Ref<number>;
  /** The field now holds the operator's or the machine's value (not the INI default). */
  written: () => void;
}): RpmPreselect {
  const { speed, spinning, field, written } = opts;
  const commandedRpm = computed(() => speed.value == null ? null : Math.abs(speed.value));
  const pending = ref(false);
  function set(v: number) {
    field.value = v;
    written();
    pending.value = !(spinning.value && v === commandedRpm.value);
  }
  watch([commandedRpm, spinning], ([v, on]) => {
    // standing (or a zero speed) leaves the last value as the staging value
    if (!on || v == null || v === 0) return;
    written();
    if (v === field.value) { pending.value = false; return; }
    if (!pending.value) field.value = v;
  });
  return { commandedRpm, pending, set };
}
