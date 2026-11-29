import { test, expect } from './test';
import { ctl, MOCK } from './ctl';
const base = { units:'mm', stl_base_url:'/machine/', parts:[], kinematics:[], axes:['X','Y','Z'], machine_bounds:{origin:[0,0,0],size:[100,100,100]} };
const configured = {...base, ini_config:{ini_filename:'/home/cnc/linuxcnc/configs/3axis_xyz/sim.ini'}};
const button = '.statusBanner [data-banner-abort]';

test('R525 first configuration arrival under a held Abort keeps its place', async ({page},info) => {
  await ctl({op:'reset'});
  await ctl({op:'withholdStatus',on:true});
  await ctl({op:'setViewerInit',data:base});
  await page.goto(MOCK);
  await expect(page.locator(button)).toBeVisible();
  const geometry = () => page.locator(button).boundingBox();
  const settle = () => page.evaluate(() => new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
  const rows=[];
  for(let width=548;width<=700;width+=4){
    await page.setViewportSize({width,height:795});
    await ctl({op:'setViewerInit',data:base});
    await expect(page.locator('header.hdr')).toContainText('LCNC: -');
    await settle(); const before=await geometry();
    await ctl({op:'setViewerInit',data:configured});
    await expect(page.locator('header.hdr')).toContainText('3axis_xyz');
    await settle(); const after=await geometry();
    rows.push({width,before,after});
  }
  await info.attach('width-sweep',{body:JSON.stringify(rows,null,2),contentType:'application/json'});
  const shifted=rows.find(r=>r.before && r.after && Math.abs(r.after.y-r.before.y)>1);
  expect(shifted,'the controlled configuration arrival has a measured wrapping boundary').toBeTruthy();
  // Now the REAL first viewer_init is held at the worker->page boundary,
  // then released while a genuine pointer is still down on the Abort.
  await page.addInitScript(() => {
    const Original=window.Worker;
    window.Worker=class extends Original {
      constructor(url: string|URL, opts?: WorkerOptions){
        if(String(url).includes('wsWorker')) {
          const source=`const send=self.postMessage.bind(self);let held=[];self.postMessage=(m,...rest)=>{if(m.type==='message'&&typeof m.data==='string'){try{if(JSON.parse(m.data).type==='viewer_init'){held.push(m);return;}}catch{}}send(m,...rest)};self.addEventListener('message',e=>{if(e.data.codexRelease){for(const m of held)send(m);held=[];}});import(${JSON.stringify(new URL(String(url),location.href).href)});`;
          super(URL.createObjectURL(new Blob([source],{type:'text/javascript'})),{...opts,type:'module'});
          (window as any).releaseInit=()=>this.postMessage({codexRelease:true});
        }else super(url,opts);
      }
    } as typeof Worker;
  });
  await page.setViewportSize({width:shifted!.width,height:795});
  await page.reload();
  await expect(page.locator('.statusBanner .bannerContent')).toHaveText('WAITING FOR MACHINE STATUS');
  await expect(page.locator('header.hdr')).toContainText('LCNC: -');
  await settle(); const before=(await geometry())!;
  await page.mouse.move(before.x+before.width/2,before.y+before.height/2);
  await page.mouse.down();
  await page.evaluate(()=>(window as any).releaseInit());
  await expect(page.locator('header.hdr')).toContainText('3axis_xyz');
  await settle(); const after=(await geometry())!;
  await page.screenshot({path:'/tmp/codex-r525-review/held-init.png'});
  await info.attach('held-initialization',{body:JSON.stringify({before,after},null,2),contentType:'application/json'});
  await page.mouse.up();
  expect(after.y,'first viewer_init moved the Abort under the press').toBeCloseTo(before.y,0);
});
