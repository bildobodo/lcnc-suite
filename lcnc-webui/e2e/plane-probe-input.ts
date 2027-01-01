import { expect, type Page } from './test';
import { guide } from './plane-guide';

export const PROBE_SETTINGS = { probeTool: 99, maxZDistance: 10, zClearance: 2, maxXYDistance: 10, xyClearance: 2,
  fastFr: 200, slowFr: 50, traverseFr: 1000 };

export async function probeEntry(page: Page, label: string, value: string) {
  const field = guide(page).getByRole('textbox', { name: label, exact: true });
  await field.click();
  const pad = page.locator('.nkStrip'); await expect(pad).toBeVisible();
  await expect.poll(async () => field.evaluate(input => {
    const row = input.closest('.formField')!.getBoundingClientRect();
    const frame = input.closest('.guideBody')!.getBoundingClientRect();
    return { visible: row.top >= frame.top - 1 && row.bottom <= frame.bottom + 1,
      row: [row.top, row.bottom], frame: [frame.top, frame.bottom] };
  }), { message: 'focused label and input are wholly visible with the keypad open' }).toMatchObject({ visible: true });
  await pad.getByRole('button', { name: 'Clear entry', exact: true }).click();
  for (const digit of value) await pad.getByRole('button', { name: digit === '-' ? 'Minus' : digit, exact: true }).click();
  await pad.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(pad).toHaveCount(0);
}
