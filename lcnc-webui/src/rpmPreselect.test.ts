// The strip's RPM field follows the commanded speed's MAGNITUDE (F4): LinuxCNC
// reports it negative in reverse (measured on the sim 2026-12-09: Rev 1000 →
// −1000, + → −1100). A held draft survives the status until the controller
// takes it (BG-27) — in both directions.
import { describe, it, expect } from "vitest";
import { nextTick, ref } from "vue";
import { useRpmPreselect } from "./rpmPreselect";

function setup(start = 1000) {
  const speed = ref<number | null>(0);
  const spinning = ref(false);
  const field = ref(start);
  let writes = 0;
  const p = useRpmPreselect({ speed, spinning, field, written: () => { writes++; } });
  return { speed, spinning, field, p, writes: () => writes };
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
});
