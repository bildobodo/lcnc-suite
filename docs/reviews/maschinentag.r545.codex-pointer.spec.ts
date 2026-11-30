import { writeFileSync } from 'node:fs';
import { test, expect } from './test';
import { ctl, MOCK } from './ctl';
import { GATE_NAMES } from '../src/permissions';

for (const recordAppears of [false, true]) {
test(`slide-off stops its pointer with move_off publication=${recordAppears}`, async ({page}) => {
  await page.setViewportSize({width:1600,height:1000});
  await page.goto(MOCK);
  await expect(page.locator('input.setupInput').first()).toBeVisible();
  await ctl({op:'quiet',on:true});
  const permissions=Object.fromEntries(GATE_NAMES.map(k=>[k,true]));
  Object.assign(permissions,{pause:false,resume:false,toolChangeConfirm:false});
  await ctl({op:'status_delta',armed:true,data:{homed:true,homed_joints:[true,true,true],permissions,
    limit_state:[{axis:0,letter:'X',joint:0,kind:'past',side:'min',away:1,windows:['joint','axis'],
      overshoot:0.4,reason:'X past its min limit — jog X+ to move off'}],move_off:null}});
  await expect(page.locator('.pill.armed')).toHaveCount(1);
  const button=page.locator('[data-strip="jog"]').getByRole('button',{name:'X+',exact:true});
  await expect(button).toBeEnabled();
  await button.evaluate(el => { (window as any).__heldR545=el; });
  const b=(await button.boundingBox())!;
  await ctl({op:'clearCmds'});
  const commands=async()=> ((await ctl({op:'lastCmds'})) as any).cmds.filter((c:any)=>c.cmd?.startsWith('jog_') && c.cmd!=='jog_lease_renew');
  await page.mouse.move(b.x+b.width/2,b.y+b.height/2);
  await page.mouse.down();
  try {
    await expect.poll(async()=> (await commands()).filter((c:any)=>c.cmd==='jog_cont').length).toBe(1);
    if(recordAppears) {
      await ctl({op:'status_delta',data:{move_off:{axis:0,letter:'X',sign:1,kind:'held',phase:'running',result:null,
        reason:'Move-off running — release first'}}});
      await expect(button).toBeDisabled();
    }
    await page.mouse.move(b.x+b.width+150,b.y-100,{steps:5});
    try {
      await expect.poll(async()=> (await commands()).filter((c:any)=>c.cmd==='jog_lease_end').length,
        {timeout:1200,message:'Slide-off must end the held pointer without waiting for pointerup'}).toBe(1);
    } finally {
      writeFileSync(`/tmp/codex-r545-review/pointer-${recordAppears}.json`,JSON.stringify({recordAppears,
        heldElementConnected:await page.evaluate(()=>(window as any).__heldR545.isConnected), commands:await commands()},null,2));
    }
  } finally {
    await page.mouse.up();
    await expect.poll(async()=> (await commands()).filter((c:any)=>c.cmd==='jog_lease_end').length).toBe(1);
    writeFileSync(`/tmp/codex-r545-review/pointer-up-${recordAppears}.json`,JSON.stringify({commands:await commands()},null,2));
  }
});
}
