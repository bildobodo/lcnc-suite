import { test, expect, type Page, type BrowserContext } from './test';
import { encode } from '@msgpack/msgpack';
import { ctl } from './ctl';
import { openLayout, PROFILES, VIEWPORTS } from './layout-fixtures';
import { fulfillPreview, publishFile, routeText, loadOf } from './programFixture';

async function prepare(page:Page,context:BrowserContext) {
  const file='/r586.ngc';
  const body=Buffer.from(encode({file,preview_schema:11,feed:[[0,0,-1],[30,0,-1],[30,30,-1]],
    feed_lines:[1,2,3],feed_seq:[1,2,3],feed_tcum:new Uint8Array(new Float32Array([0,200,400]).buffer),
    rapid:[],violations:[],violations_total:0}));
  await context.route(/\/preview(\?|$)/,r=>fulfillPreview(r,{contentType:'application/octet-stream',body}));
  await routeText(context,'G1 X0 Y0 Z-1 F1000\nG1 X30\nG1 Y30\nM2\n');
  await openLayout(page,PROFILES[0]!,VIEWPORTS.find(v=>v.name==='desktop')!);
  await ctl({op:'status_delta',data:{active_file:file,is_enabled:false,enabled:false,
    g5x_offset:[0,0,0,0,0,0,0,0,0],g92_offset:[0,0,0,0,0,0,0,0,0],tool_offset:[0,0,0,0,0,0,0,0,0],
    rotation_xy:0,joint_pos:[0,0,0],actual_position:[0,0,0]}});
  await publishFile(file,586);
  const basis=()=>page.evaluate(()=>window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async()=>!!(await basis())?.drawn).toBe(true);
  await expect.poll(async()=>(await basis())?.stale).toBe(false);
  const program_id=loadOf(file).id;
  const bar=page.locator('.viewerPane .scrubBar');
  const sim=bar.getByRole('checkbox',{name:'Sim',exact:true});
  const fail=async()=>{
    await ctl({op:'status_delta',data:{},envelope:{preview_refresh:null,preview_failed:{program_id,
      file:'r586.ngc',why:'cap',detail:'path over 2000 segments',job:7}}});
    await expect(page.locator('.statusBanner .bannerContent')).toContainText('Preview stopped');
    await expect.poll(async()=>(await basis())?.stale).toBe(true);
  };
  return {file,program_id,basis,bar,sim,fail};
}

test('R586: a failed refresh stops a simulation already playing',async({page,context},info)=>{
  const f=await prepare(page,context);
  await f.sim.check();
  await f.bar.getByTitle('Play the program through the machine model',{exact:true}).click();
  const slider=f.bar.locator('.sliderInput');
  await expect.poll(async()=>Number(await slider.inputValue())).toBeGreaterThan(0);
  await f.fail();
  const first=Number(await slider.inputValue());
  await page.waitForTimeout(500);
  const last=Number(await slider.inputValue());
  const checked=await f.sim.isChecked();
  const pauseShown=await f.bar.getByTitle('Pause playback',{exact:true}).count();
  await info.attach('running-after-failure',{body:JSON.stringify({first,last,checked,pauseShown,basis:await f.basis()}),contentType:'application/json'});
  expect.soft(checked,'no simulation of a known failed publication').toBe(false);
  expect.soft(last,'the old playback must stop').toBeLessThanOrEqual(first);
});

test('R586: allowing a retry does not validate the old publication',async({page,context},info)=>{
  const f=await prepare(page,context);
  await f.fail();
  await expect(f.sim).toBeDisabled();
  // Real backend retry-state.py: operator request clears failed_attempt,
  // sets reparse_pending, but no refresh/publication yet. A held writer can
  // keep it in this state; there is still only publication 586.
  await ctl({op:'status_delta',data:{},envelope:{preview_failed:null,preview_refresh:null,
    preview_wait:{program_id:f.program_id,file:'r586.ngc',reasons:['held:tool_table_file'],last_end:{job:7,why:'failed:cap'}}}});
  await expect(page.locator('.statusBanner .bannerContent')).not.toContainText('Preview stopped');
  await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
  const state=await f.basis();
  const disabled=await f.sim.isDisabled();
  await info.attach('retry-before-publication',{body:JSON.stringify({state,disabled}),contentType:'application/json'});
  expect.soft(state?.stale,'retry permission is no replacement publication').toBe(true);
  expect.soft(disabled,'no simulation until a matching successful result').toBe(true);
});
