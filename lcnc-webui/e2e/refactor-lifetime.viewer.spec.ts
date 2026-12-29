import { test, expect, type Page } from "./test";
import { readFileSync } from "node:fs";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";

const MODEL = new URL("../../examples/sim_config/machine-5axis-xyzac/", import.meta.url);
const machine = JSON.parse(readFileSync(new URL("machine.json", MODEL), "utf8"));

interface LifetimeProbe {
  hold: boolean;
  held: Map<number, () => void>;
  events: Array<{ kind: string; url: string }>;
  release(): void;
}
declare global { interface Window { __lifetimeProbe: LifetimeProbe } }

const reachEvents = (page: Page, kind: string) => page.evaluate(k =>
  window.__lifetimeProbe.events.filter(e => e.kind === k && e.url.includes("reachWorker")).length, kind);

test("a pending reach debounce belongs to the mounted viewer, including its teardown", async ({ page, context }) => {
  test.setTimeout(90_000);
  await page.addInitScript(() => {
    const p: LifetimeProbe = { hold: false, held: new Map(), events: [], release() {
      const jobs = [...this.held]; this.held.clear();
      for (const [id, run] of jobs) { clear(id); run(); }
    } };
    window.__lifetimeProbe = p;
    const later = window.setTimeout.bind(window), clear = window.clearTimeout.bind(window);
    window.setTimeout = ((fn: TimerHandler, ms?: number, ...args: unknown[]) => {
      if (p.hold && ms === 500 && typeof fn === "function") {
        const id = later(() => { throw new Error("held debounce was not released by the test"); }, 60_000);
        p.held.set(id, () => fn(...args));
        return id;
      }
      return later(fn, ms, ...args);
    }) as typeof window.setTimeout;
    window.clearTimeout = ((id?: number) => { if (id !== undefined) p.held.delete(id); clear(id); }) as typeof window.clearTimeout;
    const Real = window.Worker;
    window.Worker = class extends Real {
      private url: string;
      constructor(url: string | URL, options?: WorkerOptions) {
        super(url, options); this.url = String(url);
        p.events.push({ kind: "create", url: this.url });
        this.addEventListener("message", () => p.events.push({ kind: "reply", url: this.url }));
      }
      postMessage(message: unknown, transfer?: Transferable[] | StructuredSerializeOptions): void {
        p.events.push({ kind: "post", url: this.url });
        if (Array.isArray(transfer)) super.postMessage(message, transfer);
        else super.postMessage(message, transfer);
      }
      terminate() { p.events.push({ kind: "terminate", url: this.url }); super.terminate(); }
    } as typeof Worker;
  });
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  await ctl({ op: "setViewerInit", data: { units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"],
    parts: machine.parts, groups: machine.groups, kinematics: machine.kinematics,
    workGroup: machine.workGroup, toolGroup: machine.toolGroup,
    machine_bounds: { origin: [-250, -200, -400], size: [500, 400, 400] } } });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready
    ? window.__viewerDiag.getAppearance?.().parts.length ?? 0 : 0), { timeout: 30_000 }).toBe(machine.parts.length);
  const status = (xMax: number) => ctl({ op: "status_delta", data: {
    joint_pos: [0, 0, -200, 0, 0], actual_position: [0, 0, -200, 0, 0],
    tool_number: 13, tool_length: 65, tool_table_z: 65, tool_diameter: 6,
    tool_offset: [0, 0, 65, 0, 0, 0, 0, 0, 0],
    joint_limits: [[-250, xMax], [-200, 200], [-400, 0], [-110, 110], [-360, 360]], kins_type: 0,
  } });
  await status(250);
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { viewer: { layers: { reachPart: true } } } } });
  await expect.poll(() => reachEvents(page, "reply"), { timeout: 30_000 }).toBeGreaterThan(0);

  // Positive control: this held timer really asks the live viewer's reach
  // worker for the changed input. No fixed sleep substitutes for delivery.
  await page.evaluate(() => { window.__lifetimeProbe.hold = true; });
  const before = await reachEvents(page, "post");
  await status(251);
  await expect.poll(() => page.evaluate(() => window.__lifetimeProbe.held.size)).toBeGreaterThan(0);
  await page.evaluate(() => window.__lifetimeProbe.release());
  await expect.poll(() => reachEvents(page, "post")).toBeGreaterThan(before);

  await status(252);
  await expect.poll(() => page.evaluate(() => window.__lifetimeProbe.held.size)).toBeGreaterThan(0);
  const made = await reachEvents(page, "create");
  await page.evaluate(() => {
    const app = (document.getElementById("app") as unknown as { __vue_app__?: { unmount(): void } }).__vue_app__;
    if (!app) throw new Error("Vue root not found");
    app.unmount();
  });
  expect(await reachEvents(page, "terminate"), "teardown ended the existing reach worker").toBe(made);
  await page.evaluate(() => window.__lifetimeProbe.release());
  expect(await reachEvents(page, "create"), "no reach worker may be born after its viewer was torn down").toBe(made);
});
