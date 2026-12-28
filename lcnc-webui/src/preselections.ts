// What the operator has preselected for the next jog or spindle start: the
// two jog speeds, the jog step and the spindle speed (operator 2026-12-28).
// They behave like the overrides, which LinuxCNC keeps itself: a reload of
// the page keeps them, a restart of LinuxCNC brings back the start values.
//
// A value is CHOSEN once the operator set it (the start value tapped is a
// choice too) or, for the spindle speed, once the field took the machine's
// commanded one. Until then it follows its start value from the INI — a
// viewer_init that comes later never replaces a chosen one (Codex R214,
// BG-27 rest). `pending` says that the operator's value is one the controller
// has not taken: it is part of the choice — kept with it, gone with it (Codex
// R878 MT-I396). The chosen ones are kept for this tab in sessionStorage
// together with the LinuxCNC run they belong to (`viewer_init.lcnc_run`), and
// only while the page is told that run: one nobody can name keeps nothing and
// restores nothing (MT-I397).
import { ref, watch, type Ref } from "vue";

export const PRESELECT_KEY = "lcnc-preselections";

export interface Preselections<K extends string> {
  values: Record<K, Ref<number>>;
  /** The operator's value is one the controller has not taken (rpmPreselect.ts). */
  pending: Record<K, Ref<boolean>>;
  /** The operator sets it. */
  choose: (k: K, v: number) => void;
  /** The machine's own value goes there: no start value any more. */
  mirror: (k: K, v: number) => void;
}

/** What this tab kept in that run; null where it kept nothing in it. */
function readKept(run: string): { values: Record<string, unknown>; pending: unknown[] } | null {
  try {
    const d = JSON.parse(sessionStorage.getItem(PRESELECT_KEY) ?? "null");
    if (d && d.run === run && d.values && typeof d.values === "object")
      return { values: d.values, pending: Array.isArray(d.pending) ? d.pending : [] };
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
  /** The status is this connection's (`statusFresh`). */
  fresh: Readonly<Ref<boolean>>;
}): Preselections<K> {
  const keys = Object.keys(opts.before) as K[];
  const values = {} as Record<K, Ref<number>>;
  const pending = {} as Record<K, Ref<boolean>>;
  for (const k of keys) { values[k] = ref<number>(opts.before[k]); pending[k] = ref(false); }
  const picked = new Set<K>();
  const own = new Set<K>();   // chosen by the operator on THIS page, whatever the machine wrote there since
  let of: string | null = null;   // the run the chosen values belong to
  // What the machine wrote on this connection while its run had no name yet: a
  // kept choice found among it was taken meanwhile, also when the machine has
  // gone on since (Codex R880 MT-I405).
  const reached = new Map<K, Set<number>>();
  // … and what a connection closed before the name had written: whose it was,
  // only a run this tab knew before tells (Fable, the order beside MT-I403).
  const nobodys = new Set<K>();
  watch(opts.fresh, now => {
    if (now) return;
    for (const k of reached.keys()) nobodys.add(k);
    reached.clear();
  });

  function keep() {
    if (of === null || opts.run.value !== of) return;
    const kept = Object.fromEntries([...picked].map(k => [k, values[k].value]));
    const open = [...picked].filter(k => pending[k].value);
    try { sessionStorage.setItem(PRESELECT_KEY, JSON.stringify({ run: of, values: kept, pending: open })); } catch { /* no storage: this page only */ }
  }
  function put(k: K, v: number) {
    values[k].value = v;
    if (picked.has(k)) return;
    picked.add(k);
    keep();
  }
  function mirror(k: K, v: number) {
    if (of === null) {
      if (!reached.has(k)) reached.set(k, new Set());
      reached.get(k)!.add(v);
      nobodys.delete(k);
    }
    put(k, v);
  }
  function choose(k: K, v: number) {
    own.add(k);
    reached.delete(k);
    nobodys.delete(k);
    put(k, v);
  }

  watch([opts.run, opts.starts], ([run, starts]) => {
    if (run !== null && run !== of) {
      if (of !== null) {   // LinuxCNC was restarted under the open page
        picked.clear();
        for (const k of keys) pending[k].value = false;
      } else {
        const kept = readKept(run);
        // a run this tab was in before is the one it was in all the while; any
        // other may be a new one, and the old machine's speed is no choice in it
        if (!kept) for (const k of nobodys) picked.delete(k);
        else for (const k of keys) {
          const v = kept.values[k];
          if (typeof v !== "number" || !Number.isFinite(v) || v < 0) continue;
          const open = kept.pending.includes(k) && !reached.get(k)?.has(v);
          // what the operator set on this page is newer, also once the machine
          // took it (Codex R879 MT-I402); the machine's own value, come before
          // the run was known, gives way to a choice it has not taken
          if (own.has(k) || (picked.has(k) && !open)) continue;
          values[k].value = v;
          pending[k].value = open;
          picked.add(k);
        }
      }
      of = run;
    }
    keep();
    if (starts) for (const k of keys) if (!picked.has(k)) values[k].value = starts[k];
  }, { immediate: true });
  watch([...keys.map(k => values[k]), ...keys.map(k => pending[k])], keep);

  return { values, pending, choose, mirror };
}
