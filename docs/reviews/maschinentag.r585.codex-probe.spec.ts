import { test, expect } from './test';
import { encode } from '@msgpack/msgpack';
import { ctl } from './ctl';
import { openLayout, PROFILES, VIEWPORTS } from './layout-fixtures';
import { fulfillPreview, publishFile, routeText, loadOf } from './programFixture';

test('R585: failed refresh keeps old path stale and blocks simulation', async ({page, context}, info) => {
  const file = '/r585.ngc';
  const body = Buffer.from(encode({file, preview_schema: 11,
    feed: [[0,0,-1],[30,0,-1],[30,30,-1]], feed_lines: [1,2,3], feed_seq:[1,2,3],
    feed_tcum: new Uint8Array(new Float32Array([0,2,4]).buffer),
    rapid: [], violations:[], violations_total:0}));
  await context.route(/\/preview(\?|$)/, r => fulfillPreview(r, {contentType:'application/octet-stream',body}));
  await routeText(context, 'G1 X0 Y0 Z-1 F1000\nG1 X30\nG1 Y30\nM2\n');
  await openLayout(page, PROFILES[0]!, VIEWPORTS.find(v=>v.name==='desktop')!);
  await ctl({op:'status_delta',data:{active_file:file,is_enabled:false,enabled:false,
    g5x_offset:[0,0,0,0,0,0,0,0,0],g92_offset:[0,0,0,0,0,0,0,0,0],tool_offset:[0,0,0,0,0,0,0,0,0],
    rotation_xy:0,joint_pos:[0,0,0],actual_position:[0,0,0]}});
  await publishFile(file,585);
  const basis = () => page.evaluate(()=>window.__viewerDiag?.getPathBasis?.());
  await expect.poll(async()=>!!(await basis())?.drawn).toBe(true);
  await expect.poll(async()=>(await basis())?.stale).toBe(false);
  const before = await basis();
  const program_id = loadOf(file).id;
  await ctl({op:'status_delta',data:{},envelope:{preview_refresh:{reason:'reparse',file:'r585.ngc',
    program_id,phase:'running',first:false,expected_ms:1000,started_ms:Date.now(),job:7,queued:false,superseded:0}}});
  await expect.poll(async()=>(await basis())?.stale).toBe(true);
  await expect.poll(async()=>(await basis())?.hold).toBe('parsing');
  const during = await basis();
  await ctl({op:'status_delta',data:{},envelope:{preview_refresh:null,preview_failed:{program_id,
    file:'r585.ngc',why:'cap',detail:'path over 2000 segments',job:7}}});
  await expect(page.locator('.statusBanner .bannerContent')).toContainText('Preview stopped');
  // Give the adopted status and reactive path watcher two animation frames.
  await page.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
  const after = await basis();
  const sim = page.locator('.viewerPane .scrubBar').getByRole('checkbox',{name:'Sim',exact:true});
  const disabled = await sim.isDisabled();
  if (!disabled) await sim.check();
  const simChecked = await sim.isChecked();
  await info.attach('states',{body:JSON.stringify({before,during,after,disabled,simChecked},null,2),contentType:'application/json'});
  expect.soft(after?.stale, 'the failed refresh must not restore the old path as current').toBe(true);
  expect.soft(simChecked, 'the failure banner promises no preview or simulation').toBe(false);
});
