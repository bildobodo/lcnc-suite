// The camera picture's one line and its action (CAM plan v2 §5.1, v3 §3):
// the precedence as a table — final states first, this request's own
// trouble, an unknown status, the source, then this open's own evidence.
import { describe, expect, it } from "vitest";
import {
  CAMERA_LINES, decideCamera, knownStatus, nextRetry, OPENING_MS, pageNonce, parseCameraStatus,
  STATUS_FRESH_MS, type CameraInput, type CameraStatus,
} from "./cameraView";

const FRESH: CameraStatus = { state: "streaming", frame_age_s: 0.1, viewer: { state: "active", send_age_s: 0.1 } };
const at = (status: CameraStatus | null, over: Partial<CameraInput> = {}): CameraInput =>
  ({ local: "showing", openedAt: 0, now: 10_000, status, statusAt: status ? 9_000 : null, ...over });

describe("decideCamera", () => {
  it("a final source state wins over everything and ends the request", () => {
    for (const [state, line] of [["off", CAMERA_LINES.off], ["unconfigured", CAMERA_LINES.unconfigured],
                                 ["needs_opencv", CAMERA_LINES.needs_opencv], ["stuck", CAMERA_LINES.stuck]] as const) {
      for (const local of ["opening", "showing", "error", "retrying"] as const) {
        expect(decideCamera(at({ state, frame_age_s: null }, { local }))).toEqual({ line, action: "end" });
      }
      // an ended request keeps the final line and retries nothing
      expect(decideCamera(at({ state, frame_age_s: null }, { local: "ended" }))).toEqual({ line, action: "none" });
    }
  });

  it("this request lost comes before the source's state", () => {
    for (const local of ["error", "retrying"] as const) {
      expect(decideCamera(at(FRESH, { local }))).toEqual({ line: CAMERA_LINES.lost, action: "none" });
      expect(decideCamera(at({ state: "reconnecting", frame_age_s: null }, { local })).line).toBe(CAMERA_LINES.lost);
      expect(decideCamera(at(null, { local })).line).toBe(CAMERA_LINES.lost);
    }
  });

  it("a failed or expired status never keeps an old positive state", () => {
    expect(decideCamera(at(null))).toEqual({ line: CAMERA_LINES.unknown, action: "none" });
    const old = at(FRESH, { statusAt: 10_000 - STATUS_FRESH_MS - 1 });
    expect(knownStatus(old)).toBeNull();
    expect(decideCamera(old)).toEqual({ line: CAMERA_LINES.unknown, action: "none" });
    expect(decideCamera(at(FRESH, { statusAt: 10_000 - STATUS_FRESH_MS })).line).toBeNull();
  });

  it("a source that does not stream, or an old frame, says reconnecting", () => {
    for (const state of ["connecting", "reconnecting", "idle"] as const) {
      expect(decideCamera(at({ state, frame_age_s: null }))).toEqual({ line: CAMERA_LINES.reconnecting, action: "none" });
    }
    expect(decideCamera(at({ ...FRESH, frame_age_s: 3.5 })).line).toBe(CAMERA_LINES.reconnecting);
    expect(decideCamera(at({ ...FRESH, frame_age_s: null })).line).toBe(CAMERA_LINES.reconnecting);
  });

  it("opening keeps the cover and reopens past its bound with a fresh source", () => {
    const opening = { ...FRESH, viewer: { state: "none_yet" as const, send_age_s: null } };
    expect(decideCamera(at(opening, { local: "opening", openedAt: 10_000 - OPENING_MS })))
      .toEqual({ line: CAMERA_LINES.opening, action: "none" });
    expect(decideCamera(at(opening, { local: "opening", openedAt: 10_000 - OPENING_MS - 1 })))
      .toEqual({ line: CAMERA_LINES.opening, action: "reopen" });
    // an idle source while this request opens: the booking has not landed yet
    expect(decideCamera(at({ state: "idle", frame_age_s: null }, { local: "opening", openedAt: 0 })))
      .toEqual({ line: CAMERA_LINES.opening, action: "none" });
    // a source not streaming: no reopen of the request, the source's line
    expect(decideCamera(at({ state: "connecting", frame_age_s: null }, { local: "opening", openedAt: 0 })))
      .toEqual({ line: CAMERA_LINES.reconnecting, action: "none" });
  });

  it("showing: gone covers and reopens — null is no fresh send (Codex R548)", () => {
    const gone = { ...FRESH, viewer: { state: "gone" as const, send_age_s: null } };
    expect(decideCamera(at(gone))).toEqual({ line: CAMERA_LINES.lost, action: "reopen" });
    // the R548 trap: `null > 3` is false in JavaScript — gone must not depend on it
    expect((null as unknown as number) > 3).toBe(false);
    // an answer without this open's part (it was for an earlier open): no claim
    const noViewer: CameraStatus = { state: "streaming", frame_age_s: 0.1 };
    expect(decideCamera(at(noViewer))).toEqual({ line: null, action: "none" });
  });

  it("showing: a send older than 3 s with a fresh source reopens; fresh sends clear the cover", () => {
    expect(decideCamera(at({ ...FRESH, viewer: { state: "active", send_age_s: 3.2 } })))
      .toEqual({ line: CAMERA_LINES.lost, action: "reopen" });
    expect(decideCamera(at(FRESH))).toEqual({ line: null, action: "none" });
    expect(decideCamera(at({ ...FRESH, viewer: { state: "none_yet", send_age_s: null } }))).toEqual({ line: null, action: "none" });
  });
});

describe("the helpers", () => {
  it("the retry back-off is 1 s doubling to 10 s", () => {
    const seq = [1000];
    let ms = 1000;
    for (let i = 0; i < 5; i++) seq.push(ms = nextRetry(ms));
    expect(seq).toEqual([1000, 2000, 4000, 8000, 10_000, 10_000]);
  });

  it("parses the gateway's status and nothing else", () => {
    expect(parseCameraStatus({ state: "streaming", frame_age_s: 0.2, viewer: { state: "active", send_age_s: 0.1 }, viewers: 1 }))
      .toEqual({ state: "streaming", frame_age_s: 0.2, viewer: { state: "active", send_age_s: 0.1 } });
    expect(parseCameraStatus({ state: "off", error: "Camera is off" })).toEqual({ state: "off", frame_age_s: null });
    expect(parseCameraStatus({ state: "bogus" })).toBeNull();
    expect(parseCameraStatus("streaming")).toBeNull();
    expect(parseCameraStatus({ state: "streaming", frame_age_s: "1", viewer: { state: "x" } }))
      .toEqual({ state: "streaming", frame_age_s: null });
  });

  it("two pages with the same counter get different open ids", () => {
    let n = 0;
    const a = pageNonce(b => b.fill(1)), b2 = pageNonce(b => b.fill(2));
    expect(a).toMatch(/^[0-9a-f]{16}$/);
    expect(`${a}-${++n}`).not.toBe(`${b2}-${n}`);
  });
});
