import { test, expect, type Page } from "./test";
import { readFileSync } from "node:fs";
import { ctl } from "./ctl";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";
import { cameraStands, framesDrawn } from "./viewerSettle";

const MODEL = new URL("../../examples/sim_config/machine-5axis-xyzac/", import.meta.url);
const machine = JSON.parse(readFileSync(new URL("machine.json", MODEL), "utf8"));
interface ReachDelivery {
  requests: Array<{ id: number; shift: number }>;
  held: Array<{ id: number; deliver(vertical: boolean): void }>;
  release(id: number, vertical: boolean): void;
}
declare global { interface Window { __reachDelivery: ReachDelivery } }

const direction = (page: Page, axis: "dx" | "dy") => page.evaluate(a =>
  Math.abs(window.__viewerDiag?.projectRole?.("reach")?.[a] ?? 0), axis);

test("a reach reply from the old model cannot replace the new model's envelope", async ({ page, context }) => {
  test.setTimeout(90_000);
  await page.addInitScript(() => {
    const p: ReachDelivery = { requests: [], held: [], release(id, vertical) {
      const at = this.held.findIndex(m => m.id === id);
      if (at < 0) throw new Error(`reach reply ${id} was not held`);
      this.held.splice(at, 1)[0]!.deliver(vertical);
    } };
    window.__reachDelivery = p;
    const Real = window.Worker;
    window.Worker = class extends Real {
      constructor(url: string | URL, options?: WorkerOptions) {
        super(url, options);
        if (!String(url).includes("reachWorker")) return;
        let receiver: ((this: Worker, ev: MessageEvent) => unknown) | null = null;
        // Keep the real worker and real request/reply IDs. Only delivery is
        // held; distinct tiny soups make stale adoption observable in the scene.
        Object.defineProperty(this, "onmessage", {
          get: () => receiver,
          set: (next: typeof receiver) => { receiver = next; },
        });
        this.addEventListener("message", ev => {
          const data = ev.data as { id: number; error?: string };
          if (data.error) throw new Error(data.error);
          p.held.push({ id: data.id, deliver: vertical => {
            const roomLines = new Float32Array(vertical ? [0, 0, -100, 0, 100, -100] : [0, 0, -100, 100, 0, -100]);
            receiver?.call(this, { data: { ...ev.data, roomLines, partLines: null } } as MessageEvent);
          } });
        });
      }
      postMessage(message: unknown, transfer?: Transferable[] | StructuredSerializeOptions): void {
        const m = message as { id?: number; jointLimits?: unknown; machine?: { groups?: Array<{ id: string; translate?: number[] }> } };
        if (m.jointLimits && m.id !== undefined) p.requests.push({ id: m.id,
          shift: m.machine?.groups?.find(g => g.id === "frame")?.translate?.[0] ?? NaN });
        if (Array.isArray(transfer)) super.postMessage(message, transfer);
        else super.postMessage(message, transfer);
      }
    } as typeof Worker;
  });
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  const init = (shift: number) => ({ units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"],
    parts: machine.parts, groups: machine.groups.map((g: { id: string; translate?: number[] }) =>
      g.id === "frame" ? { ...g, translate: [shift, 0, -500] } : g),
    kinematics: machine.kinematics, workGroup: machine.workGroup, toolGroup: machine.toolGroup,
    machine_bounds: { origin: [-250, -200, -400], size: [500, 400, 400] } });
  await ctl({ op: "setViewerInit", data: init(0) });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready
    ? window.__viewerDiag.getAppearance?.().parts.length ?? 0 : 0), { timeout: 30_000 }).toBe(machine.parts.length);
  const status = (x: number, shown = 0) => ctl({ op: "status_delta", data: {
    joint_pos: [0, 0, -200, 0, 0], actual_position: [0, 0, -200, 0, 0], work_pos: [shown, 0, -200, 0, 0],
    tool_number: 13, tool_length: 65, tool_table_z: 65, tool_diameter: 6,
    tool_offset: [0, 0, 65, 0, 0, 0, 0, 0, 0],
    joint_limits: [[-250, x], [-200, 200], [-400, 0], [-110, 110], [-360, 360]], kins_type: 0,
  } });
  const held = () => page.evaluate(() => window.__reachDelivery.held.map(m => m.id));
  await status(250);
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { viewer: { layers: { reachRoom: true, reachPart: false } } } } });
  await page.evaluate(() => window.__viewerDiag!.setView!("z+"));
  await cameraStands(page, [0, 0, 1]);
  // A reply from setup may already be held when the initial status changes
  // its inputs. Deliver the current request until the positive control draws.
  let first = 0;
  await expect.poll(async () => {
    const delivered = await page.evaluate(() => {
      const p = window.__reachDelivery, latest = p.requests.at(-1);
      if (latest?.shift === 0 && p.held.some(m => m.id === latest.id)) {
        p.release(latest.id, false);
        return latest.id;
      }
      return 0;
    });
    if (delivered) first = delivered;
    await framesDrawn(page);
    return direction(page, "dx");
  }, { timeout: 30_000, message: "positive control: delivered room envelope is drawn" }).toBeGreaterThan(0.95);
  expect(first).toBeGreaterThan(0);

  // Codex R886 MT-I410: other limits, and back before their reply — no new
  // request is needed, the outline drawn is the right one again. X tells that
  // the page has the limits back.
  await status(251);
  await expect.poll(async () => (await held()).some(id => id > first)).toBe(true);
  const passed = (await held()).at(-1)!;
  await status(250, 7);
  await expect(page.locator(".hudWork[data-pos-axis='0']")).toHaveText(/7\.000/);
  await page.evaluate(id => window.__reachDelivery.release(id, true), passed);
  await framesDrawn(page);
  expect(await direction(page, "dx"), "the reply for limits that are gone again is not drawn").toBeGreaterThan(0.95);
  expect(await direction(page, "dy")).toBeLessThan(0.05);

  await status(251);
  await expect.poll(async () => (await held()).some(id => id > passed), { message: "the same limits are asked for again" }).toBe(true);
  const old = (await held()).at(-1)!;
  await ctl({ op: "setViewerInit", data: init(35) });
  // A rebuild may issue more than one new-model request (core groups and
  // defaults). Deliver its current reply only after the scene is ready;
  // keep the old-model reply held throughout this positive control.
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready)).toBe(true);
  await page.evaluate(() => window.__viewerDiag!.setView!("z+"));
  await cameraStands(page, [0, 0, 1]);
  await expect.poll(async () => {
    await page.evaluate(oldId => {
      const p = window.__reachDelivery, latest = p.requests.at(-1);
      if (latest?.shift === 35 && latest.id > oldId && p.held.some(m => m.id === latest.id)) {
        p.release(latest.id, true);
      }
    }, old);
    await framesDrawn(page);
    return direction(page, "dy");
  }, { timeout: 30_000, message: "new model's current reply is drawn" }).toBeGreaterThan(0.95);
  await page.evaluate(id => window.__reachDelivery.release(id, false), old);
  await framesDrawn(page);
  expect(await direction(page, "dy"), "the late old-model reply cannot overwrite the new envelope").toBeGreaterThan(0.95);
  expect(await direction(page, "dx")).toBeLessThan(0.05);
  await ctl({ op: "reset" });
});
