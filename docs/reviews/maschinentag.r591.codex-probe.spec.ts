import { test, expect, type Page, type BrowserContext } from './test';
import { encode } from '@msgpack/msgpack';
import { ctl } from './ctl';
import { openLayout, PROFILES, VIEWPORTS } from './layout-fixtures';
import { fulfillPreview, publishFile, routeText, loadOf } from './programFixture';

async function prepare(page:Page,context:BrowserContext, showInitial=true) {
  const file='/r591.ngc';
  const body=Buffer.from(encode({file,preview_schema:11,feed:[[0,0,-1],[30,0,-1],[30,30,-1]],
    feed_lines:[1,2,3],feed_seq:[1,2,3],feed_tcum:new Uint8Array(new Float32Array([0,200,400]).buffer),
    rapid:[],violations:[],violations_total:0}));
  await context.route(/\/preview(\?|$)/,r=>fulfillPreview(r,{contentType:'application/octet-stream',body}));
  await routeText(context,'G1 X0 Y0 Z-1 F1000\nG1 X30\nG1 Y30\nM2\n');
  await openLayout(page,PROFILES[0]!,VIEWPORTS.find(v=>v.name==='desktop')!);
  await ctl({op:'status_delta',data:{active_file:file,is_enabled:false,enabled:false,
    g5x_offset:[0,0,0,0,0,0,0,0,0],g92_offset:[0,0,0,0,0,0,0,0,0],tool_offset:[0,0,0,0,0,0,0,0,0],
    rotation_xy:0,joint_pos:[0,0,0],actual_position:[0,0,0]}});
  if (showInitial) await publishFile(file,586);
  const basis=()=>page.evaluate(()=>window.__viewerDiag?.getPathBasis?.());
  if (showInitial) {
    await expect.poll(async()=>!!(await basis())?.drawn).toBe(true);
    await expect.poll(async()=>(await basis())?.stale).toBe(false);
  }
  const program_id=loadOf(file).id;
  const bar=page.locator('.viewerPane .scrubBar');
  const sim=bar.getByRole('checkbox',{name:'Sim',exact:true});
  const fail=async()=>{
    await ctl({op:'status_delta',data:{},envelope:{preview_refresh:null,preview_failed:{program_id,
      file:'r591.ngc',why:'cap',detail:'path over 2000 segments',job:7,version:586},preview_invalid:{program_id,version:586}}});
    await expect(page.locator('.statusBanner .bannerContent')).toContainText('Preview stopped');
    await expect.poll(async()=>(await basis())?.stale).toBe(true);
  };
  return {file,program_id,basis,bar,sim,fail,body};
}

test('R591: a failed refresh stops a simulation already playing',async({page,context},info)=>{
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

test('R591: allowing a retry does not validate the old publication',async({page,context},info)=>{
  const f=await prepare(page,context);
  await f.fail();
  await expect(f.sim).toBeDisabled();
  // Real backend retry-state.py: operator request clears failed_attempt,
  // sets reparse_pending, but no refresh/publication yet. A held writer can
  // keep it in this state; there is still only publication 586.
  await ctl({op:'status_delta',data:{},envelope:{preview_failed:null,preview_refresh:null,
    preview_wait:{program_id:f.program_id,file:'r591.ngc',reasons:['held:tool_table_file'],last_end:{job:7,why:'failed:cap'}}}});
  await expect(page.locator('.statusBanner .bannerContent')).not.toContainText('Preview stopped');
  await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
  const state=await f.basis();
  const disabled=await f.sim.isDisabled();
  await info.attach('retry-before-publication',{body:JSON.stringify({state,disabled}),contentType:'application/json'});
  expect.soft(state?.stale,'retry permission is no replacement publication').toBe(true);
  expect.soft(disabled,'no simulation until a matching successful result').toBe(true);
});

test('R591: a new server publication cannot validate old bytes still on screen',async({page,context},info)=>{
  const f=await prepare(page,context);
  await f.fail();
  await expect(f.sim).toBeDisabled();
  let release!:()=>void;
  let gotRequest!:()=>void;
  const arrived=new Promise<void>(r=>{gotRequest=r});
  const held=new Promise<void>(r=>{release=r});
  await context.route(/\/preview\?v=587&/,async r=>{
    gotRequest();
    await held;
    await r.fulfill({status:503,contentType:'text/plain',body:'review: replacement unavailable'});
  });
  try {
    // The server published 587 and removed its invalid marker, but this
    // client still owns failed publication 586 while fetching the new one.
    await ctl({op:'status_delta',data:{},envelope:{preview_failed:null,preview_invalid:null,preview_refresh:null,
      preview_origin:{version:587,file:f.file,program_id:f.program_id,source:loadOf(f.file).source,
        reason:'reparse',pinned:false,for_run:null,table:{mtime:1,rows:'review'},tool_basis_rev:0,tool_basis_rev_now:0}}});
    await publishFile(f.file,587);
    await arrived;
    await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
    const pending={basis:await f.basis(),disabled:await f.sim.isDisabled()};
    await info.attach('replacement-pending',{body:JSON.stringify(pending),contentType:'application/json'});
    expect.soft(pending.basis?.stale,'failed publication 586 remains stale until replacement is adopted').toBe(true);
    expect.soft(pending.disabled,'old bytes are not allowed for simulation while replacement is fetched').toBe(true);
    const error=page.waitForEvent('console',m=>m.type()==='error'&&m.text().includes('preview load failed'));
    release();
    await error;
    await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
    const failed={basis:await f.basis(),disabled:await f.sim.isDisabled()};
    await info.attach('replacement-failed',{body:JSON.stringify(failed),contentType:'application/json'});
    expect.soft(failed.basis?.stale,'failed download cannot validate the old publication').toBe(true);
    expect.soft(failed.disabled,'failed replacement download keeps old simulation closed').toBe(true);
  } finally { release(); }
});

test('R591: a replacement adopted before the next status is not poisoned by the previous failure',async({page,context},info)=>{
  const f=await prepare(page,context);
  await f.fail();
  await expect(f.sim).toBeDisabled();
  // The last status still names the failed replacement of 586. The real
  // status loop awaits its send before reading the newest preview version
  // and sending viewer_gcode_ready, so publication can overtake that status.
  await publishFile(f.file,587);
  await expect.poll(async()=>JSON.parse((await f.basis())?.drawn??'[]')[1]).toBe(587);
  await info.attach('replacement-before-status',{body:JSON.stringify(await f.basis()),contentType:'application/json'});
  await ctl({op:'status_delta',data:{},envelope:{preview_failed:null,preview_invalid:null,preview_refresh:null,
    preview_origin:{version:587,file:f.file,program_id:f.program_id,source:loadOf(f.file).source,
      reason:'reparse',pinned:false,for_run:null,table:{mtime:1,rows:'review'},tool_basis_rev:0,tool_basis_rev_now:0}}});
  await expect(page.locator('.statusBanner .bannerContent')).not.toContainText('Preview stopped');
  await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
  const after={basis:await f.basis(),disabled:await f.sim.isDisabled()};
  await info.attach('replacement-after-clean-status',{body:JSON.stringify(after),contentType:'application/json'});
  expect.soft(after.basis?.stale,'successful replacement 587 must be current after the old error clears').toBe(false);
  expect.soft(after.disabled,'the old failure must not permanently close simulation of a successful replacement').toBe(false);
});


test('R591: a failed refresh also invalidates a page still behind the affected publication',async({page,context},info)=>{
  const f=await prepare(page,context);
  let release!:()=>void;
  let gotRequest!:()=>void;
  const arrived=new Promise<void>(r=>{gotRequest=r});
  const held=new Promise<void>(r=>{release=r});
  await context.route(/\/preview\?v=587&/,async r=>{
    gotRequest(); await held;
    await r.fulfill({status:503,contentType:'text/plain',body:'review: replacement unavailable'});
  });
  try {
    // 587 was successfully published on the server, but this client's
    // download is still pending. Nothing failed before; 586 was valid.
    await publishFile(f.file,587);
    await arrived;
    await expect.poll(async()=>JSON.parse((await f.basis())?.drawn??'[]')[1]).toBe(586);
    // A subsequent refresh starts from SERVER publication 587; this
    // client's old drawing is visibly stale while that job runs.
    await ctl({op:'status_delta',data:{},envelope:{
      preview_origin:{version:587,file:f.file,program_id:f.program_id,source:loadOf(f.file).source,
        reason:'reparse',pinned:false,for_run:null,table:{mtime:1,rows:'review'},tool_basis_rev:0,tool_basis_rev_now:0},
      preview_refresh:{program_id:f.program_id,file:f.file,reason:'file',phase:'running',first:false,
        expected_ms:1000,started_ms:Date.now(),job:8,queued:false,superseded:0}}});
    await expect.poll(async()=>(await f.basis())?.stale).toBe(true);
    await info.attach('older-page-during-later-refresh',{body:JSON.stringify(await f.basis()),contentType:'application/json'});
    // The same refresh now fails to replace SERVER publication 587.
    await ctl({op:'status_delta',data:{},envelope:{preview_refresh:null,preview_failed:{program_id:f.program_id,
      file:'r591.ngc',why:'stalled',detail:'no progress for 61 s (read)',job:8,version:587},
      preview_invalid:{program_id:f.program_id,version:587}}});
    await expect(page.locator('.statusBanner .bannerContent')).toContainText('Preview stopped');
    await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
    const before={basis:await f.basis(),disabled:await f.sim.isDisabled()};
    await info.attach('older-page-after-later-failure',{body:JSON.stringify(before),contentType:'application/json'});
    expect.soft(before.basis?.stale,'an even older publication is not current for the failed refresh').toBe(true);
    expect.soft(before.disabled,'simulation of the even older publication remains closed').toBe(true);
    const error=page.waitForEvent('console',m=>m.type()==='error'&&m.text().includes('preview load failed'));
    release(); await error;
    await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
    const after={basis:await f.basis(),disabled:await f.sim.isDisabled()};
    await info.attach('older-page-after-later-download-failure',{body:JSON.stringify(after),contentType:'application/json'});
    expect.soft(after.basis?.stale,'failure of the download does not validate old bytes').toBe(true);
    expect.soft(after.disabled,'no simulation of obsolete bytes after both failures').toBe(true);
  } finally {release();}
});


for (const showInitial of [true,false]) {
  test(`R591: a late affected payload stays invalid after the clean status (initial=${showInitial ? '586' : 'none'})`,async({page,context},info)=>{
    const f=await prepare(page,context,showInitial);
    let release!:()=>void;
    let gotRequest!:()=>void;
    const arrived=new Promise<void>(r=>{gotRequest=r});
    const held=new Promise<void>(r=>{release=r});
    await context.route(/\/preview\?v=587&/,async r=>{
      gotRequest(); await held;
      // Successful, correctly bound bytes of 587, already served before
      // the later publication; their delivery/decode reaches the page late.
      await fulfillPreview(r,{contentType:'application/octet-stream',body:f.body});
    });
    const origin=(version:number)=>({version,file:f.file,program_id:f.program_id,source:loadOf(f.file).source,
      reason:'reparse',pinned:false,for_run:null,table:{mtime:1,rows:'review'},tool_basis_rev:0,tool_basis_rev_now:0});
    try {
      await publishFile(f.file,587);
      await arrived;
      if (showInitial) await expect.poll(async()=>JSON.parse((await f.basis())?.drawn??'[]')[1]).toBe(586);
      else expect((await f.basis())?.drawn??null).toBeNull();
      // A refresh fails replacing 587 while this client's 587 is pending.
      await ctl({op:'status_delta',data:{},envelope:{preview_origin:origin(587),preview_refresh:null,
        preview_failed:{program_id:f.program_id,file:'r591.ngc',why:'failed',detail:'the parse worker ended with 3',job:8,version:587},
        preview_invalid:{program_id:f.program_id,version:587}}});
      await expect(page.locator('.statusBanner .bannerContent')).toContainText('Preview stopped');
      if (showInitial) {
        await expect.poll(async()=>(await f.basis())?.stale).toBe(true);
        await expect(f.sim).toBeDisabled();
      }
      await info.attach('affected-version-observed',{body:JSON.stringify({initial:showInitial,basis:await f.basis()}),contentType:'application/json'});
      // Server publication 588 clears its records. The next announcement
      // has not arrived yet: the in-flight 587 can still complete.
      await ctl({op:'status_delta',data:{},envelope:{preview_origin:origin(588),preview_refresh:null,
        preview_failed:null,preview_invalid:null}});
      await expect(page.locator('.statusBanner .bannerContent')).not.toContainText('Preview stopped');
      release();
      await expect.poll(async()=>JSON.parse((await f.basis())?.drawn??'[]')[1]).toBe(587);
      await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
      const late={basis:await f.basis(),disabled:await f.sim.isDisabled()};
      await info.attach('affected-version-adopted-after-clean-status',{body:JSON.stringify(late),contentType:'application/json'});
      expect.soft(late.basis?.stale,'587 was explicitly invalid, merely arriving later does not revalidate it').toBe(true);
      expect.soft(late.disabled,'no simulation of 587 until a valid replacement or exact revalidation').toBe(true);
      // Positive exit: actual adoption of 588 is a successful replacement.
      await publishFile(f.file,588);
      await expect.poll(async()=>JSON.parse((await f.basis())?.drawn??'[]')[1]).toBe(588);
      await expect.poll(async()=>(await f.basis())?.stale).toBe(false);
      await expect(f.sim).toBeEnabled();
      await info.attach('successful-replacement-adopted',{body:JSON.stringify({basis:await f.basis(),disabled:await f.sim.isDisabled()}),contentType:'application/json'});
    } finally {release();}
  });
}
