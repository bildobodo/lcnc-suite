import { test, expect } from "./test";
import { ctl as ctlQuery, MOCK, expectArmed } from "./ctl";

// Connection-lifecycle guards (A1.6) — born from the A1 manual smoke:
//
// 1. Reload-disarm: the gateway registered armed-resume holds on every
//    disconnect, but a RELOADED page booted with resume_armed=false and never
//    asked (trace: session.resume_hold_registered with no resume_* after it).
//    Fix: wsTransport persists the server-confirmed armed state in
//    sessionStorage and boots the resume request from it. The spec asserts
//    the hello CONTRACT: same session, resume_armed=false before the reload,
//    resume_armed=true after it.
//
// 2. Shutdown banner: uvicorn cancels WS tasks before lifespan shutdown runs,
//    so the gateway's server_shutdown broadcast saw zero clients and the
//    browser got a bare close. Frontend maps the going-away close codes
//    (1001/1012) to the banner; the frame path is asserted too. The gateway
//    side now also sends the frame + a 1001 close from ws_endpoint's
//    CancelledError handler (WS-B; test_ws_lifecycle.py guards it), so both
//    signals arrive on a real shutdown — this spec keeps the frontend
//    honest for either one alone.
//
// refuseWs/shutdownClose act on the worker's own mock (e2e/test.ts): no
// other spec shares it.


// A second reset after the fixture's own (e2e/test.ts) — harmless; the cases
// here flip quiet/refuseWs on the worker's mock.
test.beforeEach(async () => {
  await ctlQuery({ op: "reset" });
});

test("reload while armed requests armed-resume with the same session id", async ({ page }) => {
  // The label font is the page's last start-up request, from the text worker,
  // after the armed page: a reload that lands on it releases the paused
  // request without its id (browser-replay red in two merge gates, 2026-11-23
  // and -24). Reload once it is answered — the signal, never a wait.
  const font = page.waitForResponse(r => /\/Inter-Regular-.*\.woff$/.test(new URL(r.url()).pathname));
  await page.goto(MOCK);
  await expectArmed(page);
  await font;
  const session = await page.evaluate(() => sessionStorage.getItem("lcnc-session-id"));
  expect(session).toBeTruthy();

  await page.reload();
  await expectArmed(page);

  await expect.poll(async () => {
    const r = await ctlQuery({ op: "lastHellos" });
    return r.hellos.some((h: any) => h.session === session && h.resume_armed === true);
  }, { message: "no resume-requesting hello arrived for the reloaded session" }).toBe(true);

  // Session continuity: the SAME id asked resume_armed=false on first load.
  const r = await ctlQuery({ op: "lastHellos" });
  expect(r.hellos.some((h: any) => h.session === session && h.resume_armed === false)).toBe(true);
});

// The gateway gives a page that LEFT the whole 3 s from its close (the last
// screen, gateway._LEFT_CODES; measured with Chromium 148 and Firefox 150): a
// browser that said 1006 here would let the HAL heartbeat end earlier.
test("a reload and a closed tab say going away (1001)", async ({ page }) => {
  // the page has everything it loads: a fetch still on its way when the page
  // leaves (the 3D labels' font, the viewer's G30 read) reaches the mock
  // without the id the HTTP record gives it, and the gate's replay is red
  // (merge gates mg-stops1, mg-order, mg-frz). The viewer's read is waited for
  // by name — the network may be idle before it began — on BOTH pages.
  const loaded = async (go: () => Promise<unknown>) => {
    const g30 = page.waitForResponse((r) => new URL(r.url()).pathname === "/g30");
    await go();
    await expectArmed(page);
    await (await g30).finished();
    await page.waitForLoadState("networkidle");
  };
  await loaded(() => page.goto(MOCK));
  const session = await page.evaluate(() => sessionStorage.getItem("lcnc-session-id"));
  const codes = async () => (await ctlQuery({ op: "lastHellos" })).closes
    .filter((c: any) => c.session === session).map((c: any) => c.code);
  await loaded(() => page.reload());
  await expect.poll(codes).toEqual([1001]);
  await page.close();
  await expect.poll(codes).toEqual([1001, 1001]);
});

test("explicit server_shutdown frame shows the shutdown banner", async ({ page }) => {
  await page.goto(MOCK);
  await expectArmed(page);
  // Poll-retry the broadcast: a single fire can race the page's WS readiness in
  // the mock (intermittently dropped). Re-sending until the banner shows
  // is delivery-robust yet still RED if the banner logic is broken (the poll
  // times out because the text never appears).
  const banner = page.getByText("Server shutting down");
  await expect.poll(async () => {
    await ctlQuery({ op: "raw", frame: { type: "server_shutdown" } });
    return banner.isVisible();
  }, { timeout: 10000, intervals: [200] }).toBe(true);
  await expect(banner).toBeVisible();
});

test("server-going-away close (1001) shows the shutdown banner without any frame", async ({ page }) => {
  await page.goto(MOCK);
  await expectArmed(page);
  // Keep refusing reconnect hellos with 1001 so the banner window is stable
  // (a successful reconnect would clear it again).
  await ctlQuery({ op: "refuseWs", on: true });
  try {
    await ctlQuery({ op: "shutdownClose" });
    await expect(page.getByText("Server shutting down")).toBeVisible();
  } finally {
    await ctlQuery({ op: "refuseWs", on: false });
  }
});
