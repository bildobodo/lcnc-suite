import { test, expect, type Page } from "./test";
import { readFileSync } from "node:fs";
import { ctl } from "./ctl";
import { framesDrawn, topViewStands } from "./viewerSettle";
import { LABEL_ROW_PX } from "../src/viewer/pointMarker";
import { openLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";

const SET_UP = {
  touchX: 150, touchY: 0, touchZ: -300, fastFeed: 2000, slowFeed: 200, traverseFeed: 6000,
  maxZTravel: 180, retractDist: 2, spindleZeroHeight: 180,
};

const MODEL = new URL("../../examples/sim_config/machine-5axis-xyzac/", import.meta.url);
const machine = JSON.parse(readFileSync(new URL("machine.json", MODEL), "utf8"));

async function xyzacScene(page: Page, context: import("@playwright/test").BrowserContext, g30: () => object | null) {
  await context.route("**/xyzac-model/*.stl", r => r.fulfill({ contentType: "application/octet-stream",
    body: readFileSync(new URL(new URL(r.request().url()).pathname.split("/").pop()!, MODEL)) }));
  await context.route(/\/g30(\?|$)/, r => { const v = g30(); return v ? r.fulfill({ json: v }) : r.fulfill({ status: 500, body: "no parameter file" }); });
  await openLayout(page, PROFILES[1]!, VIEWPORTS.find(v => v.name === "desktop")!);
  await ctl({ op: "setViewerInit", data: { units: "mm", stl_base_url: "/xyzac-model/", axes: ["X", "Y", "Z", "A", "C"],
    parts: machine.parts, groups: machine.groups, kinematics: machine.kinematics,
    workGroup: machine.workGroup, toolGroup: machine.toolGroup } });
  await expect.poll(() => page.evaluate(() => window.__viewerDiag?.ready ? window.__viewerDiag.getAppearance?.().parts.length ?? 0 : 0),
    { timeout: 20_000 }).toBe(machine.parts.length);
  await ctl({ op: "status_delta", data: { tool_number: 13, tool_length: 65, tool_table_z: 65, tool_diameter: 6,
    tool_offset: [0, 0, 65, 0, 0, 0, 0, 0, 0], joint_pos: [150, 0, -235, 0, 0], actual_position: [150, 0, -235, 0, 0] } });
}
const QUIET = { hud: false, toolpath: false, rapids: false, bounds: false, toolpathBounds: false, groundGrid: false, workzero: false, backplot: false };

for (const three of [false,true]) test(`R594: ${three?'third label after displacement':'later label below earlier'} stays readable`,async({page,context})=>{
 test.setTimeout(90_000);
 await xyzacScene(page,context,()=>({ok:true,values:{X:150,Y:0,Z:-235,A:0,C:0},mtime_ms:1,units:'mm'}));
 await ctl({op:'raw',frame:{type:'settings_changed',settings:{toolsetter:{...SET_UP,touchZ:-235},display:{theme:'light'},viewer:{machineEdges:false,layers:{...QUIET,toolsetter:three,toolChange:true,tool:true}}}}});
 const pose=async(z:number)=>{
  await ctl({op:'status_delta',data:{tool_offset:[0,0,0,0,0,0,0,0,0],gcodes:[-1,0,170,400,490,540,800,900,940,210],joint_pos:[150,0,z,0,0],actual_position:[150,0,z,0,0]}});
  await expect.poll(()=>page.evaluate(()=>window.__viewerDiag?.getControlPoint?.()?.world[2])).toBeCloseTo(z,4);
  await framesDrawn(page);
 };
 await pose(-235);
 await page.evaluate(()=>window.__viewerDiag!.setView!('x+'));
 await expect.poll(()=>page.evaluate(()=>{const l=window.__viewerDiag?.getLabels?.();return !!l&&l.laidOut===l.total;})).toBe(true);
 await framesDrawn(page);
 const diag=()=>page.evaluate(()=>({ts:window.__viewerDiag!.getToolsetter!(),tc:window.__viewerDiag!.getToolChange!(),cp:window.__viewerDiag!.getControlPoint!()}));
 let d=await diag();
 await expect.poll(async()=>{const v=await diag();return Math.abs(v.cp!.screen!.y-v.tc!.screen!.y)}).toBeLessThan(1);
 await pose(-245);
 d=await diag();
 const pxPerMm=(d.cp!.screen!.y-d.tc!.screen!.y)/10;
 expect(pxPerMm).toBeGreaterThan(0);
 // Clear all pair history for the third-pin arrival. The lower-pair
 // case instead retains the actual history from coincidence.
 if(three) await pose(-235+100/pxPerMm);
 const delta=three?-17:15;
 await pose(-235-delta/pxPerMm);
 d=await diag();
 const separation=Math.abs(d.tc!.labelScreen!.y-d.cp!.labelScreen!.y);
 console.log('R594_STATE '+JSON.stringify({three,delta,pxPerMm,separation,...d}));
 const rect=await page.locator('canvas').first().boundingBox();
 if(rect) await page.screenshot({path:`/tmp/r594-review/${three?'third':'below'}.png`,clip:rect});
 expect(separation,'rendered text centers must leave room for their 13px text').toBeGreaterThanOrEqual(13);
});
