import { describe, expect, it } from "vitest";
import { probeMachineState, probeMachineText, probeSectionLine, settingsOpenText, timeOfDay, valuesSource, type ProbeBooking, type ProbeBookingEntry } from "./probeMachine";
import { PROBE_FALLBACK, probeVarMap, surfaceVarMap } from "./probeVars";
import { changesJob, probeJobVars } from "./probeJob";
import type { ProbeView } from "./probeViews";
import type { FieldState } from "./fieldState";

const { autoZero: _a, ...P } = PROBE_FALLBACK;
const T = new Date(2026, 10, 24, 5, 12, 30).getTime();
const booking = (over: Record<string, Partial<ProbeBookingEntry> | null> = {}, map = probeVarMap(P, 1)): ProbeBooking => {
  const keys: Record<string, ProbeBookingEntry> = Object.fromEntries(Object.entries(map)
    .map(([k, v]) => [k, { value: v, outcome: "applied" as const, t: T, job: "probe" }]));
  for (const [k, v] of Object.entries(over)) {
    if (v === null) delete keys[k];
    else keys[k] = { ...(keys[k] ?? { value: null, outcome: null, t: T }), ...v };
  }
  return { version: 1, keys };
};
/** The line of Outside: its job, its own inputs' states (`st`), against `b`. */
const HELD = { ...PROBE_FALLBACK };
const state = (b: ProbeBooking | null, st: Record<string, FieldState> = {}, stored = true, view: ProbeView = "outside", form = {}) =>
  probeMachineState(probeJobVars({ view }, HELD, { ...HELD, ...form }),
    valuesSource(stored, Object.entries(st).filter(([f]) => changesJob({ view }, f, HELD, { ...HELD, ...form })).map(([, v]) => v)), b);
const text = (b: ProbeBooking | null, st: Record<string, FieldState> = {}, stored = true) => probeMachineText(state(b, st, stored));
/** The line with an open edit: the input's own value, its field's state. */
const edited = (b: ProbeBooking | null, form: object, st: Record<string, FieldState>, view: ProbeView = "outside") =>
  probeMachineText(state(b, st, true, view, form));

describe("what the machine holds of the probing form (P5-2 c)", () => {
  it("every value applied or read, equal, on this Link: on the machine, with the last time", () => {
    expect(text(booking())).toBe("Saved · on the machine · 05:12");
    expect(text(booking({ "3015": { outcome: "read" } }))).toBe("Saved · on the machine · 05:12");
    expect(text(booking({ "3015": { t: T + 60_000 } }))).toBe("Saved · on the machine · 05:13");
  });

  it("another value, or none booked: the next probe writes it", () => {
    expect(text(booking({ "3015": { value: 60 } }))).toBe("Saved · the next probe writes it");
    expect(text(booking({ "3015": null }))).toBe("Saved · the next probe writes it");
    expect(text({ version: 0, keys: {} })).toBe("Saved · the next probe writes it");
  });

  it("every write refused, nothing taken: not even partly on the machine", () => {
    const map = probeVarMap(P, 1);
    const none = Object.fromEntries(Object.entries(map).map(([k, v]) => [k, { value: null, outcome: null, refused: v }]));
    expect(text(booking(none))).toBe("Saved · the next probe writes it");
  });

  it("a section the server never held is no 'Saved'", () => {
    expect(text({ version: 0, keys: {} }, {}, false)).toBe("Defaults · the next probe writes them");
    expect(text(booking({ "3015": { outcome: "unknown", value: null } }), {}, false)).toBe("Defaults · machine value unknown");
    expect(text(booking(), {}, false), "the source is named with everything on the machine").toBe("Defaults · on the machine · 05:12");
  });

  it("one unknown value makes the line unknown — whatever the others are", () => {
    expect(text(booking({ "3015": { outcome: "unknown", value: null } }))).toBe("Saved · machine value unknown");
    expect(text(booking({ "3015": { outcome: "unknown", value: null }, "3016": { value: 1 } }))).toBe("Saved · machine value unknown");
  });

  it("some taken, some refused before the write", () => {
    expect(text(booking({ "3015": { outcome: "applied", value: 25, refused: P.slowFr } })))
      .toBe("Saved · partly on the machine · next probe writes it");
    // a refusal of ANOTHER value says nothing about this one
    expect(text(booking({ "3015": { outcome: "applied", value: 25, refused: 99 } }))).toBe("Saved · the next probe writes it");
  });

  it("an open edit takes no unknown value out of the line", () => {
    // Codex R470 MT-I40: the edited field's own key, and any other's
    const b = booking({ "3025": { outcome: "unknown", value: null } });
    for (const st of ["draft", "refused"] as const) {
      expect(edited(b, { diameterHint: 60 }, { diameterHint: st })).toBe("Not saved yet · machine value unknown");
      expect(edited(b, { edgeWidth: 3 }, { edgeWidth: st })).toBe("Not saved yet · machine value unknown");
    }
  });

  it("the machine holds the saved input, the form another: the next probe writes what the form shows", () => {
    const b = booking();
    expect(edited(b, { diameterHint: 60 }, { diameterHint: "draft" })).toBe("Not saved yet · the next probe writes it");
    expect(edited(b, { autoZero: true }, { autoZero: "draft" })).toBe("Not saved yet · the next probe writes it");
    expect(edited(booking({ "3025": { outcome: "applied", value: 0, refused: 60 } }), { diameterHint: 60 }, { diameterHint: "draft" }))
      .toBe("Not saved yet · partly on the machine");
    // taken before the server held it; then it is on the machine
    const taken = booking({ "3025": { value: 60 } });
    expect(edited(taken, { diameterHint: 60 }, { diameterHint: "draft" })).toBe("Not saved yet · on the machine · 05:12");
    expect(edited(taken, { diameterHint: 60 }, {})).toBe("Saved · on the machine · 05:12");
  });

  it("an open setting of Settings › Probing never counts: the job runs with the held one", () => {
    expect(edited(booking(), { slowFr: 800 }, { slowFr: "refused" })).toBe("Saved · on the machine · 05:12");
    expect(settingsOpenText(true)).toBe("Probe settings not saved — the saved ones apply");
    expect(settingsOpenText(false)).toBe("Probe settings not saved — the defaults apply");
  });

  it("an edit of another job's value is no part of this one's", () => {
    expect(edited(booking(), { scanX0: 5 }, {})).toBe("Saved · on the machine · 05:12");
    expect(edited(booking(), { scanX0: 5 }, { scanX0: "draft" })).toBe("Saved · on the machine · 05:12");
    const scan = booking({}, surfaceVarMap(P));
    expect(edited(scan, { edgeWidth: 5 }, { edgeWidth: "draft" }, "surface")).toBe("Saved · on the machine · 05:12");
    expect(edited(scan, { scanX0: 5 }, { scanX0: "draft" }, "surface")).toBe("Not saved yet · the next probe writes it");
    expect(edited(scan, { autoZero: true }, { autoZero: "draft" }, "surface")).toBe("Saved · on the machine · 05:12");
  });

  it("Angle: 'on the machine' only when the job of its turning cells is — an unknown rotation switch is said", () => {
    // Codex R786 MT-I271, probe E: the line left #3031 out and claimed a match with 0 of 9 cells
    const line = (form: { autoZero: boolean; wcoRotation: number }, at: Partial<ProbeBookingEntry>) =>
      probeMachineText(state(booking({ "3031": at }, probeVarMap(P, form.autoZero ? 0 : 1)), {}, true, "angle", form));
    const none = { value: null, outcome: "unknown" as const };
    for (const form of [{ autoZero: true, wcoRotation: 0 }, { autoZero: false, wcoRotation: 1 }]) {
      expect(line(form, { value: 1 })).toBe("Saved · the next probe writes it");
      expect(line(form, none)).toBe("Saved · machine value unknown");
      expect(line(form, { value: 0 })).toBe("Saved · on the machine · 05:12");
    }
    const both = { autoZero: true, wcoRotation: 1 };
    expect(line(both, { value: 1 })).toBe("Saved · on the machine · 05:12");
    expect(line(both, none)).toBe("Saved · machine value unknown");
    expect(line(both, { value: 0 }), "after its Z cell: the turning ones still bring it").toBe("Saved · the next probe writes it");
  });

  it("the offset is no part of it, the calibration's axis only of Calibrate", () => {
    expect(text(booking({ "3032": { outcome: "unknown", value: null }, "3036": { outcome: "unknown", value: null } })))
      .toBe("Saved · on the machine · 05:12");
  });

  it("Calibrate compares its axis choice and its mode", () => {
    expect(state(booking(), {}, true, "cal").kind, "#3036 not booked").toBe("next");
    expect(state(booking({ "3036": { value: 0, outcome: "applied" } }), {}, true, "cal", { autoZero: true }).kind).toBe("machine");
  });

  it("the surface map's job has its own numbers", () => {
    const b = booking({}, surfaceVarMap(P));
    expect(state(b, {}, true, "surface").kind).toBe("machine");
    expect(state(b).kind).toBe("next");
  });

  it("nothing read is no claim", () => {
    expect(text(null)).toBe("Machine state not read yet");
    expect(probeMachineState(null, "saved", booking()).kind).toBe("unread");
  });

  it("a refusal reason takes the line", () => {
    expect(probeSectionLine({ why: "settings.json not written", red: true }, state(booking()))).toEqual({ text: "Not saved: settings.json not written", refused: true });
    expect(probeSectionLine({ why: "enter it again", red: false }, state(booking()))).toEqual({ text: "Not saved: enter it again", refused: false });
    expect(probeSectionLine(null, state(booking()))).toEqual({ text: `Saved · on the machine · ${timeOfDay(T)}`, refused: false });
  });

  it("every text of the line stays within 60 characters", () => {
    const all = [booking(), booking({ "3015": { value: 60 } }), booking({ "3015": { outcome: "unknown" } }),
      booking({ "3015": { outcome: "applied", value: 25, refused: P.slowFr } }), null].map(b => text(b));
    const draft = [booking(), booking({ "3015": { value: 60 } }), booking({ "3015": { outcome: "unknown" } })]
      .map(b => edited(b, { diameterHint: 60 }, { diameterHint: "draft" }));
    for (const t of [...all, ...draft, settingsOpenText(true), settingsOpenText(false),
      edited(booking({ "3025": { outcome: "applied", value: 0, refused: 60 } }), { diameterHint: 60 }, { diameterHint: "draft" }), text({ version: 0, keys: {} }, {}, false)]) expect(t.length, t).toBeLessThanOrEqual(60);
  });
});
