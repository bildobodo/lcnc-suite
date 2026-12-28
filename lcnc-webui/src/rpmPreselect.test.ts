// The strip's RPM field follows the commanded speed's MAGNITUDE (F4): LinuxCNC
// reports it negative in reverse (measured on the sim 2026-12-09: Rev 1000 →
// −1000, + → −1100). A held draft survives the status until the controller
// takes it (BG-27) — in both directions.
import "./testGlobals";
import { describe, it, expect } from "vitest";
import { effectScope, nextTick, ref } from "vue";
import { PRESELECT_KEY, usePreselections } from "./preselections";
import { useRpmPreselect } from "./rpmPreselect";

function setup(start = 1000) {
  const speed = ref<number | null>(0);
  const spinning = ref(false);
  const field = ref(start);
  const pending = ref(false);
  let mirrors = 0;
  const p = { ...useRpmPreselect({ speed, spinning, fresh: ref(true), field, pending, choose: v => { field.value = v; },
    mirror: v => { field.value = v; mirrors++; } }), pending };
  return { speed, spinning, field, p, writes: () => mirrors };
}

/** A status frame: the direction and the signed commanded speed. */
async function status(s: ReturnType<typeof setup>, dir: -1 | 0 | 1, speed: number | null) {
  s.spinning.value = dir !== 0;
  s.speed.value = speed;
  await nextTick();
}

describe("the commanded speed's magnitude", () => {
  it("is |speed|, unknown stays unknown (never 0)", async () => {
    const s = setup();
    await status(s, -1, -1100);
    expect(s.p.commandedRpm.value).toBe(1100);
    await status(s, 1, 900);
    expect(s.p.commandedRpm.value).toBe(900);
    await status(s, 0, null);
    expect(s.p.commandedRpm.value).toBeNull();
  });
});

describe("the mirror into the field", () => {
  for (const dir of [1, -1] as const) {
    it(`follows + / − while the spindle turns (${dir > 0 ? "forward" : "reverse"})`, async () => {
      const s = setup(1000);
      await status(s, dir, dir * 1000);
      await status(s, dir, dir * 1100);
      expect(s.field.value).toBe(1100);
      await status(s, dir, dir * 1600);
      expect(s.field.value).toBe(1600);
      expect(s.writes()).toBeGreaterThan(0);
    });
  }

  it("a stop leaves the last commanded value as the staging value", async () => {
    const s = setup(1000);
    await status(s, -1, -1500);
    await status(s, 0, 0);
    expect(s.field.value).toBe(1500);
  });

  it("an unread speed changes nothing", async () => {
    const s = setup(1000);
    await status(s, -1, null);
    expect(s.field.value).toBe(1000);
  });
});

describe("a draft against the running speed (BG-27)", () => {
  it("the running speed entered again in reverse is no draft", async () => {
    const s = setup(800);
    await status(s, -1, -1000);
    s.p.set(1000);
    expect(s.p.pending.value).toBe(false);
  });

  it("a draft survives the status in reverse until the controller takes it, then the field follows again", async () => {
    const s = setup(800);
    await status(s, -1, -1000);
    s.p.set(1500);
    expect(s.p.pending.value).toBe(true);
    await status(s, -1, -1100);              // + while the draft stands: the head shows 1100
    expect(s.p.commandedRpm.value).toBe(1100);
    expect(s.field.value).toBe(1500);        // the draft is kept
    expect(s.p.pending.value).toBe(true);
    await status(s, -1, -1500);              // the controller took it
    expect(s.p.pending.value).toBe(false);
    await status(s, -1, -1600);              // a further step mirrors again
    expect(s.field.value).toBe(1600);
  });

  it("a value set while standing is a draft", async () => {
    const s = setup(1000);
    await status(s, 0, 0);
    s.p.set(1200);
    expect(s.p.pending.value).toBe(true);
  });

  it("nothing pending and the spindle turning: the field shows its speed, whatever changed (Codex R878 MT-I396)", async () => {
    const s = setup(800);
    await status(s, 1, 1500);
    s.p.set(800);
    await status(s, 1, 1600);
    expect(s.field.value).toBe(800);
    // LinuxCNC restarted: the choice ends, the start value goes in — after the status had come
    s.p.pending.value = false;
    s.field.value = 2400;
    await nextTick();
    expect(s.field.value).toBe(1600);
    s.field.value = 2400;                    // the start value alone
    await nextTick();
    expect(s.field.value).toBe(1600);
    s.p.set(800);
    await nextTick();
    s.p.pending.value = false;               // the choice alone: the start value was the same
    await nextTick();
    expect(s.field.value).toBe(1600);
  });
});

describe("the preselections and the spindle field together (Codex R878 MT-I396)", () => {
  const STARTS = { rpm: 2400 };
  function page() {
    const run = ref<string | null>(null), starts = ref<typeof STARTS | null>(null);
    const speed = ref<number | null>(null), spinning = ref(false), fresh = ref(false);
    const scope = effectScope();
    const s = scope.run(() => {
      const kept = usePreselections({ before: { rpm: 1000 }, starts, run, fresh });
      return { kept, rpm: useRpmPreselect({ speed, spinning, fresh, field: kept.values.rpm, pending: kept.pending.rpm,
        choose: v => kept.choose("rpm", v), mirror: v => kept.mirror("rpm", v) }) };
    })!;
    const init = async (r: string) => { run.value = r; starts.value = { ...STARTS }; await nextTick(); };
    const turns = async (v: number) => { speed.value = v; spinning.value = v !== 0; fresh.value = true; await nextTick(); };
    /** The connection closes: the last status stays readable, it is no longer the machine's. */
    const lost = async () => { fresh.value = false; await nextTick(); };
    const now = () => [s.kept.values.rpm.value, s.kept.pending.rpm.value];
    return { init, turns, lost, now, set: s.rpm.set, close: () => scope.stop() };
  }
  for (const order of ["run first", "status first"]) {
    it(`a value prepared while the spindle turns survives the reload (${order})`, async () => {
      sessionStorage.clear();
      const a = page();
      await a.init("1:1"); await a.turns(1500);
      a.set(800);
      await nextTick();
      a.close();
      const b = page();
      if (order === "run first") { await b.init("1:1"); await b.turns(1500); } else { await b.turns(1500); await b.init("1:1"); }
      expect(b.now()).toEqual([800, true]);
      await b.turns(800);
      expect(b.now(), "taken").toEqual([800, false]);
      await b.turns(900);
      expect(b.now(), "and followed again").toEqual([900, false]);
    });
    it(`a restart of LinuxCNC ends it on the open page (${order})`, async () => {
      sessionStorage.clear();
      const a = page();
      await a.init("1:1"); await a.turns(1500);
      a.set(800);
      await nextTick();
      await a.lost();
      if (order === "run first") { await a.init("2:2"); expect(a.now()).toEqual([2400, false]); await a.turns(1600); }
      else { await a.turns(1600); await a.init("2:2"); }
      expect(a.now()).toEqual([1600, false]);
    });
    it(`the old run's speed never becomes the new run's preselection (${order}, Codex R879 MT-I403)`, async () => {
      for (const drafted of [false, true]) {
        sessionStorage.clear();
        const a = page();
        await a.init("1:1"); await a.turns(1500);
        if (drafted) a.set(800);
        await a.lost();
        if (order === "run first") { await a.init("2:2"); await a.turns(0); } else { await a.turns(0); await a.init("2:2"); }
        expect(a.now()).toEqual([2400, false]);
        expect(sessionStorage.getItem(PRESELECT_KEY)).not.toContain("1500");
      }
    });
    it(`a value entered while the connection is closed stays to be taken (${order})`, async () => {
      sessionStorage.clear();
      const a = page();
      await a.init("1:1"); await a.turns(1500); await a.lost();
      a.set(1500);
      expect(a.now()).toEqual([1500, true]);
      if (order === "run first") { await a.init("1:1"); await a.turns(1500); } else { await a.turns(1500); await a.init("1:1"); }
      expect(a.now()).toEqual([1500, false]);
    });
  }

  /** A page closed with 800 waiting in run 1:1, and the one loaded after it. */
  async function reloaded() {
    sessionStorage.clear();
    const a = page();
    await a.init("1:1"); await a.turns(1500);
    a.set(800);
    await nextTick();
    a.close();
    return page();
  }
  for (const [name, speeds, after] of [
    ["and went on", [800, 1300], [1300, false]],
    ["in reverse", [-800, -1300], [1300, false]],
    ["and stands since", [800, 1300, 0], [1300, false]],
    ["never", [810, 1300], [800, true]],
  ] as [string, number[], [number, boolean]][]) {
    it(`a kept value the machine reached before the run was named: ${name} (Codex R880 MT-I405)`, async () => {
      for (const at of [speeds.length, 1, 0]) {        // the run is named last, between, first
        const b = await reloaded();
        for (const [i, v] of speeds.entries()) { if (i === at) await b.init("1:1"); await b.turns(v); }
        if (at === speeds.length) await b.init("1:1");
        expect(b.now(), `named after ${at}`).toEqual(after);
        await b.turns(1400);
        expect(b.now(), `named after ${at}, on`).toEqual(after[1] ? after : [1400, false]);
        b.close();
      }
    });
  }
  it("what another connection reached before the run was named says nothing (Codex R880 MT-I405)", async () => {
    const b = await reloaded();
    await b.turns(800); await b.lost();
    await b.turns(1300); await b.init("1:1");
    expect(b.now()).toEqual([800, true]);
  });
  it("a speed of a connection closed before the run was named is no choice in a new run (Fable)", async () => {
    const lostUnnamed = async (b: ReturnType<typeof page>, run: string) => {
      await b.turns(1300); await b.lost();
      await b.init(run); await b.turns(0);
      return [b.now(), JSON.parse(sessionStorage.getItem(PRESELECT_KEY)!).values];
    };
    sessionStorage.clear();
    expect(await lostUnnamed(page(), "2:2"), "a new tab").toEqual([[2400, false], {}]);
    expect(await lostUnnamed(await reloaded(), "2:2"), "after a restart").toEqual([[2400, false], {}]);
    expect(await lostUnnamed(await reloaded(), "1:1"), "the same run: its waiting value").toEqual([[800, true], { rpm: 800 }]);
    // chosen here, taken, and gone on since
    const c = await reloaded();
    c.set(1200); await c.turns(1200);
    expect(await lostUnnamed(c, "2:2")).toEqual([[2400, false], {}]);
    const d = await reloaded();
    d.set(1200); await d.turns(1200);
    expect(await lostUnnamed(d, "1:1"), "the same run: newer than the kept one").toEqual([[1300, false], { rpm: 1300 }]);
    // chosen after the machine's: the operator's own
    const e = await reloaded();
    await e.turns(1300); e.set(1200); await e.lost();
    await e.init("2:2");
    expect(e.now()).toEqual([1200, true]);
    // the new connection's speed is the new run's
    const f = await reloaded();
    await f.turns(1300); await f.lost(); await f.turns(1600); await f.turns(0);
    await f.init("2:2");
    expect(f.now()).toEqual([1600, false]);
    // chosen while the connection is closed
    const g = await reloaded();
    await g.turns(1300); await g.lost(); g.set(1200);
    await g.init("2:2");
    expect(g.now()).toEqual([1200, true]);
  });
  it("a value chosen on the new page is no reached one, and wins (Codex R880 MT-I405)", async () => {
    const b = await reloaded();
    await b.turns(1300);
    b.set(800);
    await nextTick();
    await b.init("1:1");
    expect(b.now()).toEqual([800, true]);
    const c = await reloaded();
    await c.turns(800); await c.turns(1300);
    c.set(950);
    await c.init("1:1");
    expect(c.now()).toEqual([950, true]);
  });
});
