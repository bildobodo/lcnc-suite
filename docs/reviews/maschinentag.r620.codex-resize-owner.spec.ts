import { test, expect, unloadOwnPage, type Page } from "./test";
import { ctl, MOCK } from "./ctl";

// The camera picture (CAM, plan v1 §3 + v2 §5 + v3 §3, Codex R546–R550),
// against the mock's /camera routes and their connection LEDGER: a close,
// a minimize and a pagehide END the image request at the server (the kiosk
// kept a request alive, D3); every open is a NEW request with its own id;
// the one line over the feed follows the precedence of cameraView.ts —
// final states, this request lost, the status unknown, the source, this
// open's own evidence — and the retries are bounded and bound to the open.
// Mouse and keyboard only (the Firefox core runs it under BiDi).

interface Entry { n: number; viewer: string | null; opened_at: number; ended_at: number | null; sent: number; status: number }
interface Cam { ledger: Entry[]; statusLog: { viewer: string | null; at: number }[] }

const cam = async (op: Record<string, unknown> = {}): Promise<Cam> => (await ctl({ op: "camera", ...op })) as Cam;
const ledger = async () => (await cam()).ledger;
const open = (l: Entry[]) => l.filter(e => e.ended_at === null && e.status === 200);

const pip = (page: Page) => page.locator(".cameraPip");
const line = (page: Page) => page.locator(".cameraPip [data-camera-line]");
const feed = (page: Page) => page.locator(".cameraPip img.pipFeed");
const LINES = {
  lost: "Camera stream lost — retrying",
  unknown: "Camera status unknown",
  reconnecting: "Camera not answering — reconnecting",
  stuck: "Camera source stuck — restart LinuxCNC",
  unconfigured: "No camera configured",
  off: "Camera off",
};

async function openApp(page: Page) {
  await ctl({ op: "reset" });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(MOCK);
  await expect(page.locator("input.setupInput").first()).toBeVisible();
}

/** The PiP visible (the toggle may already show it: the setting is shared).
 *  Whether it clicked: Show saves the camera section (`pipVisible`). */
async function showCamera(page: Page): Promise<boolean> {
  const show = page.getByRole("button", { name: "Show camera", exact: true });
  const hide = page.getByRole("button", { name: "Hide camera", exact: true });
  await expect(show.or(hide)).toBeVisible();
  const clicked = await show.isVisible();
  if (clicked) await show.click();
  await expect(pip(page)).toBeVisible();
  // the server's settings are in: a layout dragged before them would be lost
  await expect(pip(page)).toHaveAttribute("data-settings-ready", "");
  return clicked;
}

/** The layout specs: the Show's own save is out before a gesture — under
 *  load a gesture ends past the save's 300 ms debounce and its save comes
 *  SEPARATELY, after the Show's (round gate 2026-12-07: the corner drag's
 *  save, still to come at the test's clear, was taken for A). */
async function shownAndSaved(page: Page) {
  if (!(await showCamera(page))) return;
  await expect.poll(async () => (((await ctl({ op: "lastCmds" })) as { cmds?: { cmd?: string; section?: string; data?: { pipVisible?: unknown } }[] }).cmds ?? [])
    .some(c => c.cmd === "save_settings" && c.section === "camera" && c.data?.pipVisible === true), { message: "the Show saved" }).toBe(true);
}

// ── The card is THIS tab's (cameraCard.ts, operator 2026-12-08) ──────────
// Its place, size and open state are read from the device's stored section
// once per page load and never follow another tab, a reconnect or a remount;
// a change of the tab stores its whole card; the tab's own device reset is
// the one later take. The cross-tab follow was never wanted, only "never
// off-screen". A negative ("never moved") is read after a SIGNAL that came
// in the same frame or after it on the one socket: an overlay field the card
// does follow (Settings › Camera), or a later section's visible effect.

/** The whole camera section as the server holds it (the fallback's overlay). */
const CAM = { showCrosshair: true, showCircle: true, showGrid: false, circleRadius: 50, gridSpacing: 50,
              overlayOpacity: 0.8, overlayColor: "#00ff00", pipX: -1, pipY: -1, pipWidth: 320, pipHeight: 240, pipVisible: false };
const ALL_ON = { probing: true, toolsetter: true, surfaceMap: true, camera: true, macros: true, gamepad: true };
/** The card's place in the viewer and its picture's size. */
const cardBox = (page: Page) => page.evaluate(() => {
  const card = document.querySelector(".cameraPip") as HTMLElement;
  const box = card.parentElement!.getBoundingClientRect(), r = card.getBoundingClientRect();
  const content = (card.querySelector(".pipContent") as HTMLElement).getBoundingClientRect();
  return { left: Math.round(r.left - box.left), top: Math.round(r.top - box.top), w: Math.round(r.width), h: Math.round(content.height) };
});
/** The overlay's lines: the crosshair's two, more with the grid on. */
const overlayLines = (page: Page) => page.locator(".cameraPip .pipOverlay line").count();
const savedCamera = async () => ((await ctl({ op: "lastCmds" }) as { cmds?: { cmd?: string; section?: string; data?: Record<string, unknown> }[] }).cmds ?? [])
  .filter(c => c.cmd === "save_settings" && c.section === "camera").map(c => c.data!);
async function dragBy(page: Page, dx: number, dy: number) {
  const h = (await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  await page.mouse.move(h.x + 20, h.y + h.height / 2);
  await page.mouse.down();
  await page.mouse.move(h.x + 20 + dx, h.y + h.height / 2 + dy, { steps: 8 });
  await page.mouse.up();
}
const frames = (page: Page) => page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
/** The tab's own save has landed and everything before it is handled: its
 *  save reached the mock, then a later section's change (the theme) shows —
 *  one socket, in order. A foreign state sent while the tab's own save still
 *  waits in its debounce is overwritten by that save in the mock (the real
 *  gateway would refuse it as stale — its base revision is taken at the
 *  change): no test of anything. */
async function ownSaveLanded(page: Page, pred: (c: Record<string, unknown>) => boolean, theme: "light" | "dark") {
  await expect.poll(async () => (await savedCamera()).some(pred), { message: "the tab's own save reached the server" }).toBe(true);
  await ctl({ op: "foreignSave", section: "display", data: { theme } });
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
}



// Mirror the two-pointer case: resize owns the gesture, head is ignored.
for (const release of ["head first", "resize first"]) {
 test(`R620 resize owns overlap, ${release}`, async ({page,context})=>{
  await openApp(page); await shownAndSaved(page);
  await ownSaveLanded(page,c=>c.pipVisible===true,"dark");
  await ctl({op:"clearCmds"});
  await page.evaluate(()=>{
   (window as any).__events=[];
   for(const type of ["pointerdown","pointerup","pointercancel","lostpointercapture","pointermove"])
    window.addEventListener(type,(e:Event)=>{
     const p=e as PointerEvent;
     (window as any).__events.push({type,target:(e.target as Element)?.className,id:p.pointerId,buttons:p.buttons,trusted:p.isTrusted});
    },true);
  });
  const cdp=await context.newCDPSession(page);
  const h=(await page.locator(".cameraPip .pipDragHandle").boundingBox())!;
  const g=(await page.locator(".cameraPip .pipResize").boundingBox())!;
  let grip={id:10,x:g.x+g.width/2,y:g.y+g.height/2,radiusX:1,radiusY:1,force:1};
  let head={id:20,x:h.x+100,y:h.y+h.height/2,radiusX:1,radiusY:1,force:1};
  const before=await cardBox(page);
  await cdp.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[grip]});
  await cdp.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[grip,head]});
  grip={...grip,x:grip.x-20,y:grip.y-30}; head={...head,x:head.x-80,y:head.y-40};
  await cdp.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:[grip,head]});
  await expect.poll(async()=>(await cardBox(page)).h).toBe(before.h-30);
  const resized=await cardBox(page);
  expect(resized.left).toBe(before.left); expect(resized.top).toBe(before.top); expect(resized.w).toBe(before.w-20);
  if(release==="head first"){
   await cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[head]});
   grip={...grip,y:grip.y-20};
   await cdp.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:[grip]});
   await expect.poll(async()=>(await cardBox(page)).h).toBe(before.h-50);
  }else{
   await cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[grip]});
   head={...head,x:head.x-40};
   await cdp.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:[head]});
   await frames(page); expect(await cardBox(page)).toEqual(resized);
  }
  await cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
  const ended=await cardBox(page);
  await expect.poll(async()=>(await savedCamera()).some(c=>Math.round(Number(c.pipHeight))===ended.h)).toBe(true);
  for(const selector of [".pipDragHandle",".pipResize"]){
   const b=(await page.locator(".cameraPip "+selector).boundingBox())!;
   await page.mouse.move(b.x+b.width/2,b.y+b.height/2);
   await frames(page); expect(await cardBox(page)).toEqual(ended);
  }
  console.log("R620_RESIZE " + JSON.stringify({release,before,resized,ended,after:await cardBox(page),events:await page.evaluate(()=>(window as any).__events)}));
 });
}
