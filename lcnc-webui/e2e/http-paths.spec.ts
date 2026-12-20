import { readFileSync } from "node:fs";
import { test, expect, type Route } from "./test";
import { MOCK } from "./ctl";
import { replayFile } from "./mockFixture";
import { httpRecordFile, markUnloadBeacons } from "./httpRecord";

// Replay step 5b's counter-cases in the real browser (FI265-02 Rest A,
// Codex R268/R269, R389–R390): each request takes a path the replay must
// name exactly as scripts/test_select/replay_http_expect.json lists it for
// this test — by the request's own id, never its URL or its order. The page
// is a neutral document of the mock (/__e2e/target, text), so a test's
// requests are its own: the app is not loaded.

const NEUTRAL = `${MOCK}__e2e/target`;
const devicesJson = { ok: true, devices: [] };

test("two GET /devices: the late one replaced, the other served by the mock — assigned by id, not URL or order", async ({ page }) => {
  await page.goto(NEUTRAL);
  let n = 0;
  await page.route("**/devices", async (route) => {
    if (n++ === 0) {
      await new Promise(r => setTimeout(r, 400));          // the replaced one ends LAST
      await route.fulfill({ json: devicesJson });
    } else {
      await route.fallback();                               // → the catch-all → the mock
    }
  });
  const codes = await page.evaluate(async () => Promise.all([fetch("/devices"), fetch("/devices")].map(p => p.then(r => r.status))));
  expect(codes).toEqual([200, 200]);
});

test("fetch then fulfill: the one server contact assigned, the answer replaced", async ({ page }) => {
  await page.goto(NEUTRAL);
  await page.route("**/devices", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: devicesJson });
  });
  expect(await page.evaluate(() => fetch("/devices").then(r => r.status))).toBe(200);
});

test("a 403 from the mock is served, with its status", async ({ page }) => {
  await page.goto(NEUTRAL);
  // one segment for the browser, outside dist/ for the mock once decoded
  expect(await page.evaluate(() => fetch("/..%2f..%2fe2e-outside").then(r => r.status))).toBe(403);
});

test("the SPA fallback answers an API path: never a served route", async ({ page }) => {
  await page.goto(NEUTRAL);
  // the mock has no /g30: its fallback answers index.html with 200
  expect(await page.evaluate(() => fetch("/g30").then(r => r.status))).toBe(200);
});

test("a server redirect: the first id carries both contacts, both hops stay unknown", async ({ page }) => {
  await page.goto(NEUTRAL);
  expect(await page.evaluate(() => fetch("/__e2e/redirect").then(r => r.text()))).toBe("target");
});

test("a synthetic 302: the follow-up reaches the mock without an id, covered by its hop and unassigned", async ({ page }) => {
  await page.goto(NEUTRAL);
  await page.route("**/__e2e/synthetic", route => route.fulfill({ status: 302, headers: { location: "/__e2e/target" } }));
  expect(await page.evaluate(() => fetch("/__e2e/synthetic").then(r => r.text()))).toBe("target");
});

test("a fetch through a server redirect, then fulfill: the replacement proven, the server contact not", async ({ page }) => {
  await page.goto(NEUTRAL);
  await page.route("**/__e2e/redirect", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response });
  });
  expect(await page.evaluate(() => fetch("/__e2e/redirect").then(r => r.text()))).toBe("target");
});

test("an aborted request and one a spec holds until its context closes", async ({ page }) => {
  await page.goto(NEUTRAL);
  await page.route("**/devices", route => route.abort());
  let entered!: () => void;
  const held = new Promise<void>(r => { entered = r; });
  await page.route("**/tool-table", () => { entered(); /* held: never answered */ });
  expect(await page.evaluate(() => fetch("/devices").then(() => "ok", () => "failed"))).toBe("failed");
  await page.evaluate(() => { void fetch("/tool-table").catch(() => {}); });
  await held;                                               // its handler has it — then the context closes
});

test("a fetch over the SPA fallback, then fulfill: a fallback stays a fallback (R393 VM-I28)", async ({ page }) => {
  await page.goto(NEUTRAL);
  await page.route("**/g30", async (route) => {
    const response = await route.fetch();
    expect(response.headers()["content-type"]).toContain("text/html");   // the mock's fallback: index.html
    await route.fulfill({ response, json: { value: "invented by the spec" } });
  });
  expect(await page.evaluate(() => fetch("/g30").then(r => r.json()))).toEqual({ value: "invented by the spec" });
});

test("a rewritten URL is credited to no route (R393 VM-I29)", async ({ page }) => {
  await page.goto(NEUTRAL);
  await page.route("**/g30", route => route.continue({ url: `${MOCK}devices` }));
  expect(await page.evaluate(() => fetch("/g30").then(r => r.json()))).toHaveProperty("devices");
});

test("a handler registered for two urls is unrouted from one of them alone (R393 VM-I31)", async ({ page }) => {
  await page.goto(NEUTRAL);
  const handler = (route: Route) => route.fulfill({ body: "registered-handler" });
  await page.route("**/__e2e/a", handler);
  await page.route("**/__e2e/b", handler);
  await page.unroute("**/__e2e/a", handler);
  // as uninstrumented Playwright does: a is gone (the mock's fallback answers), b stays
  expect(await page.evaluate(() => fetch("/__e2e/a").then(r => r.text()))).not.toBe("registered-handler");
  expect(await page.evaluate(() => fetch("/__e2e/b").then(r => r.text()))).toBe("registered-handler");
});

test("a spec's own headers replace the request's on continue, fallback and fetch, as in Playwright (R394)", async ({ page }) => {
  await page.goto(NEUTRAL);
  const drop = (route: Route) => { const h = { ...route.request().headers() }; delete h["x-drop"]; return h; };
  await page.route("**/__e2e/headers-continue", route => route.continue({ headers: drop(route) }));
  await page.route("**/__e2e/headers-fallback", route => route.fallback({ headers: drop(route) }));
  await page.route("**/__e2e/headers-fetch", async (route) => {
    const response = await route.fetch({ headers: drop(route) });
    await route.fulfill({ response });
  });
  for (const p of ["/__e2e/headers-continue", "/__e2e/headers-fallback", "/__e2e/headers-fetch"]) {
    const seen = await page.evaluate(u => fetch(u, { headers: { "x-drop": "1", "x-keep": "1" } }).then(r => r.json()), p);
    expect({ path: p, drop: "x-drop" in seen, keep: "x-keep" in seen }).toEqual({ path: p, drop: false, keep: true });
  }
});

test("a rewrite of the query alone is rewritten, on continue and on fetch (R394 VM-I29)", async ({ page }) => {
  await page.goto(NEUTRAL);
  await page.route("**/upload?*", route => route.continue({ url: `${MOCK}upload?overwrite=0` }));
  await page.route("**/macro?*", async (route) => {
    const response = await route.fetch({ url: `${MOCK}macro?base=revision&rename_from=a.ngc&rename_base=revision` });
    await route.fulfill({ response });
  });
  // the same url passed on unchanged is the control: no rewrite
  await page.route("**/devices", route => route.continue({ url: route.request().url() }));
  const codes = await page.evaluate(async () => [
    (await fetch("/upload?overwrite=1", { method: "POST", body: "e2e" })).status,
    (await fetch("/macro?base=new", { method: "PUT", body: "e2e" })).status,
    (await fetch("/devices")).status,
  ]);
  expect(codes).toEqual([200, 200, 200]);
});

test("a save and a rename of a macro in one test are two variants", async ({ page }) => {
  await page.goto(NEUTRAL);
  await page.route("**/macro?*", route => route.fulfill({ json: { ok: true } }));
  const codes = await page.evaluate(async () => [
    (await fetch("/macro?name=a.ngc&base=new", { method: "PUT", body: "o<a> sub\no<a> endsub\n" })).status,
    (await fetch("/macro?name=b.ngc&base=r1&rename_from=a.ngc&rename_base=r1", { method: "PUT", body: "o<b> sub\no<b> endsub\n" })).status,
  ]);
  expect(codes).toEqual([200, 200]);
});

test("an invented token in a query, a header and a path parameter appears in no record", async ({ page, mock }) => {
  const token = `e2e-invented-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  await page.goto(NEUTRAL);
  await page.evaluate(async (t) => {
    await fetch(`/__e2e/target?token=${t}&e2e_case=token`, { headers: { "X-Auth-Token": t } });
    // and in a route's path parameter: kept as its template (R268 Rest B)
    await fetch(`/settings/${t}`, { method: "POST", body: "{}" });
    await fetch(`/settings/${t}`);
    await fetch(`/settings/${t}%2Ftail`);            // an encoded slash stays inside the parameter (R393 VM-I32)
  }, token);
  const replay = replayFile(mock.instance)!;
  // the mock writes its line when the answer finishes
  await expect.poll(() => readFileSync(replay, "utf8").includes('"qkeys":["e2e_case","token"]')).toBe(true);
  await expect.poll(() => readFileSync(replay, "utf8").split("/settings/{section}").length - 1).toBeGreaterThanOrEqual(3);
  for (const f of [replay, httpRecordFile()!]) expect(readFileSync(f, "utf8").includes(token), f).toBe(false);
});

test("the record's beacon mark rides every later sendBeacon of the page, numbered from 1", async ({ page, mock }) => {
  // Gate g-r714: Chromium may send a closing page's unload beacon after the
  // page's interception is gone — no route, no id. The record marks the
  // closing page's beacons first (httpRecord.ts markUnloadBeacons) and the
  // replay covers such a contact only by its mark. Here the page stays open,
  // so both beacons arrive routed — and each must carry its mark.
  await page.goto(NEUTRAL);
  const nonce = await markUnloadBeacons(page);
  expect(nonce, "an open http page is marked").not.toBeNull();
  expect(await page.evaluate(() => [navigator.sendBeacon("/telemetry", "{}"), navigator.sendBeacon("/telemetry", "{}")]))
    .toEqual([true, true]);
  const replay = replayFile(mock.instance)!;
  const marks = () => readFileSync(replay, "utf8").trim().split("\n").map(l => JSON.parse(l))
    .filter(l => l.kind === "http" && l.method === "POST" && l.path === "/telemetry" && String(l.beacon).startsWith(`${nonce}.`))
    .map(l => l.beacon).sort();
  await expect.poll(marks, { message: "each beacon arrived once, with its mark" }).toEqual([`${nonce}.1`, `${nonce}.2`]);
});

test("the mark rides every later keepalive POST too, in one count with the beacons; any other fetch keeps its URL", async ({ page, mock }) => {
  // Merge gate mg-beacon2: a telemetry flush (a keepalive fetch,
  // ws/telemetry.ts — its 2 s timer or its 32-event threshold; the log does
  // not say which) left with a closing page and reached the mock with no id
  // and no mark. Both kinds of send share the page's one count.
  await page.goto(NEUTRAL);
  const nonce = await markUnloadBeacons(page);
  expect(nonce, "an open http page is marked").not.toBeNull();
  const urlOf = (body: string) => page.waitForRequest(r => r.method() === "POST" && r.postData() === body).then(r => r.url());
  const keep = urlOf("keep"), plain = urlOf("plain");
  expect(await page.evaluate(async () => [
    navigator.sendBeacon("/telemetry", "beacon"),
    (await fetch("/telemetry", { method: "POST", body: "keep", keepalive: true })).ok,
    (await fetch("/telemetry", { method: "POST", body: "plain" })).ok,
  ])).toEqual([true, true, true]);
  expect(new URL(await keep).searchParams.get("e2e_beacon"), "the keepalive POST carries the next mark").toBe(`${nonce}.2`);
  expect(new URL(await plain).searchParams.has("e2e_beacon"), "an ordinary fetch keeps its URL").toBe(false);
  const replay = replayFile(mock.instance)!;
  const marks = () => readFileSync(replay, "utf8").trim().split("\n").map(l => JSON.parse(l))
    .filter(l => l.kind === "http" && l.method === "POST" && l.path === "/telemetry" && String(l.beacon).startsWith(`${nonce}.`))
    .map(l => l.beacon).sort();
  await expect.poll(marks, { message: "the beacon and the keepalive POST arrived once each, with their marks" })
    .toEqual([`${nonce}.1`, `${nonce}.2`]);
});

const recordLines = () => readFileSync(httpRecordFile()!, "utf8").trim().split("\n").map(l => JSON.parse(l));

test("page.close() writes its page-closing mark with the page's one nonce before the page closes", async ({ page }) => {
  // Whether Chromium still sends the closing page's own beacon is its
  // choice (measured: one run in three sent none); the replay judges what
  // arrives. What the record owes is the mark, written before the close —
  // naming the page its requests name (merge gate mg-joint3: a closing
  // page's late read is known by its page).
  await page.goto(NEUTRAL);
  await page.close();
  const lines = recordLines();
  const mark = lines.filter(l => l.k === "pageclosing").at(-1);
  expect(mark?.beacons, "the page-closing mark names one nonce").toHaveLength(1);
  expect(mark?.nav, "a close is no navigation").toBeUndefined();
  expect(typeof mark?.page, "the mark names its page").toBe("string");
  expect(lines.filter(l => l.k === "req" && l.type === "document" && l.ctx === mark.ctx).map(l => l.page),
         "the page's document request names the same page").toContain(mark.page);
});

for (const nav of ["reload", "goto"] as const) {
  test(`page.${nav}() from an app page marks the leaving document's beacons first — a mark that names its page and the navigation`, async ({ page }) => {
    // Merge gate mg-joint3: the reload's unload beacon reached the mock
    // id-less and unmarked at the page's later close. The mark comes before
    // the navigation; it covers no read (the page lives on).
    await page.goto(NEUTRAL);
    const before = recordLines().filter(l => l.k === "pageclosing").length;
    if (nav === "reload") await page.reload();
    else await page.goto(NEUTRAL);
    const lines = recordLines();
    const marks = lines.filter(l => l.k === "pageclosing").slice(before);
    expect(marks, "one mark for the one navigation").toHaveLength(1);
    expect(marks[0].nav).toBe(nav);
    expect(marks[0].beacons, "the leaving document's one nonce").toHaveLength(1);
    const docs = lines.filter(l => l.k === "req" && l.type === "document" && l.ctx === marks[0].ctx && l.page === marks[0].page);
    expect(docs.length, "both documents of the page name the mark's page").toBeGreaterThanOrEqual(2);
  });
}
