// What the operator has preselected for the next jog or spindle start: the
// two jog speeds, the jog step and the spindle speed (operator 2026-12-28).
// They behave like the overrides, which LinuxCNC keeps itself: a reload of
// the page keeps them, a restart of LinuxCNC brings back the start values.
//
// A value is CHOSEN once the operator set it (the start value tapped is a
// choice too) or, for the spindle speed, once the field took the machine's
// commanded one. Until then it follows its start value from the INI — a
// viewer_init that comes later never replaces a chosen one (Codex R214,
// BG-27 rest). The chosen ones are kept for this tab in sessionStorage
// together with the LinuxCNC run they belong to (`viewer_init.lcnc_run`).
// A run nobody can name keeps nothing and restores nothing.
import { ref, watch, type Ref } from "vue";

export const PRESELECT_KEY = "lcnc-preselections";

export interface Preselections<K extends string> {
  values: Record<K, Ref<number>>;
  /** The operator sets it. */
  choose: (k: K, v: number) => void;
  /** The value about to be written there is the machine's or the operator's, no start value. */
  chosen: (k: K) => void;
}

function readKept(run: string): Record<string, unknown> {
  try {
    const d = JSON.parse(sessionStorage.getItem(PRESELECT_KEY) ?? "null");
    return d && d.run === run && d.values && typeof d.values === "object" ? d.values : {};
  } catch { return {}; }
}

export function usePreselections<K extends string>(opts: {
  /** Shown until the first viewer_init. */
  before: Record<K, number>;
  /** The start values; null while no viewer_init has come. */
  starts: Readonly<Ref<Record<K, number> | null>>;
  /** The LinuxCNC run the page talks to; null while unknown. */
  run: Readonly<Ref<string | null>>;
}): Preselections<K> {
  const keys = Object.keys(opts.before) as K[];
  const values = {} as Record<K, Ref<number>>;
  for (const k of keys) values[k] = ref<number>(opts.before[k]);
  const picked = new Set<K>();
  let of: string | null = null;   // the run the chosen values belong to

  function keep() {
    if (of === null) return;
    const kept = Object.fromEntries([...picked].map(k => [k, values[k].value]));
    try { sessionStorage.setItem(PRESELECT_KEY, JSON.stringify({ run: of, values: kept })); } catch { /* no storage: this page only */ }
  }
  function chosen(k: K) {
    if (picked.has(k)) return;
    picked.add(k);
    keep();
  }
  function choose(k: K, v: number) {
    values[k].value = v;
    chosen(k);
  }

  watch([opts.run, opts.starts], ([run, starts]) => {
    if (run !== null && run !== of) {
      if (of !== null) picked.clear();   // LinuxCNC was restarted under the open page
      else {
        const kept = readKept(run);
        for (const k of keys) {
          const v = kept[k];
          if (picked.has(k) || typeof v !== "number" || !Number.isFinite(v) || v < 0) continue;
          values[k].value = v;
          picked.add(k);
        }
      }
      of = run;
      keep();
    }
    if (starts) for (const k of keys) if (!picked.has(k)) values[k].value = starts[k];
  }, { immediate: true });
  watch(keys.map(k => values[k]), keep);

  return { values, choose, chosen };
}
