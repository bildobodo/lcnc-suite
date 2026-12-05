import { test, expect, type Page } from './test';
import { ctl, MOCK } from './ctl';
import { writeFileSync } from 'node:fs';
async function open(page: Page) {
  await ctl({op:'reset'});
  await page.setViewportSize({width:1600,height:1000});
  await page.goto(MOCK);
  await expect(page.locator('input.setupInput').first()).toBeVisible();
  const show=page.getByRole('button',{name:'Show camera',exact:true});
  if(await show.isVisible())await show.click();
  await expect(page.locator('.cameraPip')).toBeVisible();
}
async function sizes(page: Page) {
 return page.evaluate(()=>{
  const c=document.querySelector('.cameraPip') as HTMLElement;
  const b=c.parentElement!.getBoundingClientRect(),r=c.getBoundingClientRect();
  const h=c.querySelector('.pipResize')!.getBoundingClientRect();
  return {viewer:{width:b.width,height:b.height},card:{width:r.width,height:r.height},left:r.left-b.left,top:r.top-b.top,right:b.right-r.right,bottom:b.bottom-r.bottom,resizeHandleBottom:b.bottom-h.bottom,contentHeight:(c.querySelector('.pipContent') as HTMLElement).style.height};
 });
}
test('R581 tall card shrunk with browser stays inside',async({page})=>{
 await open(page);
 const handle=page.locator('.pipDragHandle');const h=(await handle.boundingBox())!;
 await page.mouse.move(h.x+20,h.y+h.height/2);await page.mouse.down();await page.mouse.move(0,0,{steps:5});await page.mouse.up();
 await expect.poll(async()=> (await sizes(page)).top).toBe(0);
 await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
 const resize=(await page.locator('.pipResize').boundingBox())!;
 await page.mouse.move(resize.x+8,resize.y+8);await page.mouse.down();await page.mouse.move(resize.x+8,resize.y+308,{steps:5});await page.mouse.up();
 await expect.poll(async()=> (await sizes(page)).card.height).toBeGreaterThan(330);
 const before=await sizes(page);
 await page.setViewportSize({width:1100,height:700});
 await expect.poll(async()=> (await sizes(page)).viewer.height).toBeLessThan(before.viewer.height);
 await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
 const after=await sizes(page);
 await page.screenshot({path:'/tmp/r582-review/tall-card.png'});
 writeFileSync('/tmp/r582-review/tall-card.json',JSON.stringify({before,after},null,2));
 expect(after.bottom,'whole camera and resize handle must remain reachable').toBeGreaterThanOrEqual(-.5);
});
test('R581 default card short landscape browser stays inside',async({page})=>{
 await open(page);const before=await sizes(page);
 await page.setViewportSize({width:1100,height:640});
 await expect.poll(async()=> (await sizes(page)).viewer.height).toBeLessThan(before.viewer.height);
 await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
 const after=await sizes(page);
 await page.screenshot({path:'/tmp/r582-review/short-browser.png'});
 writeFileSync('/tmp/r582-review/short-browser.json',JSON.stringify({before,after},null,2));
 expect(after.bottom,'default card must fit the resized viewer').toBeGreaterThanOrEqual(-.5);
});
