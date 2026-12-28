// What the operator has preselected for the next jog or spindle start: the
// two jog speeds, the jog step and the spindle speed (operator 2026-12-28).
// They behave like the overrides, which LinuxCNC keeps itself: a reload of
// the page keeps them, a restart of LinuxCNC brings back the start values.
//
// A value is a CHOICE once the operator set it (the start value tapped is one
// too) or, for the spindle speed, once the machine turned at it. Until then it
// follows its start value from the INI, however late that comes (Codex R214,
// BG-27 rest). `pending`: the operator's value is one the controller has not
// taken; the machine's speeds go past it until one equals it.
//
// The choices belong to a LinuxCNC RUN (`viewer_init.lcnc_run`) and are kept
// with its name for this tab in sessionStorage. The status and the operator
// may come before a connection has named its run (Codex R879–R882): what
// happens until then is applied to the page as it stands AND written down.
// - The name is the page's own run: the page stands.
// - It is another one: a new LinuxCNC, maybe another configuration (units,
//   limits). Nothing chosen for the old one counts, whenever it was set; only
//   what the new machine turned at on this connection does.
// - A page just loaded had no run yet: what it was told is applied to what this
//   tab kept in that run. What an earlier, unnamed connection saw counts only
//   if the tab was in that run before — then it was all the while.
// A run nobody names keeps and restores nothing (R878 MT-I397). A length is a
// number in the unit shown when it was set: it ends where the unit turns out
// to be another (R882 MT-I407).
import { computed, shallowRef, watch, type ComputedRef, type Ref } from "vue";

export const PRESELECT_KEY = "lcnc-preselections";

interface Choice { value: number; pending: boolean }
/** What happened to a value before the run had a name: the operator's last
 *  choice, the machine's speeds since, in the order last seen, and its last
 *  speed of all. */
interface Told { chosen: Choice | null; speeds: Set<number>; last: Choice | null }
type Log<K> = Map<K, Told>;

export interface Preselections<K extends string> {
  values: Record<K, ComputedRef<number>>;
  /** The operator's value is one the controller has not taken. */
  pending: Record<K, ComputedRef<boolean>>;
  /** The operator sets it. */
  choose: (k: K, v: number, pending?: boolean) => void;
  /** The machine turns at it. */
  turnsAt: (k: K, v: number) => void;
}

/** The machine's speed against a choice: it goes past one it has not reached. */
function met(c: Choice | null, speed: number): Choice {
  return c?.pending && c.value !== speed ? c : { value: speed, pending: false };
}

/** What this tab kept in that run; null where it was never in it. */
function readKept(run: string): ((k: string) => Choice | null) | null {
  try {
    const d = JSON.parse(sessionStorage.getItem(PRESELECT_KEY) ?? "null");
    if (d && d.run === run && d.values && typeof d.values === "object") {
      const open: unknown[] = Array.isArray(d.pending) ? d.pending : [];
      return k => {
        const v: unknown = d.values[k];
        return typeof v === "number" && Number.isFinite(v) && v >= 0 ? { value: v, pending: open.includes(k) } : null;
      };
    }
  } catch { /* no value */ }
  return null;
}

export function usePreselections<K extends string>(opts: {
  /** Shown until the first viewer_init. */
  before: Record<K, number>;
  /** The start values; null while no viewer_init has come. */
  starts: Readonly<Ref<Record<K, number> | null>>;
  /** The LinuxCNC run the page talks to; null while unknown. */
  run: Readonly<Ref<string | null>>;
  /** The page has a connection (`connected`). Not the status' age: a
   *  connection may name its run and close before its first status. */
  connected: Readonly<Ref<boolean>>;
  /** The unit the page shows lengths in, and the values that are lengths. */
  unit: Readonly<Ref<string>>;
  lengths: readonly NoInfer<K>[];
}): Preselections<K> {
  const keys = Object.keys(opts.before) as K[];
  const choices = {} as Record<K, Ref<Choice | null>>;
  const values = {} as Record<K, ComputedRef<number>>;
  const pending = {} as Record<K, ComputedRef<boolean>>;
  for (const k of keys) {
    choices[k] = shallowRef<Choice | null>(null);
    values[k] = computed(() => choices[k].value?.value ?? opts.starts.value?.[k] ?? opts.before[k]);
    pending[k] = computed(() => choices[k].value?.pending ?? false);
  }
  let of: string | null = null;      // the run the choices belong to
  let unit = opts.unit.value;        // the choices' lengths are in it
  let named = false;                 // this connection has named its run
  const here: Log<K> = new Map();    // told on this connection before the name
  const since: Log<K> = new Map();   // … and on those closed without one before it

  function tell(k: K, what: (t: Told) => void) {
    if (named) return;
    for (const log of [here, since]) {
      if (!log.has(k)) log.set(k, { chosen: null, speeds: new Set(), last: null });
      what(log.get(k)!);
    }
  }
  function keep() {
    if (of === null || opts.run.value !== of) return;
    const chosen = keys.filter(k => choices[k].value);
    try {
      sessionStorage.setItem(PRESELECT_KEY, JSON.stringify({
        run: of, values: Object.fromEntries(chosen.map(k => [k, values[k].value])), pending: chosen.filter(k => pending[k].value) }));
    } catch { /* no storage: this page only */ }
  }
  function choose(k: K, v: number, open = false) {
    const c = { value: v, pending: open };
    tell(k, t => { t.chosen = c; t.speeds.clear(); });
    choices[k].value = c;
    keep();
  }
  function turnsAt(k: K, v: number) {
    tell(k, t => { t.speeds.delete(v); t.speeds.add(v); t.last = met(null, v); });
    choices[k].value = met(choices[k].value, v);
    keep();
  }

  // the connection closed: what comes now is the next one's
  watch(opts.connected, now => { if (!now) { named = false; here.clear(); } }, { flush: "sync" });
  // every viewer_init: a new `starts`
  watch([opts.run, opts.starts], ([run]) => {
    if (opts.unit.value !== unit) {
      unit = opts.unit.value;
      for (const k of opts.lengths) { choices[k].value = null; here.delete(k); since.delete(k); }
    }
    named = run !== null;
    if (run === null) return;
    if (run !== of) {
      const kept = readKept(run);
      const log = kept ? since : here;
      for (const k of keys) {
        const t = log.get(k);
        choices[k].value = of !== null ? t?.last ?? null
          : [...t?.speeds ?? []].reduce<Choice | null>(met, t?.chosen ?? kept?.(k) ?? null);
      }
      of = run;
    }
    here.clear();
    since.clear();
    keep();
  }, { immediate: true });

  return { values, pending, choose, turnsAt };
}
