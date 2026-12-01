import { test, expect, type Page } from './test';
import { ctl } from './ctl';
import { onPageClock } from './holdClock';
import { ready, hold, pointAt, sent, PERMS_ALL, HOLD_MS } from './startAskFixture';
const line = (p: Page) => p.locator('.mdiInput');
const sendBtn = (p: Page) => p.getByRole('button', {name: /^Send\b/});
const mdis = async () => (await sent()).filter(c => c.cmd === 'mdi').map(c => (c as {text?:string}).text);
async function setup(p: Page, text='G0 X5') {
 await ready(p);
 await p.getByRole('tab', {name:'MDI',exact:true}).click();
 await line(p).fill(text);
}
test.afterEach(async () => { await ctl({op:'reset'}); });

test('Codex R557: a gate closing and reopening ends the held Send and retains the draft', async ({page}) => {
 await setup(page);
 await pointAt(page,sendBtn(page));
 await onPageClock(page,async () => {
  await page.mouse.down(); await page.clock.runFor(150);
  await ctl({op:'status_delta',data:{permissions:{...PERMS_ALL,ready:false}}});
  await page.clock.runFor(80);
  await expect(page.locator('button[data-control="mdi"]')).toBeDisabled();
  await ctl({op:'status_delta',data:{permissions:PERMS_ALL}});
  await page.clock.runFor(HOLD_MS);
  await page.mouse.up();
 });
 expect(await mdis()).toEqual([]);
 await expect(line(page)).toHaveValue('G0 X5');
 await hold(page,sendBtn(page));
 await expect.poll(mdis).toEqual(['G0 X5']);
});

test('Codex R557: a held send restores input focus; subsequent typing is no shortcut', async ({page}) => {
 await setup(page);
 await hold(page,sendBtn(page));
 await expect.poll(mdis).toEqual(['G0 X5']);
 await expect(line(page)).toHaveValue('');
 await expect(line(page)).toBeFocused();
 await page.keyboard.type('G0 X6 ');
 await expect(line(page)).toHaveValue('G0 X6 ');
 expect((await sent()).filter(c => c.cmd==='cycle_start'||c.cmd==='jog_cont')).toEqual([]);
 expect(await mdis()).toEqual(['G0 X5']);
});

test('Codex R557: keyboard Apply returns focus without sending on its remaining keyup', async ({page}) => {
 await setup(page);
 await line(page).click();
 const tk=page.locator('.tkStrip');
 const apply=tk.getByRole('button',{name:'Apply — keep the line, hold Send to send',exact:true});
 await apply.focus();
 await page.keyboard.down('Enter');
 await expect(tk).toHaveCount(0);
 await expect(line(page)).toBeFocused();
 await page.keyboard.up('Enter');
 await page.waitForTimeout(300);
 expect(await mdis()).toEqual([]);
 await expect(line(page)).toHaveValue('G0 X5');
 await page.keyboard.press('Enter');
 await expect.poll(mdis).toEqual(['G0 X5']);
});

test('Codex R557: history navigation to a different line cancels a hold; same text does not retarget it', async ({page}) => {
 await setup(page,'G0 X9');
 await line(page).press('Enter');
 await expect.poll(mdis).toEqual(['G0 X9']);
 await page.waitForTimeout(350);
 await line(page).fill('G0 X5');
 await ctl({op:'clearCmds'});
 await pointAt(page,sendBtn(page));
 await onPageClock(page,async () => {
  await page.mouse.down(); await page.clock.runFor(150);
  await line(page).press('ArrowDown');
  await expect(line(page)).toHaveValue('G0 X9');
  await page.clock.runFor(HOLD_MS); await page.mouse.up();
 });
 expect(await mdis()).toEqual([]);
 await expect(page.locator('[data-btn-hint]')).toHaveText('Selection changed — hold again');
 await pointAt(page,sendBtn(page));
 await onPageClock(page,async () => {
  await page.mouse.down(); await page.clock.runFor(150);
  // The actual history row's existing click writer, with the same text.
  await page.locator('.mdiHistoryList .codeLine').first().dispatchEvent('click');
  await page.clock.runFor(HOLD_MS); await page.mouse.up();
 });
 await expect.poll(mdis).toEqual(['G0 X9']);
});
