import "./testGlobals";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref } from "vue";
import { PRESELECT_KEY, usePreselections } from "./preselections";

const BEFORE = { jogVel: 10, jogIncrement: 0, rpm: 1000 };
const STARTS = { jogVel: 50, jogIncrement: 0, rpm: 2400 };
type Starts = typeof BEFORE;

/** One page: its own refs, as a load makes them. */
function page() {
  const run = ref<string | null>(null), starts = ref<Starts | null>(null), connected = ref(true), unit = ref("mm");
  const p = effectScope().run(() => usePreselections({ before: BEFORE, starts, run, connected, unit, lengths: ["jogVel", "jogIncrement"] }))!;
  const now = () => ({ jogVel: p.values.jogVel.value, jogIncrement: p.values.jogIncrement.value, rpm: p.values.rpm.value });
  const init = async (r: string | null, s: Starts = STARTS) => { run.value = r; starts.value = { ...s }; await nextTick(); };
  return { ...p, now, init, connected, unit };
}

beforeEach(() => sessionStorage.clear());

describe("the preselections behave like the overrides (operator 2026-12-28)", () => {
  it("start with the machine's start values", async () => {
    const p = page();
    expect(p.now()).toEqual(BEFORE);
    await p.init("7:100");
    expect(p.now()).toEqual(STARTS);
  });

  it("a reload keeps what was chosen, and only that", async () => {
    const a = page();
    await a.init("7:100");
    a.choose("jogVel", 5);
    a.choose("jogIncrement", 0.1);
    await nextTick();
    const b = page();
    await b.init("7:100", { ...STARTS, rpm: 3000 });
    expect(b.now(), "the RPM nobody chose follows its start value").toEqual({ jogVel: 5, jogIncrement: 0.1, rpm: 3000 });
    // … and a value changed again after the reload is the one kept
    b.choose("jogVel", 8);
    await nextTick();
    const c = page();
    await c.init("7:100");
    expect(c.now().jogVel).toBe(8);
  });

  it("a restarted LinuxCNC brings back the start values, on a new page and on an open one", async () => {
    const a = page();
    await a.init("7:100");
    a.choose("jogVel", 5);
    a.choose("rpm", 800);
    await nextTick();
    const b = page();
    await b.init("9:555");
    expect(b.now()).toEqual(STARTS);
    await a.init("9:555", { ...STARTS, jogVel: 40 });
    expect(a.now()).toEqual({ ...STARTS, jogVel: 40 });
    // the old run's values are gone for good
    const c = page();
    await c.init("7:100");
    expect(c.now()).toEqual(STARTS);
  });

  it("a start value that comes late never replaces a chosen one (R214)", async () => {
    const p = page();
    p.choose("rpm", 800);
    p.choose("jogVel", 10);   // the shown value tapped is a choice too
    await p.init("7:100");
    expect(p.now()).toEqual({ jogVel: 10, jogIncrement: 0, rpm: 800 });
    const b = page();
    await b.init("7:100");
    expect(b.now(), "chosen before the run was known, kept with it").toEqual({ jogVel: 10, jogIncrement: 0, rpm: 800 });
  });

  it("a choice made on this page before the run is known wins over the kept one", async () => {
    const a = page();
    await a.init("7:100");
    a.choose("rpm", 800);
    await nextTick();
    const b = page();
    b.choose("rpm", 1200);
    await b.init("7:100");
    expect(b.now().rpm).toBe(1200);
  });

  it("the machine's commanded speed counts as chosen", async () => {
    const p = page();
    p.turnsAt("rpm", 1500);
    await p.init("7:100");
    expect(p.now().rpm).toBe(1500);
  });

  it("an unnamed run keeps nothing and drops nothing", async () => {
    const a = page();
    await a.init(null);
    a.choose("jogVel", 5);
    await nextTick();
    expect(sessionStorage.getItem(PRESELECT_KEY)).toBeNull();
    const b = page();
    await b.init("7:100");
    b.choose("jogVel", 6);
    await b.init(null, { ...STARTS, rpm: 3000 });
    expect(b.now(), "the choice stands").toEqual({ ...STARTS, jogVel: 6, rpm: 3000 });
    // … and what is chosen now belongs to no run (Codex R878 MT-I397)
    const before = sessionStorage.getItem(PRESELECT_KEY);
    b.choose("jogVel", 20);
    b.choose("jogIncrement", 1);
    await nextTick();
    expect(sessionStorage.getItem(PRESELECT_KEY)).toBe(before);
    const c = page();
    await c.init("7:100");
    expect(c.now()).toEqual({ ...STARTS, jogVel: 6 });
    // the same run named again: the page's choices are its choices
    await b.init("7:100", { ...STARTS, rpm: 3000 });
    const d = page();
    await d.init("7:100");
    expect(d.now()).toEqual({ ...STARTS, jogVel: 20, jogIncrement: 1 });
  });

  it("a choice the controller has not taken is kept as one, and ends with the run (Codex R878 MT-I396)", async () => {
    const a = page();
    await a.init("7:100");
    a.choose("rpm", 800, true);
    await nextTick();
    for (const first of ["the run", "the machine's speed"]) {
      const b = page();
      if (first === "the machine's speed") b.turnsAt("rpm", 1500);
      await b.init("7:100");
      expect([b.now().rpm, b.pending.rpm.value], first).toEqual([800, true]);
    }
    // set on this page: newer than what was kept
    const c = page();
    c.choose("rpm", 1500);
    await c.init("7:100");
    expect([c.now().rpm, c.pending.rpm.value]).toEqual([1500, false]);
    // … also over the machine's speed that was there first
    a.choose("rpm", 810, true);   // kept again as not taken
    await nextTick();
    const d = page();
    d.turnsAt("rpm", 1500);
    d.choose("rpm", 1200);
    await d.init("7:100");
    expect(d.now().rpm).toBe(1200);
    // … and once the machine took it, and went on (Codex R879 MT-I402)
    for (const then of [[1200], [1200, 1300]]) {
      a.choose("rpm", a.now().rpm === 811 ? 810 : 811, true);
      await nextTick();
      const f = page();
      f.turnsAt("rpm", 1500);
      f.choose("rpm", 1200);
      for (const v of then) f.turnsAt("rpm", v);
      await f.init("7:100");
      expect([f.now().rpm, f.pending.rpm.value]).toEqual([then[then.length - 1], false]);
    }
    // taken by the controller: kept as taken
    a.choose("rpm", 900, true);
    await nextTick();
    a.turnsAt("rpm", 900);
    await nextTick();
    const e = page();
    await e.init("7:100");
    expect([e.now().rpm, e.pending.rpm.value]).toEqual([900, false]);
    a.choose("rpm", 900, true);
    await a.init("9:555");
    expect([a.now().rpm, a.pending.rpm.value]).toEqual([2400, false]);
  });

  it("the machine's own speed, come before the run was known, is newer than a kept one that was taken", async () => {
    const a = page();
    await a.init("7:100");
    a.choose("rpm", 800);
    await nextTick();
    const b = page();
    b.turnsAt("rpm", 1500);
    await b.init("7:100");
    expect(b.now().rpm).toBe(1500);
  });

  it("a new LinuxCNC may have other units and limits: nothing chosen for the old one counts, whenever it was set (Codex R882 MT-I407)", async () => {
    for (const unit of ["mm", "in"]) for (const when of ["before", "closed", "reconnected"]) {
      sessionStorage.clear();
      const a = page();
      await a.init("7:100");
      const set = () => { a.choose("jogVel", 0.5); a.choose("jogIncrement", 0.1); a.choose("rpm", 800, true); };
      if (when === "before") set();
      a.connected.value = false;
      if (when === "closed") set();
      a.connected.value = true;
      if (when === "reconnected") set();
      expect(a.now().jogIncrement, "shown until then").toBe(0.1);
      a.unit.value = unit;
      await a.init("9:555", { jogVel: 0.2, jogIncrement: 0, rpm: 2400 });
      expect(a.now(), `${unit}, ${when}`).toEqual({ jogVel: 0.2, jogIncrement: 0, rpm: 2400 });
      a.choose("jogVel", 0.3);
      expect(a.now().jogVel, "set in the new one").toBe(0.3);
    }
    // the same run back: they stay
    const b = page();
    await b.init("7:100");
    b.connected.value = false;
    b.choose("jogVel", 0.5);
    b.connected.value = true;
    await b.init("7:100");
    expect(b.now().jogVel).toBe(0.5);
  });

  it("a length set on a new page before its machine's unit was known ends if that is another; the rest stays (R882 MT-I407)", async () => {
    for (const run of ["7:100", null]) for (const unit of ["mm", "in"]) {
      sessionStorage.clear();
      const p = page();
      p.choose("jogVel", 5); p.choose("jogIncrement", 0.1); p.choose("rpm", 800);
      p.unit.value = unit;
      await p.init(run);
      expect(p.now()).toEqual(unit === "mm" ? { jogVel: 5, jogIncrement: 0.1, rpm: 800 } : { ...STARTS, rpm: 800 });
    }
    // what this tab kept in that run is in its unit
    const a = page();
    a.unit.value = "in";
    await a.init("7:100");
    a.choose("jogVel", 0.5);
    const b = page();
    b.unit.value = "in";
    await b.init("7:100");
    expect(b.now().jogVel).toBe(0.5);
    // a later viewer_init in the same unit takes nothing away
    b.choose("jogIncrement", 0.01);
    await b.init("7:100");
    expect(b.now()).toMatchObject({ jogVel: 0.5, jogIncrement: 0.01 });
    // set in mm on a connection that closed before its name: the kept inches stay
    const c = page();
    c.choose("jogVel", 30);
    c.connected.value = false;
    c.connected.value = true;
    c.unit.value = "in";
    await c.init("7:100");
    expect(c.now()).toMatchObject({ jogVel: 0.5, jogIncrement: 0.01 });
  });

  it("damaged or missing storage is no value", async () => {
    for (const text of ["{", "null", "[]", '{"run":"7:100"}', '{"run":"7:100","values":{"jogVel":"fast","jogIncrement":-1,"rpm":null},"pending":"rpm"}']) {
      sessionStorage.setItem(PRESELECT_KEY, text);
      const p = page();
      await p.init("7:100");
      expect(p.now(), text).toEqual(STARTS);
    }
    sessionStorage.setItem(PRESELECT_KEY, '{"run":"7:100","values":{"jogVel":5},"pending":null}');
    const q = page();
    await q.init("7:100");
    expect(q.now()).toEqual({ ...STARTS, jogVel: 5 });
    const get = vi.spyOn(sessionStorage, "getItem").mockImplementation(() => { throw new Error("denied"); });
    const set = vi.spyOn(sessionStorage, "setItem").mockImplementation(() => { throw new Error("denied"); });
    const p = page();
    await p.init("7:100");
    p.choose("jogVel", 5);
    await nextTick();
    expect(p.now()).toEqual({ ...STARTS, jogVel: 5 });
    await p.init("7:100", { ...STARTS });
    expect(p.now(), "the same run again, nothing stored").toEqual({ ...STARTS, jogVel: 5 });
    get.mockRestore(); set.mockRestore();
  });
});
