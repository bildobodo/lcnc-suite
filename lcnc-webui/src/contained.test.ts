// contained.ts / displayGuard.ts: a throw inside a part's update stays in the
// part (24.12.2026). The order is Vue's own, through a minimal renderer.
import { afterEach, describe, expect, it, vi } from "vitest";
import { computed, createRenderer, defineComponent, h, nextTick, ref, watch, type Component } from "vue";
import { contained } from "./contained";
import { displayBehind, errorDue } from "./displayGuard";

interface N { tag: string; children: N[]; parent: N | null; text: string }
const node = (tag: string, text = ""): N => ({ tag, children: [], parent: null, text });
const detach = (c: N) => { if (c.parent) { c.parent.children.splice(c.parent.children.indexOf(c), 1); c.parent = null; } };
const { createApp } = createRenderer<N, N>({
  createElement: tag => node(tag), createText: t => node("#text", t), createComment: t => node("#comment", t),
  setText: (n, t) => { n.text = t; }, setElementText: (n, t) => { n.children = []; n.text = t; },
  insert: (c, p, anchor) => { detach(c); const i = anchor ? p.children.indexOf(anchor) : -1; p.children.splice(i < 0 ? p.children.length : i, 0, c); c.parent = p; },
  remove: detach, parentNode: n => n.parent,
  nextSibling: n => (n.parent ? n.parent.children[n.parent.children.indexOf(n) + 1] ?? null : null),
  patchProp: () => {},
});
const textOf = (n: N): string => n.text + n.children.map(textOf).join("");
const find = (n: N, tag: string): N | null => (n.tag === tag ? n : n.children.reduce<N | null>((f, c) => f ?? find(c, tag), null));

/** A page of a part and a strip after it; the part's watcher source throws on `n` = 2. */
function page(wrap: (c: Component) => Component) {
  const n = ref(0), errors: string[] = [];
  const Part = defineComponent({ props: { n: { type: Number, required: true } }, emits: ["hit"],
    setup(p, { expose, emit }) {
      const bad = computed(() => { if (p.n === 2) throw new Error("the part broke"); return p.n; });
      watch(bad, () => {});
      expose({ double: () => p.n * 2, hit: () => emit("hit", p.n) });
      return () => h("part", String(p.n));
    } });
  const Strip = defineComponent({ props: { n: { type: Number, required: true } }, setup: p => () => h("strip", String(p.n)) });
  const Wrapped = wrap(Part), part = ref<any>(null), hits: number[] = [];
  const app = createApp({ render: () => h("page", [h(Wrapped, { ref: part, n: n.value, onHit: (k: number) => hits.push(k) }), h(Strip, { n: n.value })]) });
  app.config.errorHandler = e => { errors.push((e as Error).message); };
  const root = node("root");
  app.mount(root);
  return { n, errors, part, hits, app, read: (tag: string) => textOf(find(root, tag)!) };
}

describe("a contained part", () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it("the defect: without it the throw ends the page's update — the strip keeps its last state", async () => {
    const p = page(c => c);
    p.n.value = 2;
    await nextTick();
    expect(p.errors).toEqual(["the part broke"]);
    expect(p.read("strip")).toBe("0");
  });

  it("with it the strip follows, then and later; the error is reported", async () => {
    const p = page(c => contained(c, "Part"));
    for (const k of [1, 2, 3, 4]) {
      p.n.value = k;
      await nextTick();
      expect(p.read("strip"), `n = ${k}`).toBe(String(k));
    }
    expect(p.errors[0]).toBe("the part broke");
    p.app.unmount();
  });

  it("is the part to its parent: props, events and exposed functions pass", async () => {
    const p = page(c => contained(c, "Part"));
    p.n.value = 1;
    await nextTick();
    expect(p.read("part"), "in the same flush").toBe("1");
    expect(p.part.value.double()).toBe(2);
    expect("double" in p.part.value).toBe(true);
    expect(p.part.value.nothing).toBeUndefined();
    p.part.value.hit();
    expect(p.hits).toEqual([1]);
    expect(p.errors).toEqual([]);
  });
});

describe("the display guard", () => {
  const mark = (displayPart: string, displayBeat?: string) => ({ dataset: { displayPart, displayBeat } });
  const all = ["app", "safety", "setup"].map(p => mark(p, "7"));
  it("a mark behind the beat, or a part that is gone, is a display that stopped — named", () => {
    const behind = (marks: ReturnType<typeof mark>[], seen = new Set<string>()) => displayBehind(marks, 7, seen);
    expect(behind([...all, mark("viewer", "7")])).toBeNull();
    expect(behind([...all, mark("viewer", "6")])).toBe("viewer");
    expect(behind([mark("app"), ...all.slice(1)])).toBe("app");
    for (const gone of [0, 1, 2]) expect(behind(all.filter((_, k) => k !== gone))).toBe(["app", "safety", "setup"][gone]);
  });
  it("the viewer may load late, but once seen it has to stay (Codex R801 MT-I285)", () => {
    const seen = new Set<string>();
    expect(displayBehind(all, 7, seen), "still loading").toBeNull();
    expect(displayBehind([...all, mark("viewer", "7")], 7, seen)).toBeNull();
    expect(displayBehind(all, 7, seen), "gone").toBe("viewer");
    expect(displayBehind([...all, mark("viewer", "7")], 7, seen), "back").toBeNull();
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
