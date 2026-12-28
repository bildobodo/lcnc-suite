// The preselected spindle speed in every order of what can happen to it: the
// machine turns, the operator sets it, the connection closes, LinuxCNC is
// restarted, the page is reloaded, the run is named (Codex R878–R881 found five
// orders one by one). Compared with a model that knows the run at any moment;
// the page learns it only from the name. Compared wherever the page was told its
// run; not played: a reload before the name (what was told goes with the page), a
// stale status (rpmPreselect.test.ts), the lengths
// (preselections.test.ts). VITE_ORDERS=6 plays all 531,441 of six steps.
import "./testGlobals";
import { expect, it } from "vitest";
import { effectScope, nextTick, ref } from "vue";
import { PRESELECT_KEY, usePreselections } from "./preselections";
import { useRpmPreselect } from "./rpmPreselect";

const STEPS = ["turns 800", "turns 1300", "turns 0", "set 800", "set 900", "close", "restart", "name", "reload"];
const LENGTH = Number(import.meta.env.VITE_ORDERS ?? 4);

function page() {
  const run = ref<string | null>(null), starts = ref<{ rpm: number } | null>(null), connected = ref(false);
  const speed = ref<number | null>(null), spinning = ref(false), fresh = ref(false);
  const scope = effectScope();
  const made = scope.run(() => {
    const kept = usePreselections({ before: { rpm: 1000 }, starts, run, connected, unit: ref("mm"), lengths: [] });
    const { set } = useRpmPreselect({ speed, spinning, fresh, choose: (v, open) => kept.choose("rpm", v, open), turnsAt: v => kept.turnsAt("rpm", v) });
    return { kept, set };
  })!;
  return {
    set: made.set, close: () => scope.stop(),
    now: () => [made.kept.values.rpm.value, made.kept.pending.rpm.value],
    name: (r: string) => { connected.value = true; run.value = r; starts.value = { rpm: 2400 }; },
    turns: (v: number) => { connected.value = true; speed.value = v; spinning.value = v > 0; fresh.value = true; },
    lost: () => { connected.value = fresh.value = false; },
  };
}

/** Plays the steps; the first difference between the page and the model, or null. */
async function play(steps: string[]): Promise<string | null> {
  sessionStorage.removeItem(PRESELECT_KEY);
  let p = page();
  type Choice = { value: number; pending: boolean } | null;
  let run = 1, choice: Choice = null, turning = 0, open = false, named = false;
  let next: Choice = null;       // chosen while closed: of the next connection
  let knows = 0;                 // the run this tab was last named
  let pageKnows = 0;             // … and this page
  let last: Choice = null;       // the machine's last speed on this connection
  const opens = () => { open = true; if (next) { choice = next; next = null; } };
  try {
    for (const [i, step] of steps.entries()) {
      const [what, n] = step.split(" "), v = Number(n);
      if (what === "turns") {
        opens(); turning = v;
        if (v) last = { value: v, pending: false };
        if (v && !(choice?.pending && choice.value !== v)) choice = { value: v, pending: false };
        p.turns(v);
      } else if (what === "set") {
        const c = { value: v, pending: !open || turning !== v };
        if (open) choice = c; else next = c;
        p.set(v);
      } else if (what === "name") {
        opens(); named = true;
        if (pageKnows && run !== pageKnows) choice = last;     // a new LinuxCNC: only what it turned at
        knows = pageKnows = run;
        p.name(`${run}:1`);
      } else {
        if (open && !named && run !== knows) choice = null;     // nobody can say whose it was
        if (what === "reload") {
          if (!named || next) return null;       // what no run's name was put to goes with the page
          p.close(); p = page(); pageKnows = 0;
        } else p.lost();
        if (what === "restart") { run++; choice = null; }
        open = named = false; turning = 0; last = null;
      }
      await nextTick();
      if (!named) continue;
      const want = choice ? [choice.value, choice.pending] : [2400, false];
      if (String(p.now()) !== String(want)) return `${steps.slice(0, i + 1).join(", ")}: ${p.now()}, not ${want}`;
    }
    return null;
  } finally {
    p.close();
  }
}

it(`every order of ${LENGTH} steps after a run that turned`, async () => {
  const wrong: string[] = [];
  for (let code = 0; code < STEPS.length ** LENGTH; code++) {
    const steps = ["name", "turns 1500"];
    for (let i = 0, c = code; i < LENGTH; i++, c = Math.floor(c / STEPS.length)) steps.push(STEPS[c % STEPS.length]!);
    const w = await play(steps);
    if (w && wrong.push(w) > 9) break;
  }
  expect(wrong).toEqual([]);
}, 120_000);

it(`every order of ${LENGTH} steps on a new page`, async () => {
  const wrong: string[] = [];
  for (let code = 0; code < STEPS.length ** LENGTH; code++) {
    const steps: string[] = [];
    for (let i = 0, c = code; i < LENGTH; i++, c = Math.floor(c / STEPS.length)) steps.push(STEPS[c % STEPS.length]!);
    const w = await play(steps);
    if (w && wrong.push(w) > 9) break;
  }
  expect(wrong).toEqual([]);
}, 120_000);
