// The camera picture's state (CAM, plan v2 §5 + v3 §3, Codex R546–R550):
// what the PiP shows over its feed and what it does — pure, so the
// precedence is one table (cameraView.test.ts).
//
// Each open of the stream is ONE request with its own id (`openId` = the
// page's nonce + an open counter) and a local state: `opening` (no `load`
// of THIS request yet), `showing`, `error` / `retrying`, `ended`. The
// gateway's `/camera/status?viewer=<openId>` adds the source's state and
// this open's own: `none_yet` (booked, nothing sent), `active` (the age of
// its last COMPLETED send), `gone` (unknown, never booked or ended).
//
// The ONE placeholder line, highest first:
//   1. a final source state (off, not configured, OpenCV missing, stuck) —
//      the request ends, nothing retries it;
//   2. this request lost (error / retrying);
//   3. the status unknown (failed, or older than STATUS_FRESH_MS);
//   4. the source not streaming, or its newest frame older than 3 s;
//   5. opening: the cover stays; past OPENING_MS with a fresh source the
//      request is opened again (a fresh openId);
//   6. showing: `gone` (the server ended this request — the browsers keep
//      the last picture and report no error, Codex R548) or a last send
//      older than 3 s with a fresh source → cover and open again;
//   7. otherwise no cover.
// The promise is "the server delivered to this open recently", never "the
// operator sees it" (v3 §3).

export type SourceState = "off" | "unconfigured" | "needs_opencv" | "stuck" | "idle" | "connecting"
  | "streaming" | "reconnecting";
export type ViewerState = "none_yet" | "active" | "gone";
export type LocalState = "opening" | "showing" | "error" | "retrying" | "ended";

export interface CameraStatus {
  state: SourceState;
  frame_age_s: number | null;
  viewer?: { state: ViewerState; send_age_s: number | null };
}

export const POLL_MS = 2000;
export const POLL_TIMEOUT_MS = 1500;
export const STATUS_FRESH_MS = 5000;
export const OPENING_MS = 3000;
export const STALE_S = 3;
export const RETRY_START_MS = 1000;
export const RETRY_MAX_MS = 10_000;

export const CAMERA_LINES = {
  off: "Camera off",
  unconfigured: "No camera configured",
  needs_opencv: "Camera needs OpenCV",
  stuck: "Camera source stuck — restart LinuxCNC",
  lost: "Camera stream lost — retrying",
  unknown: "Camera status unknown",
  reconnecting: "Camera not answering — reconnecting",
  opening: "Camera connecting",
} as const;

const FINAL: Partial<Record<SourceState, string>> = {
  off: CAMERA_LINES.off,
  unconfigured: CAMERA_LINES.unconfigured,
  needs_opencv: CAMERA_LINES.needs_opencv,
  stuck: CAMERA_LINES.stuck,
};

export interface CameraInput {
  local: LocalState;
  /** when this request started (ms, the same clock as `now`) */
  openedAt: number;
  now: number;
  /** the last status answer for THIS open, or null (none, failed) */
  status: CameraStatus | null;
  statusAt: number | null;
}

export type CameraAction = "none" | "end" | "reopen";

export interface CameraDecision {
  line: string | null;
  action: CameraAction;
}

/** A fresh source: streaming, its newest frame at most STALE_S old. */
export function sourceFresh(s: CameraStatus): boolean {
  return s.state === "streaming" && typeof s.frame_age_s === "number" && s.frame_age_s <= STALE_S;
}

/** The status answer counts only while fresh; a failed poll is none. */
export function knownStatus(i: Pick<CameraInput, "status" | "statusAt" | "now">): CameraStatus | null {
  if (i.status === null || i.statusAt === null) return null;
  return i.now - i.statusAt <= STATUS_FRESH_MS ? i.status : null;
}

export function decideCamera(i: CameraInput): CameraDecision {
  if (i.local === "ended") {
    const s = knownStatus(i);
    const final = s ? FINAL[s.state] : undefined;
    return { line: final ?? null, action: "none" };
  }
  const s = knownStatus(i);
  const final = s ? FINAL[s.state] : undefined;
  if (final) return { line: final, action: "end" };
  if (i.local === "error" || i.local === "retrying") return { line: CAMERA_LINES.lost, action: "none" };
  if (!s) return { line: CAMERA_LINES.unknown, action: "none" };
  // idle while this request opens: its booking has not landed yet (a cold start)
  if (s.state === "idle" && i.local === "opening") return { line: CAMERA_LINES.opening, action: "none" };
  if (!sourceFresh(s)) return { line: CAMERA_LINES.reconnecting, action: "none" };
  if (i.local === "opening") {
    return { line: CAMERA_LINES.opening, action: i.now - i.openedAt > OPENING_MS ? "reopen" : "none" };
  }
  // showing: what the server knows of THIS open (no viewer part: the
  // answer was for another open — no claim either way until this one's)
  const v = s.viewer;
  if (!v) return { line: null, action: "none" };
  if (v.state === "gone") return { line: CAMERA_LINES.lost, action: "reopen" };
  if (v.state === "active" && (v.send_age_s === null || v.send_age_s > STALE_S)) {
    return { line: CAMERA_LINES.lost, action: "reopen" };
  }
  return { line: null, action: "none" };
}

/** The next retry delay after `ms` (1 s doubling to 10 s). */
export function nextRetry(ms: number): number {
  return Math.min(RETRY_MAX_MS, ms * 2);
}

/** A status body from the gateway (200, or the 403 of a camera switched
 *  off), else null — anything else is no status. */
export function parseCameraStatus(raw: unknown): CameraStatus | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const states: SourceState[] = ["off", "unconfigured", "needs_opencv", "stuck", "idle", "connecting",
    "streaming", "reconnecting"];
  if (typeof r.state !== "string" || !states.includes(r.state as SourceState)) return null;
  const age = typeof r.frame_age_s === "number" && Number.isFinite(r.frame_age_s) ? r.frame_age_s : null;
  const out: CameraStatus = { state: r.state as SourceState, frame_age_s: age };
  const v = r.viewer as Record<string, unknown> | undefined;
  if (v && typeof v === "object" && (v.state === "none_yet" || v.state === "active" || v.state === "gone")) {
    const sa = typeof v.send_age_s === "number" && Number.isFinite(v.send_age_s) ? v.send_age_s : null;
    out.viewer = { state: v.state, send_age_s: sa };
  }
  return out;
}

/** The page's nonce: 8 random bytes as hex — crypto.getRandomValues works
 *  on LAN HTTP too (randomUUID does not: an insecure context). */
export function pageNonce(random: (b: Uint8Array) => void = b => crypto.getRandomValues(b)): string {
  const b = new Uint8Array(8);
  random(b);
  return Array.from(b, x => x.toString(16).padStart(2, "0")).join("");
}
