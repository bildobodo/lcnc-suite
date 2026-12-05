
for (const which of ['load', 'unload', 'measure'] as const) {
  test(`R583: ${which} hold cancels when its route or target changes`, async ({ page }) => {
    await installHoldClock(page);
    await open(page, { ...M600, toolsetter: SET_UP });
    await publishToolTable([{ T: 7, P: 7, D: 6, Z: -40, type: 'endmill', description: 'Seven mill' }]);
    await page.getByRole('tab', { name: 'Tools', exact: true }).click();
    const btn = which === 'load' ? page.getByRole('button', { name: 'T7', exact: true })
      : page.getByRole('button', { name: which === 'unload' ? 'Unload' : 'Measure Current', exact: true });
    await expect(btn).toBeEnabled();
    const b = (await btn.boundingBox())!;
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await ctl({op:'clearCmds'});
    await onPageClock(page, async () => {
      await page.mouse.down();
      await page.clock.runFor(100);
      if (which === 'measure') await ctl({op:'status_delta', data:{tool_number:6}});
      else await ctl({op:'raw', frame:{type:'settings_changed', settings:{machine:{toolChangeMode:'m6g43'},toolsetter:SET_UP}}});
      await expect.poll(async () => { await page.clock.runFor(10); return page.locator('[data-btn-hint]').textContent(); })
        .toBe('Selection changed — hold again');
      await page.clock.runFor(700);
      await page.mouse.up();
    });
    await page.waitForTimeout(300);
    expect(await sent()).toEqual([]);
  });
}
