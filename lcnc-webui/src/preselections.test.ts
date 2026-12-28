import "./testGlobals";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, nextTick, ref } from "vue";
import { PRESELECT_KEY, usePreselections } from "./preselections";

const BEFORE = { jogVel: 10, jogIncrement: 0, rpm: 1000 };
const STARTS = { jogVel: 50, jogIncrement: 0, rpm: 2400 };
type Starts = typeof BEFORE;

/** One page: its own refs, as a load makes them. */
function page() {
  const run = ref<string | null>(null), starts = ref<Starts | null>(null);
  const p = effectScope().run(() => usePreselections({ before: BEFORE, starts, run }))!;
  const now = () => ({ jogVel: p.values.jogVel.value, jogIncrement: p.values.jogIncrement.value, rpm: p.values.rpm.value });
  const init = async (r: string | null, s: Starts = STARTS) => { run.value = r; starts.value = { ...s }; await nextTick(); };
  return { ...p, now, init };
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
    p.chosen("rpm");
    p.values.rpm.value = 1500;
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
  });

  it("damaged or missing storage is no value", async () => {
    for (const text of ["{", "null", "[]", '{"run":"7:100"}', '{"run":"7:100","values":{"jogVel":"fast","jogIncrement":-1,"rpm":null}}']) {
      sessionStorage.setItem(PRESELECT_KEY, text);
      const p = page();
      await p.init("7:100");
      expect(p.now(), text).toEqual(STARTS);
    }
    const get = vi.spyOn(sessionStorage, "getItem").mockImplementation(() => { throw new Error("denied"); });
    const set = vi.spyOn(sessionStorage, "setItem").mockImplementation(() => { throw new Error("denied"); });
    const p = page();
    await p.init("7:100");
    p.choose("jogVel", 5);
    await nextTick();
    expect(p.now()).toEqual({ ...STARTS, jogVel: 5 });
    get.mockRestore(); set.mockRestore();
  });
});
