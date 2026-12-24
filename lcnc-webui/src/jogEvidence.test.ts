// The moved axis' position, drawn, whole and current (status truth S4a; Codex
// R806 MT806-02, R807 MT807-05). The page is a stand-in here — boxes, texts —
// the browser's own layout is e2e/status-truth.spec.ts.
import "./testGlobals";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { connected } from "./lcncWs";
import { resetOnClose } from "./ws/statusStore";
import { JOG_NOT_CURRENT, JOG_NOT_SHOWN, jogEvidence } from "./jogEvidence";
import { receiveStatus, visiblePage } from "./testStatus";
import { viewerInit } from "./ws/bulkData";

type Box = [left: number, top: number, right: number, bottom: number];
interface El { box: Box | null; text: string; data: Record<string, string>; sel: string; over?: string; parent?: El; content?: number }
let page: El[] = [];
const g = globalThis as any;
const wrap = (e: El): any => e && {
  dataset: e.data, textContent: e.text, clientWidth: 100, scrollWidth: 100,
  getClientRects: () => (e.box ? [1] : []),
  getBoundingClientRect: () => { const [left, top, right, bottom] = e.box ?? [0, 0, 0, 0]; return { left, top, right, bottom }; },
  get parentElement() { return e.parent ? wrap(e.parent) : null; }, el: e, contains: () => false,
};
const value = (place: string, axis: number, text: string, box: Box | null = [100, 100, 160, 120], parent?: El): El[] => [
  { box, text, data: { posAxis: `${axis}`, posPlace: place, posLetter: "XYZ"[axis]! }, sel: `[data-pos-axis="${axis}"]`, parent },
  { box: box && [box[0] - 20, box[1], box[0] - 5, box[3]], text: "XYZ"[axis]!, data: {}, sel: `[data-pos-name="${place}:${axis}"]`, parent }];
const now = (pos: unknown, age = 0) => { receiveStatus({ work_pos: pos }, age); vi.advanceTimersByTime(16); };

beforeEach(() => {
  vi.useFakeTimers(); connected.value = true; resetOnClose(); visiblePage(); page = [];
  viewerInit.value = { axes: ["X", "Y", "Z"] } as typeof viewerInit.value;
  vi.stubGlobal("window", { innerWidth: 1000, innerHeight: 800 });
  vi.stubGlobal("HTMLInputElement", class {});
  vi.stubGlobal("getComputedStyle", (w: any) => ({ overflowX: w.el.over ?? "visible", overflowY: w.el.over ?? "visible", position: "static" }));
  vi.stubGlobal("document", { ...g.document,
    // what an element draws: its box, or as wide as its words
    createRange: () => { let e: El; return { selectNodeContents: (w: any) => { e = w.el; }, getBoundingClientRect: () => { const [left, top, right, bottom] = e.box!; return { left, top, right: e.content ? left + e.content : right, bottom }; } }; },
    querySelectorAll: (s: string) => page.filter(e => e.sel === s).map(wrap),
    querySelector: (s: string) => { const e = page.find(x => x.sel === s); return e ? wrap(e) : null; } });
});
afterEach(() => { vi.runAllTimers(); vi.unstubAllGlobals(); vi.useRealTimers(); connected.value = false; });

describe("jogEvidence", () => {
  it("the digits of the adopted status, in either place's writing", () => {
    now([12.3456, 0, 0]);
    page = value("card", 0, "12.346"); expect(jogEvidence([0])).toBeNull();
    page = value("field", 0, "12.346"); expect(jogEvidence([0])).toBeNull();
    page = value("card", 0, "12.345"); expect(jogEvidence([0]), "frozen").toBe(JOG_NOT_CURRENT);
  });
  it("every moved axis, not only one of them", () => {
    now([1, 2, 3]);
    page = [...value("card", 0, "1.000"), ...value("card", 1, "0.000", [100, 130, 160, 150])];
    expect([jogEvidence([0]), jogEvidence([0, 1])]).toEqual([null, JOG_NOT_CURRENT]);
    expect(jogEvidence([0, 2]), "Z is nowhere").toBe(JOG_NOT_SHOWN);
  });
  it("one place is enough, two that disagree are none", () => {
    now([1, 0, 0]);
    page = [...value("card", 0, "1.000"), ...value("field", 0, "0.500", [300, 700, 360, 720])];
    expect(jogEvidence([0])).toBe(JOG_NOT_CURRENT);
    page = [...value("card", 0, "1.000"), ...value("field", 0, "0.500", null)];
    expect(jogEvidence([0]), "the wrong one is not on screen").toBeNull();
  });
  it("whole: not cut by the window, a scroller or the pinned Safety section, and named", () => {
    now([1, 0, 0]);
    const cut = (box: Box, parent?: El) => { page = value("card", 0, "1.000", box, parent); return jogEvidence([0]); };
    expect(cut([960, 100, 1020, 120]), "half past the edge").toBe(JOG_NOT_SHOWN);
    expect(cut([1100, 100, 1160, 120]), "scrolled out").toBe(JOG_NOT_SHOWN);
    const scroller = (l: number, r: number): El => ({ box: [l, 0, r, 800], text: "", data: {}, sel: "", over: "auto" });
    expect(cut([300, 100, 360, 120], scroller(200, 340))).toBe(JOG_NOT_SHOWN);
    expect(cut([300, 100, 360, 120], scroller(200, 900))).toBeNull();
    const under = (box: Box) => {
      page = [...value("card", 0, "1.000", [300, 100, 360, 120]), { box, text: "", data: {}, sel: ".safetyStrip" }];
      return jogEvidence([0]);
    };
    expect(under([340, 0, 700, 800]), "the figure partly under the pinned section").toBe(JOG_NOT_SHOWN);
    expect(under([0, 0, 290, 800]), "its name partly under it").toBe(JOG_NOT_SHOWN);
    expect(under([0, 0, 270, 800]), "beside it").toBeNull();
    page = value("card", 0, "1.000").slice(0, 1);
    expect(jogEvidence([0]), "no name beside it").toBe(JOG_NOT_SHOWN);
  });
  // Codex R808 MT-I291
  it("a finger zoom: only what it leaves on screen", () => {
    now([1, 0, 0]);
    const zoom = (offsetLeft: number, offsetTop: number) => vi.stubGlobal("window", { innerWidth: 1000, innerHeight: 800, visualViewport: { offsetLeft, offsetTop, width: 250, height: 200 } });
    page = value("card", 0, "1.000");
    zoom(0, 0); expect(jogEvidence([0])).toBeNull();
    zoom(130, 0); expect(jogEvidence([0]), "cut").toBe(JOG_NOT_SHOWN);
    zoom(500, 400); expect(jogEvidence([0]), "off screen").toBe(JOG_NOT_SHOWN);
    page.push(...value("field", 0, "1.000", [600, 500, 660, 520]));
    expect(jogEvidence([0]), "the other place is on it").toBeNull();
    page = [...value("card", 0, "0.500"), ...value("field", 0, "1.000", [600, 500, 660, 520])];
    expect(jogEvidence([0]), "a wrong one nobody sees").toBeNull();
    zoom(0, 0); expect(jogEvidence([0]), "the wrong one is what he sees").toBe(JOG_NOT_CURRENT);
  });
  it("the name says the axis the index is NOW; a figure its own box cuts is none", () => {
    now([1, 0, 0]);
    page = value("card", 0, "1.000"); page[1]!.text = "Y";
    expect(jogEvidence([0]), "named Y").toBe(JOG_NOT_CURRENT);
    page.push(...value("field", 0, "1.000", [300, 700, 360, 720]));
    expect(jogEvidence([0]), "whatever the other place says").toBe(JOG_NOT_CURRENT);
    page = value("card", 0, "1.000"); page[0]!.content = 70;
    expect(jogEvidence([0]), "wider than its column, cut by nothing").toBeNull();
    page[0]!.over = "hidden";
    expect(jogEvidence([0]), "the figure cut").toBe(JOG_NOT_SHOWN);
    page = value("card", 0, "1.000"); viewerInit.value = null;
    expect(jogEvidence([0]), "no axis set").toBe(JOG_NOT_CURRENT);
  });
  it("no status, an old one, no value: none", () => {
    page = value("card", 0, "1.000");
    expect(jogEvidence([0])).toBe(JOG_NOT_CURRENT);
    now([1]); vi.advanceTimersByTime(1000);
    expect(jogEvidence([0]), "over a second old").toBe(JOG_NOT_CURRENT);
    page = value("card", 0, "—"); now([null]);
    expect(jogEvidence([0])).toBe(JOG_NOT_CURRENT);
  });
  it("a standing axis: equal digits hold as long as statuses come", () => {
    page = value("card", 0, "1.000");
    for (let i = 0; i < 300; i++) { now([1]); vi.advanceTimersByTime(184); expect(jogEvidence([0])).toBeNull(); }
  });
});
