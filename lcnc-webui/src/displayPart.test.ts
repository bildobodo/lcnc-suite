// DisplayPart.vue / displayGuard.ts: the page's templates keep every part to
// itself, and a part that stopped is told from a live one. That a throw stays
// in its part is Vue's own order in the built page: e2e/display-live.viewer.spec.
import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { parse } from "vue/compiler-sfc";
import { createRenderer, defineAsyncComponent, defineComponent, h, nextTick, ref } from "vue";
import { displayBehind, endsUpdate, errorDue, failedParts, loadFailed, partOf, partsLabel, raisesAlarm, reportVueErrors } from "./displayGuard";

vi.mock("./ws/telemetry", () => ({ emitTelemetry: vi.fn() }));

// Every component App's and the viewer's templates name stands in a part, and
// every part is one the parent never patches into: a static name as its only
// attribute, no v-if / v-for / v-show on it, none under a v-for or a slot that
// hands values in (its slot would be a dynamic one).
describe("the page's templates", () => {
  type El = { type: number; tag?: string; tagType?: number; props?: { type: number; name: string; exp?: unknown; value?: { content: string } }[]; children?: El[]; loc: { start: { line: number } } };
  const COMPONENT = 1, ATTRIBUTE = 6;
  function scan(file: string) {
    const ast = parse(readFileSync(new URL(file, import.meta.url), "utf8")).descriptor.template!.ast as unknown as El;
    const names: string[] = [], outside: string[] = [], unstable: string[] = [];
    const walk = (e: El, inPart: boolean, dynamic: boolean) => {
      const part = e.tag === "DisplayPart";
      const props = e.props ?? [];
      if (part) {
        if (dynamic || props.length !== 1 || props[0]!.type !== ATTRIBUTE || props[0]!.name !== "name") unstable.push(`${file}:${e.loc.start.line}`);
        names.push(props.find(p => p.name === "name")?.value?.content ?? "?");
      } else if (e.tagType === COMPONENT && !inPart) outside.push(`${e.tag} ${file}:${e.loc.start.line}`);
      const dyn = dynamic || props.some(p => p.type !== ATTRIBUTE && (p.name === "for" || (p.name === "slot" && !!p.exp)));
      for (const c of e.children ?? []) walk(c, inPart || part, dyn);
    };
    walk(ast, false, false);
    return { names, outside, unstable };
  }
  const app = scan("App.vue"), viewer = scan("ThreeViewer.vue");
  it("name no component outside a part", () => { expect([...app.outside, ...viewer.outside]).toEqual([]); });
  it("patch into none of them", () => { expect([...app.unstable, ...viewer.unstable]).toEqual([]); });
  it("name each part once", () => {
    const all = [...app.names, ...viewer.names];
    expect(all.length).toBeGreaterThan(35);
    expect(all.filter((n, i) => all.indexOf(n) !== i)).toEqual([]);
  });
  it("the three safety keys take no value from the page: handlers and the info slot only", () => {
    const text = readFileSync(new URL("App.vue", import.meta.url), "utf8");
    const tag = /<SafetyStrip\b([^>]|=>)*?>/.exec(text)![0];
    expect(tag).not.toMatch(/\s(:|v-)/);
    expect(readFileSync(new URL("SafetyStrip.vue", import.meta.url), "utf8")).not.toContain("defineProps");
  });
});

describe("the display guard", () => {
  const mark = (displayPart: string, displayBeat?: string) => ({ dataset: { displayPart, displayBeat } });
  const all = ["app", "safety", "setup"].map(p => mark(p, "7"));
  it("a mark behind the beat, or a part that is gone, is a display that stopped — every one named", () => {
    const behind = (marks: ReturnType<typeof mark>[], seen = new Set<string>()) => displayBehind(marks, 7, seen);
    expect(behind([...all, mark("viewer", "7")])).toEqual([]);
    expect(behind([...all, mark("viewer", "6"), mark("Tools", "3")])).toEqual(["viewer", "Tools"]);
    expect(behind([mark("app"), ...all.slice(1)])).toEqual(["app"]);
    for (const gone of [0, 1, 2]) expect(behind(all.filter((_, k) => k !== gone))).toEqual([["app", "safety", "setup"][gone]]);
  });
  it("the viewer may load late, but once seen it has to stay (Codex R801 MT-I285)", () => {
    const seen = new Set<string>();
    expect(displayBehind(all, 7, seen), "still loading").toEqual([]);
    expect(displayBehind([...all, mark("viewer", "7")], 7, seen)).toEqual([]);
    expect(displayBehind(all, 7, seen), "gone").toEqual(["viewer"]);
    expect(displayBehind([...all, mark("viewer", "7")], 7, seen), "back").toEqual([]);
  });
  it("the alarm is for what the machine is operated by", () => {
    for (const p of ["app", "safety", "Safety", "Setup", "Jog", "Banner", "3D view", "Position card", "Side panel", "Program", "Start dialog", "Tool change dialog"]) expect(raisesAlarm(p), p).toBe(true);
    for (const p of ["Tools", "Offsets", "Messages", "Timeline", "Macros"]) expect(raisesAlarm(p), p).toBe(false);
  });
  it("the banner's line stays one line, however many stopped", () => {
    expect([partsLabel(["Tools"]), partsLabel(["Tools", "Sim"]), partsLabel(["Tools", "Sim", "MDI"])]).toEqual(["Tools", "Tools, Sim", "3 parts"]);
  });
  it("names the nearest part a component stands in, else App", () => {
    const at = (type: object, parent: unknown, props = {}) => ({ type, parent, props }) as unknown as Parameters<typeof partOf>[0];
    const app = at({ __name: "App" }, null), outer = at({ __name: "DisplayPart" }, app, { name: "Side panel" });
    const inner = at({ __name: "DisplayPart" }, at({ __name: "TabPanel" }, outer), { name: "Tools" });
    expect([partOf(app), partOf(null), partOf(at({ __name: "TabNav" }, outer)), partOf(at({ __name: "ToolTablePanel" }, inner))])
      .toEqual(["app", "app", "Side panel", "Tools"]);
  });
  it("tells an error that ends an update from a handler's, in a build and in development", () => {
    const code = (n: number) => `https://vuejs.org/error-reference/#runtime-${n}`;
    expect([0, 1, 13, 14, 15].every(n => endsUpdate(code(n)))).toBe(true);
    expect([2, 3, 4, 5, 6, 7, 10, 11].some(n => endsUpdate(code(n)))).toBe(false);
    expect(endsUpdate("component update") && endsUpdate("render function") && endsUpdate("async component loader")).toBe(true);
    expect([loadFailed(code(13)), loadFailed("async component loader"), loadFailed(code(1)), loadFailed(code(113))]).toEqual([true, true, false, false]);
    expect(endsUpdate("native event handler")).toBe(false);
  });
  it("an error is said at once, then once per 10 s with how often it came", () => {
    const m = new Map<string, { at: number; n: number }>();
    expect([0, 1, 9_999].map(t => errorDue("a", t, m))).toEqual([1, 0, 0]);
    expect(errorDue("b", 5, m), "another error").toBe(1);
    expect(errorDue("a", 10_000, m)).toBe(3);
    for (let i = 0; i < 200; i++) errorDue(`e${i}`, 0, m);
    expect(m.size).toBeLessThanOrEqual(50);
  });
});

// Vue's own order on a small tree of nodes: what a component's file that never
// arrives leaves behind (Codex R823 MT-I309, Fable's second look).
describe("a component whose file never arrives", () => {
  interface N { children: N[]; parent: N | null }
  const node = (): N => ({ children: [], parent: null });
  const detach = (c: N) => { c.parent?.children.splice(c.parent.children.indexOf(c), 1); c.parent = null; };
  const { createApp } = createRenderer<N, N>({
    createElement: node, createText: node, createComment: node, setText() {}, setElementText() {}, patchProp() {}, remove: detach,
    insert(c, p, a) { detach(c); p.children.splice(a ? p.children.indexOf(a) : p.children.length, 0, c); c.parent = p; },
    parentNode: n => n.parent, nextSibling: n => n.parent?.children[n.parent.children.indexOf(n) + 1] ?? null,
  });
  function page() {
    let fail = () => {};
    const open = ref(true), value = ref(0);
    const Late = defineAsyncComponent(() => new Promise<never>((_, no) => { fail = () => no(new Error("not there")); }));
    const Part = defineComponent({ props: ["name"], setup: (_, { slots }) => () => slots.default!() });
    (Part as unknown as { __name: string }).__name = "DisplayPart";
    const app = createApp({ render: () => h(Part, { name: "Tools" }, () => open.value ? [h(Late, { value: value.value })] : []) });
    vi.spyOn(console, "error").mockImplementation(() => {});
    reportVueErrors(app);
    app.mount(node());
    const settle = async () => { await new Promise(r => setTimeout(r)); await nextTick(); };
    return { open, value, settle, fail: () => fail(), end: () => { app.unmount(); vi.restoreAllMocks(); } };
  }
  it("stopped until its place is closed, however often values are handed in; nothing while it loads", async () => {
    const p = page();
    await p.settle();
    expect(failedParts(), "still loading").toEqual([]);
    p.fail();
    await p.settle();
    for (let i = 1; i <= 4; i++) { p.value.value = i; await p.settle(); }
    expect(failedParts()).toEqual(["Tools"]);
    p.open.value = false;
    await p.settle();
    expect(failedParts()).toEqual([]);
    p.end();
  });
  it("one closed before its load failed leaves nothing", async () => {
    const p = page();
    await p.settle();
    p.open.value = false;
    await p.settle();
    p.fail();
    await p.settle();
    expect(failedParts()).toEqual([]);
    p.end();
  });
});
