// The browser's HTTP record (replay step 5b — the contract FI265-02 Rest A
// and B, Codex R268/R269, with the deltas of R389–R391). Every request a
// test's browser contexts issue, with its own identity and what happened to
// it, in a log of this worker (LCNC_E2E_HTTP_DIR) that the replay joins with
// the mocks' logs (scripts/test_select/http_paths.py):
//
//  - three identities: the browser REQUEST (an id at its `request` event),
//    its redirect CHAIN (`redirectedFrom`), a test's FETCH operation (an id
//    of its own per `route.fetch`, sent as its header);
//  - a catch-all route registered FIRST on every context (the lowest
//    priority) continues each request no spec handler took with
//    `x-e2e-req: req:<id>`; the wrapped `continue` and `fetch` of a spec's
//    handler set the same header (`fetch:<op>` for a fetch) — the mock logs
//    it, so a server contact is ASSIGNED by that id only, never by URL or
//    order;
//  - every spec handler gets a wrapped Route whose fulfill / continue /
//    fallback / fetch / abort are recorded against the request's id;
//  - the CLOSING mark of a context, written right before it closes (the
//    fixture's own close and a spec's `context.close()`), and the service
//    workers it holds then (`serviceWorkers: "block"` — none may exist);
//  - the PAGE-CLOSING mark of a spec's `page.close()` — it names the page
//    (each request names the page that sent it, `page`), and a request of
//    that page with no route call after it is a closing read —, and of a
//    spec's `page.reload()` / `page.goto()` (`nav`, written only when it
//    marked beacons: it covers no read); before any of these marks every
//    `sendBeacon` and keepalive POST of the pages it closes or leaves is
//    marked `e2e_beacon=<nonce>.<n>` and the mark lists the nonces
//    (`beacons`): Chromium sends a page's unload beacon after the page's
//    interception is gone — no request event, no route, so no id —, and the
//    replay covers such a contact only by its mark (gate g-r714,
//    lifecycle.spec; the reload's beacon, merge gate mg-joint3);
//  - the request's projection (e2e/routeProjection.ts): its route template
//    and variant — never a query VALUE, a body or a header value.
//
// What it changes, measured (R389 probe): no test result; a request a page
// issues while its context closes no longer reaches the mock (it stays in
// this log, class "closing"); Firefox no longer asks for /favicon.ico.
import { randomUUID } from "node:crypto";
import { appendFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import type { BrowserContext, Page, Request, Route } from "@playwright/test";
import { project, recordedPath } from "./routeProjection";

const DIR = process.env.LCNC_E2E_HTTP_DIR;
const RUN = process.env.LCNC_E2E_RUN ?? "local";
const WORKER = process.env.TEST_WORKER_INDEX ?? "x";
/** This worker's HTTP record — null when the run keeps none. */
export const httpRecordFile = (): string | null => DIR ? join(DIR, `${RUN}-w${WORKER}.jsonl`) : null;
let made = false;
function write(rec: Record<string, unknown>): void {
  const file = httpRecordFile();
  if (!file) return;
  if (!made) { mkdirSync(DIR!, { recursive: true }); made = true; }
  appendFileSync(file, JSON.stringify({ t: Date.now(), ...rec }) + "\n");
}

/** The header a forwarded request carries to the mock. */
export const REQ_HEADER = "x-e2e-req";

/** The attempt a context belongs to — the cookie origin's fields. */
export interface HttpOrigin { run: string; test: string; project: string; retry: number }

let reqSeq = 0, fetchSeq = 0, ctxSeq = 0;
const instrumented = new WeakSet<BrowserContext>();
const wrappedPages = new WeakSet<Page>();
/** Each page's id in the record: a request names the page that sent it, a
 *  page's close mark names the page it closes — the replay knows a closing
 *  page's late read by its page, never by a guess at which page sent it. */
const pageIds = new WeakMap<Page, string>();
let pageSeq = 0;
function pageIdOf(p: Page): string {
  let id = pageIds.get(p);
  if (!id) { id = `${WORKER}.p${++pageSeq}`; pageIds.set(p, id); }
  return id;
}

type Handler = (route: Route, request: Request) => unknown;
type RouteFn = (url: unknown, handler: Handler, options?: unknown) => Promise<void>;
type UnrouteFn = (url: unknown, handler?: Handler) => Promise<void>;

/** A request's own id — given at its `request` event (R389 probe: the route
 *  ALWAYS sees a request after that event; an id first given at the route is
 *  written as such and judged by the replay). */
function idFor(ids: WeakMap<Request, string>, r: Request, ctx: string, at: "request" | "route"): string {
  let id = ids.get(r);
  if (id) return id;
  id = `${WORKER}.${++reqSeq}`;
  ids.set(r, id);
  const u = new URL(r.url());
  const from = r.redirectedFrom();
  let sw: boolean;
  try { sw = r.serviceWorker() !== null; } catch { sw = false; }
  // the page that sent it — none for a service worker's request, or one
  // issued before its frame exists (Playwright throws there)
  let page: string | null;
  try { page = pageIdOf(r.frame().page()); } catch { page = null; }
  write({ k: "req", ctx, id, at, method: r.method(), host: u.host, path: recordedPath(u),
          qkeys: [...new Set(u.searchParams.keys())].sort(), type: r.resourceType(), sw, page,
          from: from ? idFor(ids, from, ctx, at) : null, ...project(r.method(), u) });
  return id;
}

function wrapRoute(route: Route, id: string): Route {
  const req = route.request();
  // a spec's own headers REPLACE the request's, as in Playwright (a spec may
  // drop one); only the id is added — without them the request's own go on
  const headers = (own: Record<string, string> | undefined, value: string) => ({ ...(own ?? req.headers()), [REQ_HEADER]: value });
  // a spec that rewrites the request (Codex R393 VM-I29, R394): WHETHER it
  // changed is decided here, where both URLs are at hand — a change of the
  // query alone too —, and only that and the target's safe projection go to
  // the record (method, host, masked path, route, variant), never a value;
  // the same URL passed on is no rewrite (the control)
  const to = (o?: { url?: string; method?: string }) => {
    if (!o || (o.url === undefined && o.method === undefined)) return {};
    const u = new URL(o.url ?? req.url(), req.url());
    const method = o.method ?? req.method();
    if (u.href === new URL(req.url()).href && method === req.method()) return {};
    const p = project(method, u);
    return { to: { changed: true, method, host: u.host, path: recordedPath(u), route: p.route, variant: p.variant } };
  };
  return new Proxy(route, {
    get(target, prop, receiver) {
      switch (prop) {
        case "fulfill":
          return async (o?: Parameters<Route["fulfill"]>[0]) => {
            const status = o?.status ?? (o?.response ? o.response.status() : 200);
            write({ k: "act", id, act: "fulfill", status, response: o?.response !== undefined });
            return target.fulfill(o);
          };
        case "continue":
          return async (o?: Parameters<Route["continue"]>[0]) => {
            write({ k: "act", id, act: "continue", ...to(o) });
            return target.continue({ ...(o ?? {}), headers: headers(o?.headers, `req:${id}`) });
          };
        case "fallback":
          return async (o?: Parameters<Route["fallback"]>[0]) => {
            write({ k: "act", id, act: "fallback", ...to(o) });
            return target.fallback(o);
          };
        case "abort":
          return async (code?: string) => {
            write({ k: "act", id, act: "abort" });
            return target.abort(code);
          };
        case "fetch":
          return async (o?: Parameters<Route["fetch"]>[0]) => {
            const op = `${WORKER}.f${++fetchSeq}`;
            write({ k: "act", id, act: "fetch", op, ...to(o) });
            const resp = await target.fetch({ ...(o ?? {}), headers: headers(o?.headers, `fetch:${op}`) });
            write({ k: "fetched", id, op, status: resp.status() });
            return resp;
          };
        default: {
          const v = Reflect.get(target, prop, receiver);
          return typeof v === "function" ? v.bind(target) : v;
        }
      }
    },
  });
}

/** Two route patterns are the same registration's when Playwright would
 *  match them alike: the same string, a RegExp of the same source and flags,
 *  the same predicate. */
const sameUrl = (a: unknown, b: unknown) => a === b ||
  (a instanceof RegExp && b instanceof RegExp && a.source === b.source && a.flags === b.flags);

/** Wrap `route` / `unroute` of a page or a context: each spec handler gets
 *  the wrapped Route; entering it is recorded (a handler that never acts is
 *  "held"). Each REGISTRATION gets its own wrapper, kept per target with its
 *  url (Codex R393 VM-I31: one wrapper per handler lost the first url of a
 *  handler registered twice), so `unroute(url, handler)` removes exactly the
 *  routes it removed before and `unroute(url)` all of that url. */
function wrapRouting(target: Page | BrowserContext, scope: "page" | "context", ids: WeakMap<Request, string>, ctx: string): void {
  const route = target.route.bind(target) as unknown as RouteFn;
  const unroute = target.unroute.bind(target) as unknown as UnrouteFn;
  const regs: Array<{ url: unknown; handler: Handler; wrapped: Handler }> = [];
  (target as unknown as { route: RouteFn }).route = (url, handler, options) => {
    const wrapped: Handler = (r, request) => {
      const id = idFor(ids, request, ctx, "route");
      write({ k: "act", id, act: "handler", scope });
      return handler(wrapRoute(r, id), request);
    };
    regs.push({ url, handler, wrapped });
    return route(url, wrapped, options);
  };
  (target as unknown as { unroute: UnrouteFn }).unroute = async (url, handler) => {
    if (!handler) {
      for (let i = regs.length - 1; i >= 0; i--) if (sameUrl(regs[i].url, url)) regs.splice(i, 1);
      return unroute(url);
    }
    const mine = regs.filter(x => sameUrl(x.url, url) && x.handler === handler);
    if (mine.length === 0) return unroute(url, handler);
    for (const x of mine) {
      regs.splice(regs.indexOf(x), 1);
      await unroute(url, x.wrapped);
    }
  };
}

/** How long marking a closing page may take: a page held by a dialog or a
 *  paused script never answers — it closes unmarked, and a beacon of it that
 *  reaches the mock without its id stays a finding. */
const MARK_MS = 1_000;

/** Mark every later `sendBeacon` AND keepalive POST to a string or URL
 *  target of a page `e2e_beacon=<nonce>.<n>`, in one count — the nonce, or
 *  null for a page that is closed, not an http page, or did not answer in
 *  MARK_MS. A `Request` input passes unmarked, and so does a request started
 *  before the mark (no caller of the app sends either at a close today,
 *  Codex R719). A keepalive POST outlives its page like a beacon: the
 *  telemetry's flush (ws/telemetry.ts — its 2 s timer, or its 32-event
 *  threshold, which the leaving message itself can reach; the log does not
 *  say which) reached the mock id-less and unmarked at a page.close() —
 *  merge gate mg-beacon2, 2026-12-19. Any other fetch keeps its URL. One wrapper each per document; a second call gives them a new
 *  nonce and counts from 1 again. Firefox's `unloadInContext` (e2e/test.ts)
 *  wraps `sendBeacon` too, with the same query key, and then leaves the app's
 *  document with `page.goto` — the wrapped one, so this wrapper goes on the
 *  same document AFTER the Firefox one: this one is the OUTER wrapper, the
 *  Firefox wrapper sets the key last, its mark wins and its receipts hold
 *  (Fable, 2026-12-20). The beacon's nonce of this mark is written and never
 *  arrives, which the replay accepts; a keepalive POST, which only this
 *  wrapper marks, keeps this mark. Were the order ever reversed, this mark
 *  would replace the Firefox one and the unload's receipts would name a mark
 *  that never arrived (loud, never covered). */
export async function markUnloadBeacons(page: Page): Promise<string | null> {
  if (page.isClosed() || !/^https?:/.test(page.url())) return null;
  const nonce = randomUUID();
  const marked = page.evaluate((n) => {
    const w = window as unknown as { __e2eBeaconSend?: Navigator["sendBeacon"]; __e2eKeepaliveFetch?: typeof fetch;
                                     __e2eBeaconNonce: string; __e2eBeaconN: number };
    const marked = (url: string | URL) => {
      const u = new URL(String(url), location.href);
      u.searchParams.set("e2e_beacon", `${w.__e2eBeaconNonce}.${++w.__e2eBeaconN}`);
      return u.href;
    };
    if (!w.__e2eBeaconSend) {
      const send = navigator.sendBeacon.bind(navigator);
      w.__e2eBeaconSend = send;
      navigator.sendBeacon = (url: string | URL, data?: BodyInit | null) => send(marked(url), data);
    }
    if (!w.__e2eKeepaliveFetch) {
      const f = window.fetch.bind(window);
      w.__e2eKeepaliveFetch = f;
      window.fetch = (input: RequestInfo | URL, init?: RequestInit) =>
        init?.keepalive && (init.method ?? "GET").toUpperCase() === "POST" && !(input instanceof Request)
          ? f(marked(input), init) : f(input, init);
    }
    w.__e2eBeaconNonce = n;
    w.__e2eBeaconN = 0;
  }, nonce).then(() => nonce, () => null);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<null>(res => { timer = setTimeout(() => res(null), MARK_MS); });
  try { return await Promise.race([marked, late]); } finally { clearTimeout(timer); }
}

const marksOf = async (pages: Page[]): Promise<string[]> =>
  (await Promise.all(pages.map(markUnloadBeacons))).filter((n): n is string => n !== null);

/** Write the closing mark of a context, its service workers and the beacon
 *  nonces of its pages, then close it. */
async function closeMarked(context: BrowserContext, ctx: string, close: () => Promise<void>): Promise<void> {
  const beacons = await marksOf(context.pages());
  write({ k: "closing", ctx, sw: context.serviceWorkers().length, beacons });
  await close();
}

/** Instrument a context of a test attempt — once; its pages as they come. */
export async function instrument(context: BrowserContext, origin: HttpOrigin, how: "fixture" | "new"): Promise<void> {
  if (instrumented.has(context)) return;
  instrumented.add(context);
  const ctx = `${WORKER}.c${++ctxSeq}`;
  const ids = new WeakMap<Request, string>();
  write({ k: "ctx", ctx, how, ...origin });
  context.on("request", (r) => { idFor(ids, r, ctx, "request"); });
  context.on("requestfinished", (r) => {
    const id = idFor(ids, r, ctx, "request");
    void r.response().then((resp) => write({ k: "end", id, transport: "finished", status: resp?.status() ?? null }),
                            () => write({ k: "end", id, transport: "finished", status: null }));
  });
  context.on("requestfailed", (r) => write({ k: "end", id: idFor(ids, r, ctx, "request"), transport: "failed",
                                             error: r.failure()?.errorText ?? null }));
  // the catch-all FIRST: routes run last-registered first, so every spec
  // handler (and its fallback) comes before it
  await context.route(() => true, async (route) => {
    const id = idFor(ids, route.request(), ctx, "route");
    write({ k: "act", id, act: "catch-all" });
    await route.continue({ headers: { ...route.request().headers(), [REQ_HEADER]: `req:${id}` } });
  });
  wrapRouting(context, "context", ids, ctx);
  const pageWrap = (p: Page) => {
    if (wrappedPages.has(p)) return;
    wrappedPages.add(p);
    wrapRouting(p, "page", ids, ctx);
    // a spec's page.close(): the page's beacons marked, then the mark — it
    // names the page, whose late reads it covers (the replay's "closing")
    const pclose = p.close.bind(p);
    p.close = async (o?: Parameters<Page["close"]>[0]) => {
      const beacons = await marksOf([p]);
      write({ k: "pageclosing", ctx, page: pageIdOf(p), beacons });
      return pclose(o);
    };
    // a spec's reload or goto leaves the page's document too, and its unload
    // beacon can reach the mock past the routes (merge gate mg-joint3,
    // 2026-12-20: the reload's POST /telemetry, id-less and unmarked at the
    // page's later close): its beacons are marked first. Such a mark names
    // beacons only — the page lives on, so it covers no read.
    const leave = async (nav: "reload" | "goto") => {
      const beacons = await marksOf([p]);
      if (beacons.length) write({ k: "pageclosing", ctx, page: pageIdOf(p), beacons, nav });
    };
    const reload = p.reload.bind(p);
    p.reload = async (o?: Parameters<Page["reload"]>[0]) => { await leave("reload"); return reload(o); };
    const goto = p.goto.bind(p);
    p.goto = async (url: string, o?: Parameters<Page["goto"]>[1]) => { await leave("goto"); return goto(url, o); };
  };
  context.pages().forEach(pageWrap);
  context.on("page", pageWrap);
  // a page a spec opens is wrapped before the spec can route on it
  const newPage = context.newPage.bind(context);
  context.newPage = async () => { const p = await newPage(); pageWrap(p); return p; };
  const close = context.close.bind(context);
  context.close = (o?: Parameters<BrowserContext["close"]>[0]) => closeMarked(context, ctx, () => close(o));
}
