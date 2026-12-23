import { expect, type Locator, type Page } from "./test";

/** The Settings dialog at one of its sections, opened by its ONE way in, the
 *  button on top (package 5b) — already open, only the section changes. */
export async function openSettings(page: Page, section: string): Promise<Locator> {
  const dialog = page.getByRole("dialog", { name: "Settings", exact: true });
  if (!(await dialog.isVisible())) await page.getByTitle("Settings", { exact: true }).click();
  const tab = dialog.getByRole("tab", { name: section, exact: true });
  await tab.click();
  await expect(tab).toHaveAttribute("aria-selected", "true");
  return dialog;
}

/** One section's own panel: the others stay mounted, hidden — and Probing and
 *  Toolsetter both have a "Slow Feed". */
export const settingsPanel = (page: Page, section: string): Locator =>
  page.getByRole("dialog", { name: "Settings", exact: true }).getByRole("tabpanel", { name: section, exact: true });

export async function closeSettings(page: Page) {
  const dialog = page.getByRole("dialog", { name: "Settings", exact: true });
  await dialog.getByRole("button", { name: "Close settings", exact: true }).click();
  await expect(dialog).toHaveCount(0);
}
