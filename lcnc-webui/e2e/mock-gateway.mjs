// Minimal headless gateway for E2E (issue #26; scripted frames added in A0.3).
//
// Serves the built frontend AND a /ws that pushes an "armed + ready" machine
// state, answering every hello/heartbeat so the connection stays up and armed
// stays set. This lets Playwright verify the connected -> armed ->
// controls-enabled path in a real browser without a real LinuxCNC. (The
// disconnected path is covered by smoke.spec.ts; the per-class armed/busy
// overlay logic by permissions.test.ts.)
//
// A0.3 (frontend split program): the state is now MUTABLE and a second WS
// endpoint at /ctl lets the SPEC script frames mid-test — status_delta,
// halshow_snapshot/update, pong all get end-to-end delivery assertions in
// frames.spec.ts. Rationale: the backend M4 regression proved a green gate
// that never asserts frame DELIVERY is blind to a dead dispatch path; these
// specs pin every frame-type → rendered-DOM pipeline BEFORE the lcncWs split.
//
// A real server is used rather than page.routeWebSocket because the app owns its
// socket inside a Web Worker, which routeWebSocket intercepts only unreliably.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { appendFileSync, existsSync, readFileSync } from "node:fs";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { WebSocketServer } from "ws";
import { encode as msgpackEncode } from "@msgpack/msgpack";
import { createHash } from "node:crypto";

/** The table every tool read names (P4-2): the gateway's canonical path and bound instance. */
const MOCK_TOOL_TABLE = { path: "/mock/linuxcnc/tool.tbl", instance: "mock:1" };
/** … and what the read is of beside it (TF-2): the configuration and the gateway's Link. */
const MOCK_TOOL_OWNER = { ini: "/mock/linuxcnc/mock.ini", link: "mock.1" };
/** What every table read names beside its rows: LinuxCNC holds them as read, the file may be loaded. */
// the library's revision follows its content, as the gateway's does (a constant
// one would be the same library to the page's form cache, P6-c)
const libraryRev = (tools) => createHash("sha256").update(JSON.stringify(tools ?? null)).digest("hex");
const toolRead = (tools) => ({ table: MOCK_TOOL_TABLE, owner: MOCK_TOOL_OWNER, rev: { table: "0".repeat(64), library: libraryRev(tools) },
                               proof: completeProof(tools), unread: [], edit_refusal: null,
                               load_refusal: Array.isArray(tools) && tools.length ? null : "No tools in the file — restore it" });
/** tool_table_preview's comparison of a table LinuxCNC holds as the file: nothing to change, a complete basis. */
const MOCK_TOOL_PREVIEW = { ok: true, refusal: null, basis: "complete", saved_at: 1_700_000_000, spindle: 0, removal_refusal: null,
  removed: [], changed: [], added: [], base: { ...MOCK_TOOL_TABLE, ...MOCK_TOOL_OWNER, rev: "0".repeat(64), memory: "1".repeat(64) } };
/** get_tool_table's proof for rows LinuxCNC holds as read (tool_proof.compare): complete. */
const completeProof = (tools) => ({ state: "complete", proven: Array.isArray(tools) ? tools.map(t => t.T) : [],
                                    differs: [], missing: [], extra: [], duplicates: [], why: null, attempts: 1 });

/** have_library (P6-c, the gateway's _read_tool_files): a scripted reply that
 *  names its library's revision (`library: {rev}`) is answered like the
 *  gateway's — the form payload left out, by name, for a caller that holds it.
 *  A reply that scripts its own `library.state` goes out as it is. */
const FORM_PAYLOAD = ["native_mesh", "native_profile", "profile", "shaft_segments", "holder_segments", "source_metadata"];
const withLibrary = (reply, msg) => {
  const rev = reply?.library?.rev;
  if (!rev || reply.library.state) return reply;
  const same = msg.have_library === rev;
  return { ...reply, rev: { table: reply.rev?.table ?? "0".repeat(64), library: rev }, library: { state: same ? "same" : "full", rev },
           tools: same ? reply.tools.map(t => Object.fromEntries(Object.entries(t).filter(([k]) => !FORM_PAYLOAD.includes(k)))) : reply.tools };
};

const DIST = fileURLToPath(new URL("../dist/", import.meta.url));
const PORT = Number(process.env.MOCK_PORT) || 4174;

// The replay log (test strategy step 5 — Codex R251 TS248-04 Rest B, R265–
// R269 FI265-02): one JSONL file per mock instance, set by the worker
// fixture (MOCK_REPLAY). It holds every frame an app connection sends — at
// receipt, BEFORE any handling, uncapped, non-JSON too — under the
// connection it came on, each connection with the ORIGIN it was bound to at
// its upgrade: the `e2e_origin` cookie the fixture sets per test attempt
// (run, test id, project, retry) or a named infrastructure origin
// (`x-e2e-origin`, the baseline's fresh client). A later frame on an old
// connection keeps that connection's origin. Every HTTP request is a line
// with its origin, method, path (never the query: the beacon carries the
// token) and status; every /ctl op a line of its own, never product
// traffic. A head line at the start, an end line at the exit — a file
// without its end is incomplete. `reset` and `clearCmds` never touch it.
const REPLAY = process.env.MOCK_REPLAY || null;
let replayConn = 0;
function replay(rec) {
  if (REPLAY) appendFileSync(REPLAY, JSON.stringify({ t: Date.now(), ...rec }) + "\n");
}
/** The origin a request carries: the infrastructure header, the cookie, or null. */
function originOf(req) {
  const infra = req.headers["x-e2e-origin"];
  if (typeof infra === "string" && infra) return { infra };
  const raw = (req.headers.cookie || "").split(/;\s*/).find(c => c.startsWith("e2e_origin="));
  if (!raw) return null;
  try {
    return JSON.parse(decodeURIComponent(raw.slice("e2e_origin=".length)));
  } catch {
    return { invalid: raw.slice(0, 200) };
  }
}

const MIME = {
  ".html": "text/html", ".js": "text/javascript", ".css": "text/css",
  ".json": "application/json", ".svg": "image/svg+xml", ".ico": "image/x-icon",
  ".woff2": "font/woff2", ".png": "image/png", ".wasm": "application/wasm",
};

// A toolpath preview (viewer.spec.ts, A2). previewWorker fetches
// GET /preview, msgpack-decodes it, and ThreeViewer.applyGcode builds feed /
// rapid / highlight geometries from it — the per-program geometry whose
// disposal-on-rebuild the leak probe checks. The feed is a zigzag over the
// mock machine's 100 mm box (the camera frames that box, and a chunk the
// frustum culls is never uploaded, so it must all be in view) in 12.5 mm
// segments: the controller bins a flat program into an 8 × 8 spatial grid
// (lineChunks.chunkGrid, 64 cells), so every cell holds segments and the
// drawn path is 64 CHUNKS — the probe then covers the chunked-draw
// disposal path (2026-09-12), not a single line. Every vertex is a real
// corner (1 mm alternation, far above the coarsest LOD tolerance of
// ~0.07 mm): a collinear row would decimate to one chord per row at the
// level the framed view draws, leaving most cells empty there — and a
// chunk with nothing to draw at the drawn level is never uploaded.
function zigzag() {
  const feed = [], feed_lines = [];
  for (let r = 0; r < 64; r++) {
    const y = (r * 100) / 63;
    for (let c = 0; c <= 8; c++) {
      const x = (r % 2 === 0 ? c : 8 - c) * 12.5;
      feed.push([x, y + (c % 2), 0]);
      feed_lines.push(feed.length);
    }
  }
  return { feed, feed_lines };
}
const PREVIEW = msgpackEncode({
  file: "/leak.ngc",
  ...zigzag(),
  rapid: [[0, 0, 5], [0, 0, 0]],
  // The parse worker's program statistics (gcode_parse_worker.py): the
  // Program panel offers its Stats dialog only when a payload carries them.
  stats: {
    feedMoves: 64, rapidMoves: 1, linearMoves: 64, arcMoves: 0,
    feedDist: 1280, rapidDist: 5, linearDist: 1280, arcDist: 0,
    feedTime: 768, rapidTime: 1, totalTime: 769,
    feedRates: [100], toolChanges: 0, toolsUsed: [], unit: "mm", fileSize: 2048,
  },
});

// replay step 5b (R268 Rest B): a route's path parameter is logged as its
// template unless enumerated — a settings section the inventory names stays,
// anything else is /settings/{section} (the ONE parameter route of the gateway)
const SECTIONS = new Set(JSON.parse(readFileSync(new URL("../../scripts/inventory/atoms.py.json", import.meta.url), "utf8"))
  .adapters.sections.atoms.map(a => a.id.slice("section:".length)));
// The boundary of the parameter is decided on the RAW path, before decoding:
// an encoded slash (%2F) is part of the value, never a second segment (Codex
// R393 VM-I32) — one raw segment after /settings/ is the parameter
const loggedPath = (raw, decoded) => {
  const m = /^\/settings\/([^/]+)$/.exec(raw);
  if (!m) return decoded;
  let section;
  try { section = decodeURIComponent(m[1]); } catch { section = null; }
  return section !== null && SECTIONS.has(section) ? decoded : "/settings/{section}";
};


// ── The camera (CAM, plan v1–v3): /camera/stream and /camera/status ──────
// A tiny multipart generator with a decodable 16×16 JPEG (the browsers must
// render it) and a connection LEDGER: one entry per stream request, keyed by
// its own number — a late close of an earlier test's request lands in an
// entry `reset` already dropped. Per-viewer control (hold one viewer's
// frames, end its stream after N frames) and per-route hang switches keep
// the faults apart (plan v2 §5.4). The status is the gateway's shape:
// {configured, state, viewers, frame_age_s, reader, fps_cap, viewer:
// {state: none_yet|active|gone, send_age_s}} — 403 with state "off".
const CAMERA_JPEG = Buffer.from("/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABALDA4MChAODQ4SERATGCgaGBYWGDEjJR0oOjM9PDkzODdASFxOQERXRTc4UG1RV19iZ2hnPk1xeXBkeFxlZ2P/2wBDARESEhgVGC8aGi9jQjhCY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2P/wAARCAAQABADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwBaKKK8c9g//9k=", "base64");
const CAMERA_PRISTINE = { state: "streaming", frame_age_s: 0.1, interval: 125 };
let camera = { ...CAMERA_PRISTINE };
let cameraHang = { status: false, stream: false };
/** what the NEXT stream request(s) get: {endAfter, refuse}; one-shot each */
let cameraNext = [];
/** the next status answer(s): {hold, body} (held: never answered, only the
 *  page's own abort ends it), one-shot each */
let cameraStatusNext = [];
let camN = 0;
let camLedger = [];
let camStatusLog = [];
const camHeld = new Set();
const VIEWER_RE = /^[A-Za-z0-9._-]{1,80}$/;
function cameraViewerState(viewer) {
  const e = viewer ? [...camLedger].reverse().find(x => x.viewer === viewer) : null;
  if (!e || e.ended_at !== null || e.status !== 200) return { state: "gone", send_age_s: null };
  if (e.last_sent === null) return { state: "none_yet", send_age_s: null };
  return { state: "active", send_age_s: Math.round(performance.now() - e.last_sent) / 1000 };
}
function cameraStatusBody(viewer) {
  return { configured: camera.state !== "unconfigured", state: camera.state, viewers: camLedger.filter(e => e.ended_at === null && e.status === 200).length,
           frame_age_s: camera.state === "streaming" ? camera.frame_age_s : null, reader: "mjpeg", fps_cap: 10,
           ...(viewer !== null ? { viewer: cameraViewerState(viewer) } : {}) };
}
function cameraRoute(req, res, path) {
  const q = new URL(req.url, "http://mock").searchParams;
  const viewer = q.get("viewer");
  if (path === "/camera/status") {
    res.e2eServed = "handler";
    camStatusLog.push({ viewer, at: performance.now() });
    if (cameraHang.status) { camHeld.add(res); res.on("close", () => camHeld.delete(res)); return true; }
    const next = cameraStatusNext.shift();
    const answer = () => {
      if (res.destroyed) return;
      const body = next?.body ?? cameraStatusBody(viewer);
      res.writeHead(body.state === "off" ? 403 : 200, { "content-type": "application/json", "cache-control": "no-store" });
      res.end(JSON.stringify(body));
    };
    if (next?.hold) { camHeld.add(res); res.on("close", () => camHeld.delete(res)); }
    else answer();
    return true;
  }
  // /camera/stream
  res.e2eServed = "handler";
  const next = cameraNext.shift() ?? {};
  const entry = { n: ++camN, viewer, opened_at: performance.now(), ended_at: null, sent: 0, last_sent: null, hold: false,
                  end_after: next.endAfter ?? null, status: 200 };
  camLedger.push(entry);
  const refuse = (code, error) => {
    entry.status = code;
    entry.ended_at = performance.now();
    res.writeHead(code, { "content-type": "application/json" });
    res.end(JSON.stringify({ error }));
    return true;
  };
  if (viewer !== null && !VIEWER_RE.test(viewer)) return refuse(400, "Invalid viewer");
  if (next.refuse) return refuse(next.refuse, "refused by the spec");
  if (camera.state === "off") return refuse(403, "Camera is off — Settings › Features");
  if (camera.state === "unconfigured") return refuse(503, "No camera configured");
  if (camera.state === "needs_opencv") return refuse(503, "Camera needs OpenCV");
  if (viewer !== null && camLedger.some(e => e !== entry && e.viewer === viewer && e.ended_at === null && e.status === 200))
    return refuse(409, "Viewer already open");
  entry.res = res;
  res.on("close", () => { if (entry.ended_at === null) entry.ended_at = performance.now(); clearInterval(entry.timer); });
  if (cameraHang.stream) return true;
  res.writeHead(200, { "content-type": "multipart/x-mixed-replace; boundary=frame", "cache-control": "no-store" });
  const frame = () => {
    if (res.destroyed || entry.ended_at !== null || entry.hold || camera.state !== "streaming") return;
    res.write(Buffer.concat([Buffer.from(`--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${CAMERA_JPEG.length}\r\n\r\n`),
                             CAMERA_JPEG, Buffer.from("\r\n")]));
    entry.sent++;
    entry.last_sent = performance.now();
    if (entry.end_after !== null && entry.sent >= entry.end_after) {
      entry.ended_at = performance.now();
      clearInterval(entry.timer);
      res.end();
    }
  };
  frame();
  entry.timer = setInterval(frame, camera.interval);
  return true;
}
function cameraReset() {
  for (const e of camLedger) {
    clearInterval(e.timer);
    if (e.ended_at === null) e.ended_at = performance.now();
    e.res?.destroy();
  }
  for (const r of camHeld) r.destroy();
  camHeld.clear();
  camLedger = [];
  camStatusLog = [];
  camera = { ...CAMERA_PRISTINE };
  cameraHang = { status: false, stream: false };
  cameraNext = [];
  cameraStatusNext = [];
}
const cameraLedgerView = () => camLedger.map(e => Object.fromEntries(Object.entries(e).filter(([k]) => k !== "res" && k !== "timer")));

const server = createServer(async (req, res) => {
  const rawPath = (req.url || "/").split("?")[0];
  const path = decodeURIComponent(rawPath);
  if (REPLAY) {
    const origin = originOf(req), reqId = req.headers["x-e2e-req"] ?? null;
    // a page's unload beacon carries its mark in the query (e2e/test.ts
    // unloadInContext, Codex R386 VM-I25): the receipt is matched by it
    const query = (req.url || "").includes("?") ? new URLSearchParams((req.url || "").split("?").slice(1).join("?")) : null;
    const beacon = query?.get("e2e_beacon") ?? null;
    // replay step 5b (R389 D2): how the mock answered (`served`: its own
    // handler, a static file, the SPA FALLBACK — index.html for any path,
    // never a served API route —, or 403 / 404), the query's key NAMES (never
    // a value), and a request that ended without its answer (`closed`)
    const qkeys = query ? [...new Set(query.keys())].sort() : [];
    res.on("finish", () => replay({ kind: "http", method: req.method, path: loggedPath(rawPath, path), qkeys, origin, req_id: reqId, status: res.statusCode,
                                    served: res.e2eServed ?? null, ...(beacon !== null ? { beacon } : {}) }));
    // a contact closed before its answer keeps the mark it was read with: the
    // replay decides a marked contact by its mark alone (Codex R716 MT-I175)
    res.on("close", () => {
      if (!res.writableFinished)
        replay({ kind: "http", method: req.method, path: loggedPath(rawPath, path), qkeys, origin, req_id: reqId, status: null, served: null, closed: true,
                 ...(beacon !== null ? { beacon } : {}) });
    });
  }
  // replay step 5b's counter-cases (e2e/http-paths.spec.ts): a real server
  // redirect and its target — test-only paths no gateway route has
  if (path === "/__e2e/redirect") {
    res.e2eServed = "handler";
    res.writeHead(302, { location: "/__e2e/target" });
    res.end();
    return;
  }
  if (path.startsWith("/__e2e/headers")) {
    // the request's headers as they arrived (R394: a spec's own headers replace the request's)
    res.e2eServed = "handler";
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify(req.headers));
    return;
  }
  if (path === "/__e2e/target") {
    res.e2eServed = "handler";
    res.writeHead(200, { "content-type": "text/plain" });
    res.end("target");
    return;
  }
  if (path === "/macros") {
    res.e2eServed = "handler";
    // Package 5: the macro folder of a configuration without one (specs that
    // need files serve their own folder through page.route)
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ok: true, dir: null, problems: ["No macro folder — set [DISPLAY] WEBUI_MACRO_DIR"], macros: [] }));
    return;
  }
  if (path === "/settings") {
    res.e2eServed = "handler";
    // the page's first settings (main.ts): this device's view — the stored
    // blob with the simulation ON unless a spec set it (the fixture default)
    res.writeHead(200, { "content-type": "application/json" });
    const v = withDevice({ settings: settingsStore });
    // the gateway's read names the profile only: an unsaved device has none (M8)
    res.end(JSON.stringify({ ok: true, settings: v.settings, revs: v.revs,
                             device: unsaved() ? { id: null, name: "" } : v.device }));
    return;
  }
  if (req.method === "POST" && path.startsWith("/settings/") && strictSection(path.slice(10))) {
    await settingsPost(req, res, path.slice(10));
    return;
  }
  if (path === "/devices") {
    res.e2eServed = "handler";
    // Settings › Devices (settings split): this device and what a spec set
    res.writeHead(200, { "content-type": "application/json" });
    // an unsaved device has no row (M8): the page shows its own from settings_init
    res.end(JSON.stringify({ ok: true, devices: [...(unsaved() ? [] : [{ ...MOCK_DEVICE_ROW, name: MOCK_DEVICE.name }]),
                                                 ...devicesList] }));
    return;
  }
  if (path === "/camera/stream" || path === "/camera/status") {
    cameraRoute(req, res, path);
    return;
  }
  if (path === "/preview") {
    res.e2eServed = "handler";
    // the gateway's answer names its pair (P2b-F1-1 V4): the mock serves the
    // asked one — its publication's identity was fixed when the spec's load
    // announced it (programFixture.ts)
    const q = new URL(req.url, "http://mock").searchParams;
    res.writeHead(200, { "content-type": "application/octet-stream",
                         "x-preview-version": q.get("v") ?? "", "x-preview-program": q.get("p") ?? "" });
    res.end(Buffer.from(PREVIEW));
    return;
  }
  const rel = path === "/" ? "index.html" : path.replace(/^\/+/, "");
  const file = normalize(join(DIST, rel));
  const send = async (f, code = 200) => {
    const buf = await readFile(f);
    res.writeHead(code, { "content-type": MIME[extname(f)] || "application/octet-stream" });
    res.end(buf);
  };
  if (!file.startsWith(DIST)) { res.e2eServed = "403"; res.writeHead(403); res.end(); return; }
  try {
    res.e2eServed = "static";
    await send(file);
  } catch {
    res.e2eServed = "fallback";
    try { await send(join(DIST, "index.html")); } catch { res.e2eServed = "404"; res.writeHead(404); res.end(); } // SPA fallback
  }
});

// Mutable machine state. /ctl "status_delta" folds changes in here too, so
// the 1 Hz heartbeat-triggered full status replies stay consistent with what
// a delta announced (no flicker back to stale values between frames).
const state = {
  type: "status",
  armed: true, // lcncWs.ts: any frame with `armed` sets the client's armed state
  // P5: the gateway's active calibration record, no candidate, nothing booked.
  // The real gateway sends them on a connection's first frame and on every
  // change; every full status here carries them (a spec sets its own through
  // `envelope`).
  probe_calibration: { value: 0, unit: "mm", state: "active", rev: 1, at: null,
                       machine: { outcome: "saved_not_written", at: null, why: null } },
  cal_candidate: null,
  probe_booking: { version: 0, keys: {} },
  data: {
    estop: false, enabled: true, emc_enable_in: true, homed: true,
    is_estop: false, is_enabled: true,  // backend-merged truth (review #5)
    interp_state: 1, paused: false, eoffset_enabled: false, tilt_refusal: null, table_turned: false,
    work_pos: [12.345, 1.0, -5.5],      // frames.spec asserts the rendered DRO
    // Home / Unhome per axis (package 3a F-HOME.S2b): the gateway names each
    // axis' joint and why Home / Unhome is closed — open here, joint = index
    home_axes: [{ letter: "X", joint: 0, home: null, unhome: null }, { letter: "Y", joint: 1, home: null, unhome: null },
                { letter: "Z", joint: 2, home: null, unhome: null }],
    // SL (plan SL v1–v5): no soft-limit state ([]; null would be UNKNOWN and
    // close every homed jog) and no move-off record
    limit_state: [],
    move_off: null,
    permissions: {
      // every class the gateway ships (button gates BG-15: a missing class
      // is closed — the client no longer reads run / machineFrame / goZero
      // from ready); planeFrame, g30Capture and the M6 confirmation closed
      idle: true, jog: true, override: true, ready: true, run: true, machineFrame: true, probeCycle: true, toolMeasure: true,
      goZero: true, planeFrame: false, g30Capture: false, pause: false,
      resume: false, step: true, abort: true, spindleStop: true, toolChangeConfirm: false, compAnswer: false,
      probe: true, zero: true,
      touchoff: true, touchoffRotary: true, twpCapture: true,
      twpDefine: true, twpOrient: true, planeProbeCycle: true, planeResultCommit: true,
      surfaceComp: true, surfaceScan: true, safety: true, setup: true, sourceWrite: true, toolTableWrite: true,
      // button gates D: load, the task mode per target, the G30 read / save,
      // the manual spindle, the recovery (no trip: arming and Reset open)
      programLoad: true, modeManual: true, modeCoord: true, parameterRead: true, g30Write: true,
      spindleManual: true, armEnable: true, estopReset: true,
      armed: true, always: true,
    },
  },
};

// Pristine snapshot for `op: "reset"`. Captured once at startup, BEFORE any
// spec can mutate `state`, so a reset restores everything rather than the few
// fields someone remembered to list — a top-level key a test ADDED (tool_meta)
// included (Codex R263 PM263-01).
const PRISTINE = structuredClone(state);

// App derives its axis list from viewer_init (gateway computes it from
// axis_mask), so the DRO/SetupStrip render no axis rows without this frame.
const VIEWER_INIT = {
  type: "viewer_init",
  data: {
    units: "mm",
    stl_base_url: "/machine/",
    parts: [],
    kinematics: [],
    axes: ["X", "Y", "Z"],
    machine_bounds: { origin: [0, 0, 0], size: [100, 100, 100] },
    // the configured joints and the declared unit (the run start guard,
    // plan run-playhead B rule 2); `setAxes` re-derives them
    joints: 3, joint_linear: [true, true, true], linear_unit: "mm",
    // the LinuxCNC run: a page keeps its preselections as long as it stays
    lcnc_run: "4242:100",
  },
};

const PRISTINE_INIT = structuredClone(VIEWER_INIT);   // setKins writes into it before the first reset
let activeViewerInit = VIEWER_INIT;

// viewer.spec.ts forces in-session scene rebuilds: ThreeViewer dedups
// viewer_init by content, so a monotonic _rev busts the dedup and drives a
// real buildFromInit (clearScene + rebuild) without a page reload. A
// monotonic gcode version drives applyGcode (new toolpath geometry).
let _initRev = 0;
let _gcodeVer = 0;
// Axis set installed by `setAxes` — every later viewer_init re-ship
// (setKins, rebuildInit) must carry it, or the six-axis strip collapses
// back to XYZ mid-spec.
let _axes = null;
// An axis set's init fields: one joint per letter (trivkins), X Y Z U V W linear.
const axesInit = (axes) => ({ axes, joints: axes.length, joint_linear: axes.map(a => "XYZUVW".includes(a)) });
function initFrame() {
  _initRev++;
  activeViewerInit = { ...activeViewerInit, data: { ...activeViewerInit.data, ...(_axes ? axesInit(_axes) : {}), _rev: _initRev } };
  return activeViewerInit;
}

const HALSHOW_SNAPSHOT = {
  type: "halshow_snapshot",
  pins: [
    { comp: "mock", type: "bit", dir: "OUT", value: "TRUE", name: "mock.heartbeat-ok", signal: "hb-ok", arrow: "=>" },
    { comp: "mock", type: "s32", dir: "OUT", value: "0", name: "mock.counter" },
  ],
  signals: [],
  params: [],
};

// Two WS endpoints on one HTTP server: route upgrades manually (noServer) —
// attaching two path'd WebSocketServers to the same server is unreliable.
const wss = new WebSocketServer({ noServer: true });     // app traffic
const ctlWss = new WebSocketServer({ noServer: true });  // spec control channel

server.on("upgrade", (req, socket, head) => {
  const path = (req.url || "").split("?")[0];
  const target = path === "/ws" ? wss : path === "/ctl" ? ctlWss : null;
  if (!target) { socket.destroy(); return; }
  target.handleUpgrade(req, socket, head, (ws) => target.emit("connection", ws, req));
});

// The gateway's per-connection status rules (plan checks v2 §2 / v3 §2,
// Codex R514 MT514-02, R516 rest B): a HIDDEN connection gets no status (the
// storm guard) — every other frame, settings_changed included, still goes —
// and every status names the visibility epoch its connection told with
// `tab_visibility` (`vis_epoch`; null before it did). A ctl status may name
// its own: `__visEpoch` a number, or "stale" (the connection's epoch − 1 — a
// recording from before the show).
const isStatusFrame = (f) => !!f && (f.type === "status" || f.type === "status_delta");
// The gateway's delta baseline is per connection and moves only with what it
// SENT: the first status after a hidden spell carries every change the tab
// missed — here the whole state (a delta of the mock's broadcast would rebase
// onto what the tab last saw and lose them).
function sendTo(ws, frame, tick = false) {
  if (ws.readyState !== 1) return;
  if (!isStatusFrame(frame)) { ws.send(JSON.stringify(frame)); return; }
  if (!tick) { errorStands = false; rawLevels = {}; }   // an ordinary status ends both
  if (withholdStatus) return;   // the control op withholds every status (central Abort specs)
  if (ws.visHidden) { ws.missedStatus = true; return; }
  const { __visEpoch: own, ...f } = frame;
  const epoch = own === "stale" ? (ws.visEpoch ?? 0) - 1 : own !== undefined ? own : (ws.visEpoch ?? null);
  const whole = ws.missedStatus && f.type === "status_delta" ? { ...f, type: "status", data: state.data } : f;
  ws.missedStatus = false;
  // the number of this status: a leased jog names the one its page shows (S4b)
  const sent = { ...whole, vis_epoch: epoch, trip_basis: { gen: (ws.statusNumber = (ws.statusNumber ?? 0) + 1), ...whole.trip_basis } };
  ws.send(JSON.stringify(sent));
  return sent.trip_basis.gen;
}
// A status_error stands until the next status a spec (or an echo) sends: the
// gateway sends no status while LinuxCNC does not answer.
let errorStands = false;
function broadcast(frame) {
  if (frame?.type === "status_error") errorStands = true;
  const publications = [];
  for (const client of wss.clients) {
    const gen = sendTo(client, frame);
    if (gen !== undefined && client.session !== undefined) publications.push({ session: client.session, gen });
  }
  return publications;
}
// The gateway's idle cadence: a status every 200 ms, changed or not — the page
// judges a status by its age (status truth S2: 2 s, 1 s under a jog), and the
// heartbeat's echo alone came once a second. An EMPTY delta: it carries no
// value a spec could take for its own (`quiet` keeps the full echoes out).
// Only to a page (it said hello), and `withholdStatus` holds it back. What a
// spec sent beside the data with a `raw` status (a trip, a stale reader, a
// re-parse) is a LEVEL, as in the gateway: it rides every tick until the next
// ordinary status — an echo, a scripted delta — ends it.
let rawLevels = {};
// {op: "cadence", on: false}: no tick — the spec sends every status itself
let cadence = true;
const NOT_LEVELS = new Set(["type", "data", "vis_epoch", "__visEpoch", "errors", "timing"]);
setInterval(() => {
  if (errorStands || !cadence) return;
  for (const client of wss.clients)
    if (client.session !== undefined) sendTo(client, { ...withEnvelope({ type: "status_delta", armed: state.armed }), ...rawLevels, data: {} }, true);
}, 200).unref();

// While true, the mock stops echoing full status on incoming messages (initial
// connect frames, pong, and halshow snapshot still flow). frames.spec flips
// this around its status_delta assertion so the heartbeat-triggered FULL
// status replies can't mask a dead status_delta dispatch path — proven
// necessary adversarially: with echoes on, a killed delta case still passed
// because the next heartbeat reply delivered the folded value as full status.
let quiet = false;
// lifecycle.spec.ts (A1.6): record hellos so specs can assert the
// resume_armed contract; refuse mode keeps closing reconnects with 1001 so
// the shutdown banner has a stable window to assert against. lifecycle runs
// in its own SERIAL playwright project (dependencies) — these globals would
// otherwise interfere with parallel specs.
const hellos = [];
// each closed connection's session and the close code as the server received it
const closes = [];
// Commands the UI SENT, newest last (R-01: a spec asserts which frame the
// kinematics selector emits, and that a refused control emits nothing).
const cmds = [];
// The jog lease's renewals (P1b) and the heartbeats, with their arrival time
// (performance.now() ms): a reader frame each — never in `cmds` (10 Hz would
// push every command out of its 50) and never answered with a status (the
// gateway answers a renewal only for a dead lease). The lease spec reads them
// to tell the page's MAIN-thread renewals from the worker's heartbeats.
const renewals = [];
const beats = [];
let refuseWs = false;
// No machine status reaches an app connection (central Abort, plan v2 §5 —
// the page's "WAITING FOR MACHINE STATUS"): every status / status_delta
// frame is withheld — at connect, after a command, in a broadcast — until
// the op turns it off. Cleared by `reset`, reported by `snapshot`.
let withholdStatus = false;
// Correlated replies the UI WAITS for (request() in lcncWs): cmd -> reply
// fields, answered with the command's own req_id (toolsetter-setup.spec:
// tool_measure with mdi_set true / false / refused).
let replies = {};
// Envelope keys the real gateway sends with EVERY status frame (top level,
// beside `data`): run_basis, preview_origin (plan „Prüfung im Lauf“ 1a/1b).
// A key set once rides every frame after — full and delta — until a spec
// sets it null or resets; the client drops a key a frame lacks.
// F-G5X step 1: the real gateway sends `coord_basis` with every frame; the
// mock's pristine one confirms the shown publication's basis (its field
// present and null) — a spec sets another or null (R518 MT-I62: a missing
// entry is unknown and withholds Clear).
const COORD_CONFIRMED = { state: "confirmed", reason: null, path: "python", capability: "ok", delivery: "active",
                          findings: {}, open_rows: [], index_open: false, read: null, last: null, point: null,
                          publication: null };
// a complete scan's map, made just now under the mock's Z zero (surface map
// stage 1): the compensation may be switched on; a spec sets another or null
const SURFACE_MAP = { id: 4242, at: 1_700_000_000, points: 25, fixture: 1, zero_z: 0, z: [-0.1, 0.2],
                      corners: [[-1000, -1000], [1000, -1000], [1000, 1000], [-1000, 1000]], earlier: false };
const pristineEnvelope = () => ({ coord_basis: COORD_CONFIRMED, surface_map: SURFACE_MAP });
let envelope = pristineEnvelope();
// the identity of the latest announced publication (viewer_gcode_ready): the
// pristine verdict names it, as the gateway's does (R519 MT-I62) — a spec's
// own coord_basis names its own
let lastPub = null;
const withEnvelope = (frame) => ({ ...frame, ...envelope,
  ...(envelope.coord_basis === COORD_CONFIRMED ? { coord_basis: { ...COORD_CONFIRMED, publication_id: lastPub } } : {}) });
// The start question (start message, plans v2 + v3, Codex R502–R505): how the
// mock answers a start from idle — cycle_start, auto_step, auto_run. Unscripted
// it is the gateway's ordinary verified start: ok, its `attempt` echoed
// (auto_run the direct path's `auto: "written"`). {op: "startPolicy", policy}:
//   ask: {reason, why, verified, offers, version, at}  — a start WITHOUT a
//        consent of the connection's open ask is asked (the ask names the
//        start's own attempt, program and action, like the gateway's); the
//        matching consent (ask_id, an offered kind) starts it
//   delayMs: the reply comes that much later; silent: no reply at all
//   sequence: auto_run answers rfl "accepted" + a seq_id, and the rfl_status
//        phases follow (`sequenceStatus`: "before" sends one BEFORE the reply)
// An abort / estop voids every open ask (R505 S1) and tells its connection
// (`start_ask_voided`, S3). A start without `attempt` is an old client's: an
// ask becomes the reload words.
const START_CMDS = new Set(["cycle_start", "auto_step", "auto_run"]);
let startPolicy = null;
let startAskSeq = 0;
let rflSeq = 0;
const openAsks = new Map();   // ws -> {ask_id, attempt, offers}
const startAction = (cmd) => cmd === "auto_step" ? "step" : cmd === "auto_run" ? "rfl" : "start";
function answerStart(ws, cmd, msg) {
  const p = startPolicy ?? {};
  if (p.silent) return;
  const attempt = msg.attempt;
  let reply;
  const open = openAsks.get(ws);
  const consent = msg.consent && typeof msg.consent === "object" ? msg.consent : null;
  if (consent && open && consent.ask_id === open.ask_id && attempt === open.attempt && open.offers.includes(consent.kind)) {
    openAsks.delete(ws);
    reply = { ok: true };
  } else if (p.ask && attempt === undefined) {
    reply = { ok: false, error: "Reload the page to confirm this start" };
  } else if (p.ask) {
    const ask_id = ++startAskSeq;
    const offers = Array.isArray(p.ask.offers) ? p.ask.offers : ["unchecked"];
    openAsks.set(ws, { ask_id, attempt, offers });
    reply = { ok: false, error: "Check not finished — confirm the start",
              ask: { ask_id, attempt, program_id: msg.program_id ?? null,
                     version: p.ask.version ?? (cmd === "auto_run" ? msg.version ?? null : msg.check?.version ?? null),
                     verified: p.ask.verified ?? true, why: p.ask.why ?? null, reason: p.ask.reason ?? "check_running",
                     action: startAction(cmd), start_line: cmd === "auto_run" ? Number(msg.line ?? 0) : 0, offers,
                     at: p.ask.at ?? "entry", ask_restricted: false } };
  } else {
    reply = { ok: true };
  }
  if (reply.ok && cmd === "auto_run") {
    if (p.sequence) {
      const seq_id = ++rflSeq;
      reply = { ...reply, rfl: "accepted", seq_id };
      const rfl = (phase, ok = true) => broadcast(withEnvelope({ type: "status_delta", armed: state.armed, data: {},
        rfl_status: { phase, ok, ts: Date.now() + Math.random(), seq_id, attempt: attempt ?? null } }));
      if (p.sequenceStatus === "before") rfl("running");
      else setTimeout(() => rfl("running"), 50);
    } else reply = { ...reply, auto: "written" };
  }
  const frame = JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ...(attempt !== undefined ? { attempt } : {}), ...reply });
  if (p.delayMs) setTimeout(() => { try { ws.send(frame); } catch { /* closed */ } }, p.delayMs);
  else ws.send(frame);
}
function voidStartAsks(by) {
  for (const [ws, oa] of openAsks) {
    try { ws.send(JSON.stringify({ type: "start_ask_voided", ask_id: oa.ask_id, attempt: oa.attempt, by })); } catch { /* closed */ }
  }
  openAsks.clear();
}
// The gateway's settings store (button gates BG-19): a protected section
// acts on the page only once the SERVER holds it — the real gateway answers
// a save_settings and sends every client the full blob (settings_changed).
// The mock does the same with the blob a spec last sent (a raw
// settings_init / settings_changed) plus the page's saves. A spec that
// answers saves itself (the save-status ledger) turns it off: settingsEcho.
let settingsStore = {};
let settingsEcho = true;
// Device profiles (settings split, R335–R337): the mock's page is ONE bound
// device whose simulation is ON — the fixture default the timeline, Sim tab
// and collision specs run under. Every settings frame a spec sends carries
// this device, the section revisions and `simulation` unless it names its
// own (a NEW device's spec sends `simulation: {enabled: false}`).
const MOCK_DEVICE = { id: "dev-mock", name: "" };
const MOCK_DEVICE_ROW = { id: "dev-mock", created: null, last_seen: null, last_address: "127.0.0.1",
  simulation: true, simulation_rev: 0, online: true, tabs: 1, this: true };
let settingsRevs = {};
let devicesList = [];
// The gateway answers a hello with the connection's settings (settings_init,
// its device bound): every connection, a reconnect too. A spec of the state
// "no server settings yet" turns it off (settingsOnHello).
let settingsOnHello = true;
// M8 device list: the page's device is SAVED by default (camera.spec and the
// others rely on their device saves landing); `{op: "deviceMode", mode:
// "unsaved"}` makes it a browser the gateway knows from no profile — its
// settings frames say `unsaved` with the hello's address, the store is the
// TEMPLATE's view (simulation off unless a spec names it), a device-section
// save is refused, GET /settings names no profile and GET /devices has no
// row of it, until its own device_save binds it (every connection).
let deviceMode = "saved";
const MOCK_ADDRESS = "127.0.0.1";
const UNSAVED_DEVICE = { id: null, name: "", unsaved: true, address: MOCK_ADDRESS };
const DEVICE_SECTION_NAMES = ["display", "viewer", "panels", "camera", "macroBar", "simulation"];
const DEVICE_UNSAVED = "Save this device to adjust it";
const unsaved = () => deviceMode === "unsaved";
const withDevice = (frame) => ({
  ...frame,
  settings: { simulation: { enabled: !unsaved() }, ...(frame.settings ?? {}) },
  revs: frame.revs ?? { ...settingsRevs },
  device: frame.device ?? (unsaved() ? UNSAVED_DEVICE : MOCK_DEVICE),
});

/** A save by the store's rule (settings_store.STRICT_SECTIONS, package 5a): a
 *  section that acts only once it is held takes a save on EXACTLY its current
 *  revision — else stale, with what is stored. The look takes every save. */
const strictSection = (s) => !DEVICE_SECTION_NAMES.includes(s) || s === "simulation";
function storeSave(section, data, base) {
  const rev = settingsRevs[section] ?? 0;
  if (strictSection(section) && base !== rev)
    return { ok: false, stale: true, error: `${section} changed elsewhere — reloaded`, data: settingsStore[section] ?? null, rev };
  settingsStore = { ...settingsStore, [section]: data };
  settingsRevs[section] = rev + 1;
  return { ok: true, rev: rev + 1 };
}
/** POST /settings/{section} of a strict section: the page-hide save, whose
 *  answer the page reads (confirmedSaves.flushOnHide). */
async function settingsPost(req, res, section) {
  res.e2eServed = "handler";
  const parts = [];
  for await (const c of req) parts.push(c);
  const { data, base_rev } = JSON.parse(Buffer.concat(parts).toString("utf8"));
  const got = storeSave(section, data, base_rev);
  res.writeHead(got.ok ? 200 : 409, { "content-type": "application/json" });
  res.end(JSON.stringify(got));
  if (got.ok) broadcast(withDevice({ type: "settings_changed", settings: settingsStore }));
}

/** Apply / Discard / Reset on what the mock holds: why not, or null (done). */
function decideCalibration(cmd, msg) {
  const rec = envelope.probe_calibration ?? state.probe_calibration;
  const next = (value) => ({ ...rec, value, unit: "mm", state: "active", rev: (rec.rev ?? 0) + 1,
                             machine: { outcome: "taken", at: null, why: null } });
  if (cmd === "cal_reset") {
    envelope.probe_calibration = next(0);
    delete envelope.cal_candidate;
    return null;
  }
  const c = envelope.cal_candidate ?? state.cal_candidate;
  if (!c || c.run !== msg.run) return "No calibration result";
  if (c.state === "applied") return "Already applied";
  if (c.state === "discarded") return "Discarded meanwhile";
  if (c.state !== "pending") return `Not offered — ${c.why}`;
  if (cmd === "cal_apply") envelope.probe_calibration = next(c.value);
  envelope.cal_candidate = { ...c, state: cmd === "cal_apply" ? "applied" : "discarded" };
  return null;
}

// What a fresh app client receives on connect — also what `snapshot` reports.
const connectFrames = () => [withEnvelope(state), activeViewerInit];

wss.on("connection", (ws, req) => {
  ws.on("error", () => {}); // page teardown mid-write is routine in e2e
  const conn = ++replayConn;
  // the HTTP record's id where a browser routed the handshake (Firefox, replay 5b)
  replay({ kind: "open", conn, origin: originOf(req), req_id: req.headers["x-e2e-req"] ?? null });
  ws.on("close", (code) => { openAsks.delete(ws); closes.push({ session: ws.session ?? null, code }); replay({ kind: "close", conn }); });
  ws.visEpoch = null;    // not told yet: no status qualifies (plan checks v3 §2)
  ws.visHidden = false;
  ws.missedStatus = false;
  for (const frame of connectFrames()) sendTo(ws, frame);
  ws.on("message", (buf) => {
    let msg = null;
    try { msg = JSON.parse(String(buf)); } catch { /* non-JSON — fall through */ }
    replay(msg !== null && typeof msg === "object" && !Array.isArray(msg)
      ? { kind: "frame", conn, msg } : { kind: "frame", conn, raw: String(buf).slice(0, 2000) });
    const cmd = msg?.cmd ?? null;
    if (cmd === "hello") {
      hellos.push(msg);
      if (hellos.length > 50) hellos.shift();
      ws.session = msg.session;
      if (refuseWs) { try { ws.close(1001, "server shutdown"); } catch { /* ignore */ } return; }
      if (settingsOnHello) ws.send(JSON.stringify(withDevice({ type: "settings_init", settings: settingsStore })));
    }
    if (cmd === "tab_visibility") {
      // the reader's rules: a JSON boolean, an integer epoch ≥ 0 (else kept)
      if (typeof msg.hidden === "boolean") ws.visHidden = msg.hidden;
      if (Number.isInteger(msg.epoch) && msg.epoch >= 0) ws.visEpoch = msg.epoch;
    }
    if (cmd === "jog_renew") {
      renewals.push({ t: performance.now(), ids: msg.ids, shown: msg.shown });
      if (renewals.length > 500) renewals.shift();
      return;
    }
    if (cmd && cmd !== "heartbeat") {
      cmds.push(msg);
      if (cmds.length > 50) cmds.shift();
    }
    if (cmd === "heartbeat") {
      beats.push(performance.now());
      if (beats.length > 200) beats.shift();
      ws.send(JSON.stringify({ type: "pong" }));
      if (Number.isInteger(msg?.seq)) ws.lastHbSeq = msg.seq;   // for {op: "hb_answer"} in quiet mode
    }
    // an Abort / E-Stop voids every open start ask first (R505 S1)
    if (cmd === "abort" || cmd === "estop") voidStartAsks(cmd);
    // "silent": a gateway that does not answer (yet) — the scripted slow read
    if (cmd && replies[cmd] === "silent") { /* no reply */ }
    else if (cmd && START_CMDS.has(cmd) && !replies[cmd]) answerStart(ws, cmd, msg);
    // a table read names its table (P4-2) and its proof (P6 tool files read)
    // — a scripted read without them gets the mock's: the table, and a
    // COMPLETE proof over its rows (the gateway's reply for a table
    // LinuxCNC holds); a spec about the proof scripts its own
    // — and, TF-2, its owner, its revision and whether LinuxCNC may be asked to
    // load the file (loadable unless scripted; `older_gateway` plays one from
    // before TF-2: neither field); P6-c: a reply that names its library's
    // revision is answered by `have_library` like the gateway's (withLibrary)
    else if (cmd === "get_tool_table" && replies[cmd] && typeof replies[cmd] === "object" && replies[cmd].ok) {
      const { older_gateway: older, ...read } = { ...toolRead(replies[cmd].tools), ...withLibrary(replies[cmd], msg) };
      if (older) { delete read.owner; delete read.load_refusal; }
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ...read }));
    }
    else if (cmd && replies[cmd]) ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ...replies[cmd] }));
    // ... the comparison of the tool table file with LinuxCNC's (TF-2): nothing
    // to change unless scripted; and one load request: sent, its values not awaited
    else if (cmd === "tool_table_preview") ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ...MOCK_TOOL_PREVIEW }));
    else if (cmd === "tool_table_load")
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true, load: "requested", values: "not awaited", basis: "complete" }));
    else if (cmd === "save_settings" && settingsEcho && typeof msg.device === "string" && msg.device !== MOCK_DEVICE.id) {
      // ANOTHER device's profile (Settings › Devices): its reply names it,
      // nothing here changes (the gateway's contract, R338 SS-I01)
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true, section: msg.section,
                               device: msg.device, rev: 1 }));
    }
    else if (cmd === "save_settings" && settingsEcho && unsaved() && msg.device == null
             && DEVICE_SECTION_NAMES.includes(msg.section)) {
      // M8: an unsaved device saves no device section (the page blocks it first)
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: false, error: DEVICE_UNSAVED,
                               section: msg.section, device: null }));
    }
    else if (cmd === "save_settings" && settingsEcho && typeof msg.section === "string") {
      const got = storeSave(msg.section, msg.data, msg.base_rev);
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, section: msg.section, ...got }));
      if (got.ok) broadcast(withDevice({ type: "settings_changed", settings: settingsStore }));
    }
    // ... and the question what is stored (a save without an answer)
    else if (cmd === "get_settings") ws.send(JSON.stringify(withDevice({ type: "settings_init", settings: settingsStore })));
    else if (cmd === "device_rename" || cmd === "device_reset" || cmd === "device_delete") {
      if (cmd === "device_rename" && !msg.device) MOCK_DEVICE.name = String(msg.name ?? "");
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true }));
    }
    else if (cmd === "device_save") {
      // M8 (gateway _ws_device_save): the name of 1–40 characters is the
      // ONE field read — anything else sent along does nothing (like the
      // gateway); the profile starts from the template — every device
      // section present ({} where none), simulation off; EVERY connection
      // (this browser's tabs) gets its settings_init, the sender's before its
      // reply; a saved device answers "Device already saved"
      const name = typeof msg.name === "string" ? msg.name.trim() : "";
      const refuse = (error) => ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: false, error }));
      if (!unsaved()) refuse("Device already saved");
      else if (!name) refuse("Device name missing — type a name");
      else if (name.length > 40) refuse("A device name has at most 40 characters");
      else {
        deviceMode = "saved";
        MOCK_DEVICE.name = name;
        const fresh = Object.fromEntries(DEVICE_SECTION_NAMES.map(k => [k, {}]));
        settingsStore = { ...fresh, ...settingsStore, simulation: { enabled: false } };
        broadcast(withDevice({ type: "settings_init", settings: settingsStore }));
        ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true, device: MOCK_DEVICE.id }));
      }
    }
    // a gateway always answers a table read: an empty table unless scripted
    // (the Tools tab says a missing reply after 8 s — 2026-10-04)
    else if (cmd === "get_tool_table") ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true, tools: [], ...toolRead([]) }));
    // ... and a parameter write (settings split package 3): the page sends
    // its purposes one after the other, each once the last was answered
    else if (cmd === "set_params") ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true, mdi_set: true, persisted: true }));
    // ... and a leased jog's start or change (P1b): the page ends a gesture
    // whose start goes unanswered for REPLY_MS (3 s) — the real gateway
    // answers each; unanswered, every held jog here ended at 3 s (the round-6
    // flake of the blocked-thread test, Fable 2026-11-22)
    else if ((cmd === "jog_cont" || cmd === "jog_cont_multi" || cmd === "jog_change") && msg.req_id)
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true }));
    // ... and an E-Stop Reset with its observed outcome (P4-1): the real
    // gateway answers after its settle window — confirmed here unless scripted
    // (replyFor: not confirmed / unknown / silent)
    else if (cmd === "cal_apply" || cmd === "cal_discard" || cmd === "cal_reset") {
      // ... and a calibration decision (P5): the gateway's contract in small —
      // one decision per candidate, the record and the candidate in every
      // client's status, then the reply
      const why = decideCalibration(cmd, msg);
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ...(why ? { ok: false, error: why } : { ok: true }) }));
      if (!why) broadcast(withEnvelope({ type: "status_delta", armed: state.armed, data: {} }));
    }
    else if (cmd === "estop_reset" && msg.req_id)
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true, confirmed: true }));
    // ... and an Abort: the gateway's stop lane answers every origin with its
    // job's outcome (central Abort) — written unless scripted (replyFor:
    // refused, `joined`, "silent")
    else if (cmd === "abort" && msg.req_id)
      ws.send(JSON.stringify({ type: "reply", cmd, req_id: msg.req_id, ok: true }));
    if (cmd === "halshow_live") ws.send(JSON.stringify(HALSHOW_SNAPSHOT));
    // answer everything -> stay connected & armed; the status answering a
    // heartbeat carries the gateway's hold and that heartbeat's number like
    // the gateway's first status after one (`timing.server_ms`, `hb_seq` —
    // the page's round-trip bound pairs them), with its monotonic stamp and
    // pid (`g_mono_ms`, `g_pid` — the browser-PC report's ordering, R185)
    if (!quiet && !withholdStatus) sendTo(ws, cmd === "heartbeat"
      ? { ...withEnvelope(state), timing: { server_ms: 0.2, ...(Number.isInteger(msg?.seq) ? { hb_seq: msg.seq } : {}),
                                            g_mono_ms: Math.round(performance.now() * 1000) / 1000, g_pid: process.pid } }
      : withEnvelope(state));
  });
});

// Control protocol (frames.spec.ts): each message gets an {ok} reply so the
// spec can sequence assert-before -> broadcast -> assert-after without races.
//   {op: "status_delta", data: {...}}  fold into state.data + broadcast delta
//                                      (visEpoch: a number or "stale" — the frame's own vis_epoch)
//   {op: "raw", frame: {...}}          broadcast any frame verbatim (a settings frame: revsOffset
//                                      {section: n} names the revisions moved by n — a late frame)
//   {op: "foreignSave", section, data} another client's save: a new revision, sent to every client
//   {op: "hb_answer"}                  answer each client's latest heartbeat (quiet mode)
//   {op: "renewals"}                   the jog lease's renewals and the heartbeats, timed (P1b)
//   {op: "clearRenewals"}              forget them
//   {op: "leaseExpired", id, …}        an IMITATION of the gateway's jog_lease_expired (P1b)
//   {op: "startPolicy", policy}        how a start from idle is answered (the start question)
ctlWss.on("connection", (ws) => {
  ws.on("error", () => {}); // spec closes the ctl socket right after the reply
  ws.on("message", (buf) => {
    let m, publications;
    try { m = JSON.parse(String(buf)); } catch { ws.send(JSON.stringify({ ok: false, error: "bad json" })); return; }
    replay({ kind: "ctl", op: typeof m?.op === "string" ? m.op : null });   // the control channel, never product traffic
    if (m.op === "status_delta") {
      Object.assign(state.data, m.data ?? {});
      if (typeof m.armed === "boolean") state.armed = m.armed;
      // Geometry is an envelope field in the real gateway, not a data member.
      if ("tool_meta" in m) state.tool_meta = m.tool_meta;
      // {envelope: {key: value | null}} — persistent top-level keys (above)
      for (const [k, v] of Object.entries(m.envelope ?? {})) {
        if (v === null) delete envelope[k];
        else if (k === "coord_basis" && v === "default") envelope[k] = COORD_CONFIRMED;   // the pristine verdict again
        else envelope[k] = v;
      }
      // Unlike removal above, an explicit null proves an absent collection.
      for (const key of m.envelope_nulls ?? []) envelope[key] = null;
      publications = broadcast(withEnvelope({ type: "status_delta", armed: state.armed, data: m.data ?? {},
        ...("tool_meta" in m ? { tool_meta: m.tool_meta } : {}),
        ...(m.visEpoch !== undefined ? { __visEpoch: m.visEpoch } : {}) }));
    } else if (m.op === "quiet") {
      quiet = m.on === true;
    } else if (m.op === "cadence") {
      cadence = m.on !== false;
    } else if (m.op === "hb_answer") {
      // quiet mode answers no heartbeat on its own: this answers each
      // client's latest one (a status_delta with its timing, as the gateway's)
      // — the browser-PC witness ticks follow answers (Codex R186)
      for (const client of wss.clients) {
        if (client.readyState !== 1 || !Number.isInteger(client.lastHbSeq)) continue;
        sendTo(client, withEnvelope({ type: "status_delta", armed: state.armed, data: {},
          timing: { server_ms: 0.2, hb_seq: client.lastHbSeq, g_mono_ms: Math.round(performance.now() * 1000) / 1000, g_pid: process.pid } }));
      }
    } else if (m.op === "reset") {
      // Restore the pristine state: the worker's baseline fixture sends this
      // before every test (e2e/test.ts — the mock belongs to one worker, its
      // tests run one after another), and confirms it from `snapshot` and a
      // fresh app client's connect frames.
      //
      // Restores the WHOLE snapshot rather than a hand-picked field list (F5):
      // `delta` does Object.assign(state.data, …) with ARBITRARY fields and
      // `setAxes` rewrites work_pos/g92_offset/tool_offset/wcs_table, so
      // anything a spec touched beyond work_pos used to bleed into the next
      // one — silently, as a passing test that depended on the previous spec.
      // `state` keeps its identity (the connect and heartbeat replies send it):
      // every key goes, the pristine ones come back. `_initRev` / `_gcodeVer`
      // stay monotonic — a revision that went back would read as unchanged.
      quiet = false;
      errorStands = false;
      rawLevels = {};
      cadence = true;
      refuseWs = false;
      withholdStatus = false;
      replies = {};
      envelope = pristineEnvelope();
      lastPub = null;
      startPolicy = null;
      openAsks.clear();
      settingsStore = {};
      settingsEcho = true;
      settingsRevs = {};
      devicesList = [];
      settingsOnHello = true;
      deviceMode = "saved";
      MOCK_DEVICE.name = "";
      activeViewerInit = VIEWER_INIT;
      for (const k of Object.keys(state)) delete state[k];
      Object.assign(state, structuredClone(PRISTINE));
      VIEWER_INIT.data = structuredClone(PRISTINE_INIT.data);   // setKins is per-test state too
      _axes = null;
      hellos.length = 0;   // lifecycle.spec asserts on hello COUNTS
      closes.length = 0;
      cmds.length = 0;
      cameraReset();
      broadcast(initFrame());
      broadcast(withEnvelope(state));
    } else if (m.op === "setAxes") {
      // WS-D 9-axis fixture: re-ship viewer_init with the given axis letters
      // and size every per-axis status field to match, so every axis-driven
      // surface (SetupStrip grid, viewer HUD DRO, OffsetPanel table) renders
      // one row/column per axis.
      const axes = Array.isArray(m.axes) && m.axes.length ? m.axes : ["X", "Y", "Z"];
      _axes = axes;
      state.data.work_pos = axes.map((_, i) => (i + 1) * 1.111);
      state.data.home_axes = axes.map((letter, i) => ({ letter, joint: i, home: null, unhome: null }));
      // The offset vectors are CANONICAL 9-wide on the real wire (STAT's
      // tuples, X..W at fixed slots) — never per axis (operator P5/P6: the
      // Offsets panel reads them by the letter's canonical slot).
      state.data.g92_offset = Array(9).fill(0);
      state.data.tool_offset = Array(9).fill(0);
      state.data.wcs_table = ["G54", "G55", "G56", "G57", "G58", "G59", "G59.1", "G59.2", "G59.3"]
        .map((name, r) => Object.fromEntries([
          ["name", name],
          ...axes.map((l, i) => [l.toLowerCase(), r === 0 ? (i + 1) * 10.123 : 0]),
          ["r", 0],
        ]));
      broadcast(initFrame());
      broadcast(withEnvelope(state));
    } else if (m.op === "setIncrements") {
      // The INI's jog increments (operator P7: the step group is a row only
      // with few, short options, else a select) — viewer_init.ini_config.
      activeViewerInit = { ...activeViewerInit, data: { ...activeViewerInit.data,
        ini_config: { ...(activeViewerInit.data.ini_config ?? {}), increments: m.increments } } };
      broadcast(initFrame());
    } else if (m.op === "setJointJog") {
      // Button gates package E: jogging before homing — the gateway's
      // viewer_init.ini_config.joint_jog (null: no declaration).
      activeViewerInit = { ...activeViewerInit, data: { ...activeViewerInit.data,
        ini_config: { ...(activeViewerInit.data.ini_config ?? {}), joint_jog: m.jointJog ?? null } } };
      broadcast(initFrame());
    } else if (m.op === "setKins") {
      // TWP-08b: re-ship viewer_init with a kins declaration (or none) — the
      // capability twin the strips key the Plane frame, the TWP action row
      // and the reserved G59 rows on (App.vue twpCapable).
      if (m.kins) activeViewerInit.data.kins = m.kins; else delete activeViewerInit.data.kins;
      broadcast(initFrame());
    } else if (m.op === "setViewerInit") {
      // Persist a real-STL fixture for reload/cache tests in serial-viewer.
      _initRev++;
      activeViewerInit = { type: "viewer_init", data: { ...m.data, _rev: _initRev } };
      broadcast(activeViewerInit);
    } else if (m.op === "rebuildInit") {
      // Force a real in-session scene rebuild: _rev busts ThreeViewer's
      // content-dedup so buildFromInit (clearScene + rebuild) actually runs.
      broadcast(initFrame());
    } else if (m.op === "loadGcode") {
      // viewer_gcode_ready → frontend fetches GET /preview?v=N → applyGcode
      // builds fresh feed/rapid/highlight geometry. A LOAD of /leak.ngc
      // (P2b-F1): its identity fixed here, the status names it, the
      // announcement carries it and its text's source (`source`, or none).
      _gcodeVer++;
      const programId = typeof m.programId === "string" ? m.programId : `mock.leak.${_gcodeVer}`;
      Object.assign(state.data, { active_file: "/leak.ngc", program_id: programId });
      broadcast(withEnvelope({ type: "status_delta", armed: state.armed,
                               data: { active_file: "/leak.ngc", program_id: programId } }));
      lastPub = { version: _gcodeVer, program_id: programId };
      broadcast({ type: "viewer_gcode_ready", version: _gcodeVer, file: "/leak.ngc", program_id: programId,
                  origin: { source: typeof m.source === "string" ? m.source : null } });
    } else if (m.op === "raw") {
      let frame = m.frame;
      if (frame?.type === "viewer_gcode_ready" && Number.isFinite(frame.version)) {
        lastPub = { version: frame.version, program_id: frame.program_id ?? null };
      }
      if (frame?.type === "settings_init" || frame?.type === "settings_changed") {
        // `revsOffset` {section: n}: the frame names the mock's revisions
        // moved by n — a LATE frame of an earlier state (n < 0), R602
        if (m.revsOffset && typeof m.revsOffset === "object" && !frame.revs) {
          const revs = { ...settingsRevs };
          for (const [k, n] of Object.entries(m.revsOffset)) revs[k] = (revs[k] ?? 0) + Number(n);
          frame = { ...frame, revs };
        }
        frame = withDevice(frame);
        settingsStore = structuredClone(frame.settings);
      }
      broadcast(frame);
      if (isStatusFrame(frame)) {
        // (messages and a heartbeat's timing are events: once)
        rawLevels = Object.fromEntries(Object.entries(frame).filter(([k]) => !NOT_LEVELS.has(k)));
      }
    } else if (m.op === "foreignSave") {
      // ANOTHER client's save of a section (R602): stored at a NEW revision
      // and sent to every client, like the gateway after any writer's save
      settingsStore = { ...settingsStore, [m.section]: m.data };
      settingsRevs[m.section] = (settingsRevs[m.section] ?? 0) + 1;
      broadcast(withDevice({ type: "settings_changed", settings: settingsStore }));
    } else if (m.op === "settingsOnHello") {
      settingsOnHello = m.on !== false;
    } else if (m.op === "deviceMode") {
      // M8: "unsaved" — a browser the gateway knows from no profile — or
      // "saved"; nothing is sent: the next hello (a page load) shows it
      deviceMode = m.mode === "unsaved" ? "unsaved" : "saved";
    } else if (m.op === "devices") {
      devicesList = Array.isArray(m.devices) ? m.devices : [];
    } else if (m.op === "settingsEcho") {
      settingsEcho = !!m.on;
    } else if (m.op === "snapshot") {
      // What a reset restores, read back (per-worker mock, Codex R262
      // PM261-01): the baseline fixture and the isolation harness compare it.
      // `clients` counts the APP's sockets — a test's leftover page shows here.
      // `connect` is what a fresh app client would get (R263 PM263-01), the
      // viewer_init without its `_rev` (a revision every re-ship bumps).
      const [status, init] = connectFrames();
      const initData = { ...init.data };
      delete initData._rev;
      ws.send(JSON.stringify({ ok: true, op: "snapshot", snapshot: {
        connect: { status, viewerInit: { ...init, data: initData } },
        armed: state.armed, axes: _axes ?? VIEWER_INIT.data.axes, kins: VIEWER_INIT.data.kins ?? null,
        work_pos: state.data.work_pos, replies: Object.keys(replies).sort(), envelope: Object.keys(envelope).sort(),
        quiet, refuseWs, withholdStatus, settingsEcho, settings: Object.keys(settingsStore).sort(),
        settingsRevs: { ...settingsRevs }, devices: devicesList.length, deviceName: MOCK_DEVICE.name, settingsOnHello, deviceMode,
        cmds: cmds.length, hellos: hellos.length, clients: wss.clients.size,
        camera: { ...camera, hang: { ...cameraHang }, next: cameraNext.length + cameraStatusNext.length,
                  open: camLedger.filter(e => e.ended_at === null).length, ledger: camLedger.length },
        instance: process.env.MOCK_INSTANCE ?? null,
      } }));
      return;
    } else if (m.op === "renewals") {
      ws.send(JSON.stringify({ ok: true, op: m.op, renewals, beats, now: performance.now() }));
      return;
    } else if (m.op === "clearRenewals") {
      renewals.length = 0;
      beats.length = 0;
    } else if (m.op === "leaseExpired") {
      // an IMITATION of the gateway's expiry notice (P1b): what the page does
      // with it — it proves nothing about a stop (the gateway's own tests do)
      broadcast({ type: "jog_lease_expired", id: m.id, axes: m.axes ?? [], stop_failed: m.stop_failed ?? [],
                  ...(m.error ? { error: m.error } : {}), ...(m.late ? { late_renewal: true } : {}) });
    } else if (m.op === "lastCmds") {
      ws.send(JSON.stringify({ ok: true, op: m.op, cmds }));
      return;
    } else if (m.op === "clearCmds") {
      cmds.length = 0;
    } else if (m.op === "lastHellos") {
      ws.send(JSON.stringify({ ok: true, op: m.op, hellos, closes }));
      return;
    } else if (m.op === "replies") {
      replies = m.replies && typeof m.replies === "object" ? m.replies : {};
    } else if (m.op === "replyFor") {
      // one command's correlated reply, the others kept (null removes it)
      replies = { ...replies, [m.cmd]: m.reply ?? undefined };
      if (m.reply == null) delete replies[m.cmd];
    } else if (m.op === "startPolicy") {
      startPolicy = m.policy && typeof m.policy === "object" ? m.policy : null;
      if (!startPolicy?.ask) openAsks.clear();
    } else if (m.op === "camera") {
      // {op: "camera", source: {state, frame_age_s, interval}, hang: {status, stream},
      //  next: [{endAfter, refuse}], statusNext: [{hold, body}],
      //  viewer: {match, hold, end}} — the reply carries the ledger
      if (m.source && typeof m.source === "object") camera = { ...camera, ...m.source };
      if (m.hang && typeof m.hang === "object") cameraHang = { ...cameraHang, ...m.hang };
      if (Array.isArray(m.next)) cameraNext.push(...m.next);
      if (Array.isArray(m.statusNext)) cameraStatusNext.push(...m.statusNext);
      if (m.hang && m.hang.status === false) { for (const r of camHeld) r.destroy(); camHeld.clear(); }
      if (m.viewer && typeof m.viewer === "object") {
        for (const e of camLedger) {
          if (e.ended_at !== null || (m.viewer.match !== "*" && e.viewer !== m.viewer.match)) continue;
          if (typeof m.viewer.hold === "boolean") e.hold = m.viewer.hold;
          if (m.viewer.end === true) { e.ended_at = performance.now(); clearInterval(e.timer); e.res?.end(); }
        }
      }
      ws.send(JSON.stringify({ ok: true, op: m.op, ledger: cameraLedgerView(), statusLog: camStatusLog, held: camHeld.size }));
      return;
    } else if (m.op === "refuseWs") {
      refuseWs = m.on === true;
    } else if (m.op === "withholdStatus") {
      // {op: "withholdStatus", on}: off again sends every app client the
      // current full status at once (a gateway's first status)
      withholdStatus = m.on === true;
      if (!withholdStatus) broadcast(withEnvelope(state));
    } else if (m.op === "shutdownClose") {
      // Server-going-away: close every app client like the gateway's
      // lifespan path does (1001).
      for (const client of wss.clients) {
        try { client.close(1001, "server shutdown"); } catch { /* ignore */ }
      }
    } else {
      ws.send(JSON.stringify({ ok: false, error: `unknown op ${m.op}` }));
      return;
    }
    // A publication receipt, not merely the ctl socket's acknowledgement.
    // Tests can wait for this generation to be rendered in the owning page;
    // another page's older counter cannot satisfy that barrier.
    ws.send(JSON.stringify({ ok: true, op: m.op, ...(publications !== undefined ? { publications } : {}) }));
  });
});

// A port already taken is a failure with its reason — never another mock
// answering in this one's place (per-worker mock, PM261-03).
server.on("error", (e) => { console.error(`mock-gateway: ${e.message}`); process.exit(1); });
server.listen(PORT, process.env.MOCK_HOST, () => {
  console.log(`mock-gateway: http://localhost:${PORT}`);
  // The e2e worker fixture waits for exactly this line of ITS child: the bind
  // confirmed, not a reachable page (whose could it be?).
  // the replay's head line before the bind is confirmed: no frame can come first
  replay({ kind: "head", run: process.env.LCNC_E2E_RUN ?? null, instance: process.env.MOCK_INSTANCE ?? null,
           port: server.address().port, pid: process.pid });
  if (process.env.MOCK_INSTANCE) console.log(`MOCK-BOUND ${server.address().port} ${process.env.MOCK_INSTANCE}`);
});

// Started by the e2e worker fixture: end with the worker. Its stdin is the
// fixture's pipe — EOF means the worker is gone (a crash included), so no
// mock outlives it holding the port its replacement needs. A manual
// `node e2e/mock-gateway.mjs` (stdin a terminal or /dev/null) is untouched.
// MOCK_EXIT_HOLD_UNTIL: the isolation harness only — hold the exit until that
// file exists, to steer a slow predecessor against the handoff wait.
if (process.env.MOCK_EXIT_ON_STDIN_EOF === "1") {
  let left = false;
  const leave = () => {
    if (left) return;          // stdin's end and close both call it
    left = true;
    replay({ kind: "end" });   // the replay is complete only with this line
    const hold = process.env.MOCK_EXIT_HOLD_UNTIL;
    if (!hold) process.exit(0);
    const poll = setInterval(() => {
      if (existsSync(hold)) { clearInterval(poll); process.exit(0); }
    }, 50);
  };
  process.stdin.on("end", leave);
  process.stdin.on("close", leave);
  process.stdin.resume();
}
