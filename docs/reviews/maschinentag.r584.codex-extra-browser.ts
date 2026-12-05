
test('R584: pointer, jog key release, later focus, Tab and Shift-Tab keep distinct focus modes', async ({page}) => {
  await ready(page);
  const btn = page.locator('.strip').getByRole('button', {name:/Tool Table/});
  await btn.click();
  await page.keyboard.press('ArrowRight');
  await expect(page.locator('html')).toHaveClass(/pointer-focus/);
  const tab = page.getByRole('tab', {name:'MDI',exact:true});
  await tab.focus();
  await expect(tab).toBeFocused();
  await expect(page.locator('html')).toHaveClass(/pointer-focus/);
  expect(await tab.evaluate(b=>getComputedStyle(b).outlineStyle)).toBe('none');
  await page.keyboard.press('Tab');
  await expect(tab).not.toBeFocused();
  await expect(page.locator('html')).not.toHaveClass(/pointer-focus/);
  await btn.click();
  await expect(page.locator('html')).toHaveClass(/pointer-focus/);
  await page.keyboard.press('Shift+Tab');
  await expect(btn).not.toBeFocused();
  await expect(page.locator('html')).not.toHaveClass(/pointer-focus/);
});
