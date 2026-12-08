// The camera card is THIS tab's (operator 2026-12-08): its place, size and
// open state are read from the device's stored section once per page load
// and never follow a later change from elsewhere; every change of the tab
// stores its whole card state; the tab's own "Reset This Device" takes the
// reset state once the gateway confirmed it.
import "./testGlobals";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { nextTick } from "vue";
import {
  initServerDefaults, invalidateServerSettings, registerSettingsSaver, resetSettingsForTests, updateServerCache,
  type CameraDefaults,
} from "./defaults";
import {
  cardGestureEnded, cardGestureStarted, ownResetDone, ownResetSent, pipH, pipVisible, pipW, pipX, pipY, resetCameraCardForTests, storeCard,
} from "./cameraCard";

const sent: { section: string; data: any; base: number }[] = [];
registerSettingsSaver((section, data, base) => {
  sent.push({ section, data: structuredClone(data), base });
  return `r${sent.length}`;
});

const OVERLAY = { showCrosshair: true, showCircle: true, showGrid: false, circleRadius: 50, gridSpacing: 50,
                  overlayOpacity: 0.8, overlayColor: "#00ff00" };
const cam = (x: number, h: number, visible = true, over: Partial<CameraDefaults> = {}): CameraDefaults =>
  ({ ...OVERLAY, pipX: x, pipY: 20, pipWidth: 400, pipHeight: h, pipVisible: visible, ...over });
const DEVICE = { id: "dev-test", name: "" };
const card = () => ({ x: pipX.value, y: pipY.value, w: pipW.value, h: pipH.value, visible: pipVisible.value });

/** A page load: no settings yet, the card on its fallback. */
async function pageLoad() {
  resetSettingsForTests();
  await nextTick();               // the readiness edge true → false is seen before the next one
  resetCameraCardForTests();
  sent.length = 0;
}

beforeEach(async () => {
  vi.useFakeTimers();
  await pageLoad();
});
afterEach(() => { vi.useRealTimers(); });

describe("the stored card is read once per page load", () => {
  it("is taken when the server's settings come, and never follows a later change, a reconnect or a new init", async () => {
    expect(card().visible, "before the server's settings: the fallback (closed)").toBe(false);
    initServerDefaults({ camera: cam(100, 240) }, true, { camera: 3 }, DEVICE);
    await nextTick();
    expect(card()).toEqual({ x: 100, y: 20, w: 400, h: 240, visible: true });
    // another tab of the device saves: a newer state arrives
    updateServerCache({ camera: cam(300, 180, false) }, { camera: 4 }, DEVICE);
    await nextTick();
    expect(card(), "another tab's change never moves or closes the card").toEqual({ x: 100, y: 20, w: 400, h: 240, visible: true });
    // the gateway restarts under the open page: a renewed binding, a new init
    invalidateServerSettings();
    await nextTick();
    updateServerCache({ camera: cam(500, 300, false) }, { camera: 1 }, DEVICE);
    await nextTick();
    expect(card(), "a reconnect never moves or closes the card").toEqual({ x: 100, y: 20, w: 400, h: 240, visible: true });
  });

  it("settings that come late (a failed bootstrap fetch) are taken then — not after the tab changed its card", async () => {
    initServerDefaults({}, false, undefined, undefined);    // the bootstrap fetch failed
    await nextTick();
    expect(card().visible).toBe(false);
    updateServerCache({ camera: cam(100, 240) }, { camera: 3 }, DEVICE);   // the connection brings them
    await nextTick();
    expect(card(), "taken when they come").toEqual({ x: 100, y: 20, w: 400, h: 240, visible: true });

    await pageLoad();
    initServerDefaults({}, false, undefined, undefined);
    await nextTick();
    pipVisible.value = true;             // Show before the settings came
    pipX.value = 50;
    storeCard();
    updateServerCache({ camera: cam(100, 240, false) }, { camera: 3 }, DEVICE);
    await nextTick();
    expect(card(), "the tab's own change stands").toMatchObject({ x: 50, visible: true });
  });
});

describe("a change of the tab stores its whole card", () => {
  it("the open state and the layout of THIS tab, the overlay as the server holds it", async () => {
    initServerDefaults({ camera: cam(100, 240) }, true, { camera: 3 }, DEVICE);
    await nextTick();
    // another tab closed the card and moved it; Settings changed the overlay
    updateServerCache({ camera: cam(300, 180, false, { showCrosshair: false }) }, { camera: 4 }, DEVICE);
    await nextTick();
    pipX.value = 120;                    // this tab drags its card
    storeCard();
    vi.advanceTimersByTime(300);
    expect(sent).toHaveLength(1);
    expect(sent[0]!.section).toBe("camera");
    expect(sent[0]!.base, "on the revision the tab knows").toBe(4);
    expect(sent[0]!.data).toEqual(cam(120, 240, true, { showCrosshair: false }));
  });
});

describe("this tab's own Reset This Device", () => {
  const reset = cam(-1, 240, false);

  it("takes the reset state after the confirmed reply — the new revision before or after the reply", async () => {
    for (const order of ["state then reply", "reply then state"] as const) {
      await pageLoad();
      initServerDefaults({ camera: cam(100, 300) }, true, { camera: 3 }, DEVICE);
      await nextTick();
      ownResetSent();
      if (order === "state then reply") {
        updateServerCache({ camera: reset }, { camera: 4 }, DEVICE);
        await nextTick();
        expect(card().h, `${order}: not before the reply`).toBe(300);
        ownResetDone(true);
      } else {
        ownResetDone(true);
        expect(card().h, `${order}: not before the new state`).toBe(300);
        updateServerCache({ camera: reset }, { camera: 4 }, DEVICE);
        await nextTick();
      }
      expect(card(), order).toEqual({ x: -1, y: 20, w: 400, h: 240, visible: false });
      // and only once: a later change of another tab does not move it again
      updateServerCache({ camera: cam(300, 180) }, { camera: 5 }, DEVICE);
      await nextTick();
      expect(card().h, `${order}: once`).toBe(240);
    }
  });

  // Codex R611 MT-I100: the confirmed reply may come before the reset's state;
  // the dialog closes then and the operator can use the card. A NEWER own
  // action ends the pending take — a finished change, a gesture at its start.
  it("a newer own change after the confirmed reply keeps the card — finished, or a gesture still held", async () => {
    for (const how of ["finished change", "held gesture", "change before the reply"] as const) {
      await pageLoad();
      initServerDefaults({ camera: cam(100, 300) }, true, { camera: 3 }, DEVICE);
      await nextTick();
      ownResetSent();
      if (how !== "change before the reply") ownResetDone(true);
      if (how === "held gesture") {
        cardGestureStarted();
        pipH.value = 270;                  // the resize under way
      } else {
        pipX.value = 120; pipH.value = 330; pipVisible.value = true;
        storeCard();
      }
      if (how === "change before the reply") ownResetDone(true);
      updateServerCache({ camera: reset }, { camera: 4 }, DEVICE);   // the reset's state, late
      await nextTick();
      expect(card(), how).toEqual(how === "held gesture"
        ? { x: 100, y: 20, w: 400, h: 270, visible: true }
        : { x: 120, y: 20, w: 400, h: 330, visible: true });
      if (how === "held gesture") {
        storeCard();                       // the gesture ends: still the tab's own
        updateServerCache({ camera: cam(300, 180) }, { camera: 5 }, DEVICE);
        await nextTick();
        expect(card().h, "held gesture: nothing taken after its end").toBe(270);
      }
    }
  });

  it("a gesture held since before the reset: no take under it, and its end is the newer action", async () => {
    initServerDefaults({ camera: cam(100, 300) }, true, { camera: 3 }, DEVICE);
    await nextTick();
    cardGestureStarted();                  // a drag held (another finger confirms the reset)
    pipX.value = 140;
    ownResetSent();
    ownResetDone(true);
    updateServerCache({ camera: reset }, { camera: 4 }, DEVICE);
    await nextTick();
    expect(card(), "nothing taken under the held gesture").toEqual({ x: 140, y: 20, w: 400, h: 300, visible: true });
    storeCard();
    await nextTick();
    expect(card(), "its end keeps the tab's card").toEqual({ x: 140, y: 20, w: 400, h: 300, visible: true });
  });

  // Codex R613 MT-I101: the card unmounted under a gesture (focus lost, the
  // camera function off before the release): the lock ends with its owner.
  it("a gesture whose card went away no longer blocks a later own reset; nothing of it is stored", async () => {
    initServerDefaults({ camera: cam(100, 300) }, true, { camera: 3 }, DEVICE);
    await nextTick();
    cardGestureStarted();
    pipH.value = 270;                      // the resize under way
    cardGestureEnded();                    // its card unmounted
    vi.advanceTimersByTime(300);
    expect(sent, "a function switched off is no change of the card").toHaveLength(0);
    expect(card().h, "the tab keeps what it showed").toBe(270);
    ownResetSent();
    ownResetDone(true);
    updateServerCache({ camera: reset }, { camera: 4 }, DEVICE);
    await nextTick();
    expect(card(), "the later own reset is taken").toEqual({ x: -1, y: 20, w: 400, h: 240, visible: false });
  });

  it("a reset held back under a gesture that began before it is dropped when the card goes away — never left for a later bump", async () => {
    initServerDefaults({ camera: cam(100, 300) }, true, { camera: 3 }, DEVICE);
    await nextTick();
    cardGestureStarted();                  // held since before the reset
    pipX.value = 140;
    ownResetSent();
    ownResetDone(true);
    updateServerCache({ camera: reset }, { camera: 4 }, DEVICE);
    await nextTick();
    expect(card().x, "held back under the gesture").toBe(140);
    cardGestureEnded();                    // its card unmounted
    updateServerCache({ camera: cam(300, 180) }, { camera: 5 }, DEVICE);   // an unrelated later bump
    await nextTick();
    expect(card(), "the dropped reset never lands later").toEqual({ x: 140, y: 20, w: 400, h: 300, visible: true });
  });

  it("a refused reset takes nothing, even when another tab's change came meanwhile", async () => {
    initServerDefaults({ camera: cam(100, 300) }, true, { camera: 3 }, DEVICE);
    await nextTick();
    ownResetSent();
    updateServerCache({ camera: cam(300, 180) }, { camera: 4 }, DEVICE);
    await nextTick();
    ownResetDone(false);
    await nextTick();
    expect(card()).toEqual({ x: 100, y: 20, w: 400, h: 300, visible: true });
  });
});
