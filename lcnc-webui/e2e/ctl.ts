// Shared mock-gateway control channel helper (F6 consolidation — was
// triplicated as ctl/ctlSend/ctlQuery across viewer/frames/lifecycle specs).
// One short-lived socket per op: send → first reply → close. The mock answers
// every ctl message with a JSON {ok, ...} frame, so first-message == reply.
import WebSocket from "ws";
import { expect, type Frame, type Page, type Request } from "@playwright/test";
import { mockUrl } from "./mockSlot.mjs";

// The mock of THIS worker (per-worker mock, Codex R262 PM261-02): its slot is
// the worker's TEST_PARALLEL_INDEX, known at import. HTTP, the app's /ws and
// /ctl all come from here; outside a worker (`--list`, the runner) the
// address is unbound and any use fails visibly — never a shared port.
export const MOCK = mockUrl(process.env.TEST_PARALLEL_INDEX);
export const CTL = `${MOCK.replace(/^http/, "ws")}ctl`;

/** Send a ctl op and resolve with the mock's parsed reply. */
export function ctl(op: Record<string, unknown>): Promise<any> {
  return new Promise((resolve, reject) => {
    const c = new WebSocket(CTL);
    c.once("open", () => c.send(JSON.stringify(op)));
    c.once("message", (d) => { c.close(); resolve(JSON.parse(String(d))); });
    c.once("error", reject);
  });
}

/** What a FRESH app client receives on connect, read off the wire (per-worker
 *  mock, Codex R263 PM263-01): the status and the viewer_init frame — the
 *  latter without its `_rev`, a revision every re-ship bumps. Resolves once
 *  this socket is closed on the client side; the mock may still count it a
 *  moment longer (`snapshot().clients`). */
export function appConnectFrames(): Promise<{ status: Record<string, unknown>; viewerInit: Record<string, unknown> }> {
  return new Promise((resolve, reject) => {
    // a named infrastructure origin in the replay (FI265-02): never a test's traffic
    const ws = new WebSocket(`${MOCK.replace(/^http/, "ws")}ws`, { headers: { "x-e2e-origin": "infra:baseline" } });
    const frames: Record<string, unknown>[] = [];
    const timer = setTimeout(() => { ws.terminate(); reject(new Error(`a fresh client got ${frames.length} of its 2 connect frames in 5 s`)); }, 5_000);
    ws.on("error", e => { clearTimeout(timer); reject(e); });
    ws.on("message", d => {
      frames.push(JSON.parse(String(d)));
      if (frames.length !== 2) return;
      clearTimeout(timer);
      const [status, init] = frames as [Record<string, unknown>, { data?: Record<string, unknown> }];
      const { _rev: _ignored, ...data } = init.data ?? {};
      ws.once("close", () => resolve({ status, viewerInit: { ...init, data } }));
      ws.close();
    });
  });
}

/** A ctl op against a mock at `base` (the tool specs may run their own). */
function ctlAt(base: string, op: Record<string, unknown>): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const c = new WebSocket(new URL("ctl", base).href.replace(/^http/, "ws"));
    c.once("open", () => c.send(JSON.stringify(op)));
    c.once("message", (d) => { c.close(); resolve(JSON.parse(String(d))); });
    c.once("error", reject);
  });
}

/** Serve the tool table the way the gateway does (the mock answers a read
 *  with an EMPTY table by default; `replyFor … "silent"` scripts a gateway
 *  slow to answer): the mock answers every `get_tool_table` with its req_id (the Tools tab and the strip read through
 *  request() and take only their own reply — operator 2026-10-04, a lost
 *  reply left "Loading tools…"), and `tool_table_changed` makes both read it
 *  again. Never push an unsolicited reply: nothing takes it any more. */
let toolTableVersion = 10_000;
export async function publishToolTable(tools: unknown[], base: string = MOCK): Promise<void> {
  await ctlAt(base, { op: "replyFor", cmd: "get_tool_table", reply: { ok: true, tools } });
  await ctlAt(base, { op: "raw", frame: { type: "tool_table_changed", version: ++toolTableVersion } });
}

/** The 3D view is built and drawn once. Its build blocks the main thread after
 *  the strip already stands (300–600 ms measured, a second and more beside
 *  other load): what a test does in that window meets due timers before the
 *  answers that arrived in time — a held jog ends by the page's own rule, the
 *  camera's retry runs before the status that makes it needless (both of
 *  stage 2's red merge gates, 2026-12-25). The answer here comes from that
 *  very thread, so it is there once the build is over. The Firefox core runs
 *  without WebGL (playwright.firefox.config.ts, held by the runner's
 *  firefox-graphics check): no view is built there, nothing to wait for. */
export async function viewerBuilt(page: Page): Promise<void> {
  if (page.context().browser()?.browserType().name() === "firefox") return;
  await expect.poll(() => page.evaluate(() => {
    const d = window.__viewerDiag;
    return d?.ready === true && (d.getDrawStats?.().draws ?? 0) > 0;
  }), { message: "the 3D view built and drawn", timeout: 20_000 }).toBe(true);
}

/** Connected, ARMED and the first status's permissions applied. The outer
 *  armed fieldset used to say all three (`fieldset[data-gate="armed"]` not
 *  disabled); button gates package C removed it: the ARMED pill says the
 *  arm, the Overrides section's `override` Gate (machine on + armed) says
 *  the permissions arrived. The pill alone proves only the arm: `armed` is
 *  taken when its frame arrives, the frame's data at the next animation
 *  frame — a test that acts at once (a key, a pad) on state from that same
 *  frame first waits for a sign of that state (soft-limit.spec, 2026-12-07). */
/** A page load or reload whose own start-up reads are THROUGH. A page that
 *  leaves while one is on its way (the viewer's G30 read, the 3D labels' font
 *  from the text worker) lets it reach the mock without the id the HTTP record
 *  gives it, and the gate's replay is red (mg-stops1, mg-order, mg-frz2,
 *  pv-iso2). Both are waited for by name — the network may be idle before they
 *  began. For every load a spec's reload follows. */
export async function loaded(page: Page, go: () => Promise<unknown>): Promise<void> {
  // Only what the NEW document asked for: the page being left reads its G30 too,
  // and a read the navigation aborts never says it finished (pv-f1).
  const own = new Set<Request>();
  let here = false;
  const arrived = (frame: Frame) => { if (frame === page.mainFrame()) here = true; };
  const asked = (request: Request) => { if (here) own.add(request); };
  page.on("framenavigated", arrived);
  page.on("request", asked);
  try {
    const reads = [/^\/g30$/, /\/Inter-Regular-.*\.woff$/]
      .map(at => page.waitForResponse(r => own.has(r.request()) && at.test(new URL(r.url()).pathname)));
    await go();
    for (const read of reads) await (await read).finished();
  } finally {
    page.off("framenavigated", arrived);
    page.off("request", asked);
  }
  await page.waitForLoadState("networkidle");
}

export async function expectArmed(page: Page, timeout?: number): Promise<void> {
  await expect(page.locator(".pill.armed")).toBeVisible(timeout ? { timeout } : undefined);
  // the attribute: toBeDisabled ignores a <fieldset disabled> (native controls only)
  await expect(page.locator('fieldset[data-gate="override"]').first()).not.toHaveAttribute("disabled", /.*/, timeout ? { timeout } : undefined);
}
