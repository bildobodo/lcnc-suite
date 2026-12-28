import { test, expect, type Page } from "./test";
import { ctl } from "./ctl";
import { clickMore } from "./more";
import { openLayout, PROFILES, VIEWPORTS, settleLayout, type LayoutViewport } from "./layout-fixtures";
import { measureLayout, sidewaysOverflow } from "./layout-audit";

// The file browser's search, date and order (operator 2026-12-28): one search
// field over the folder and every folder under it, the date it was saved, and
// the heads that sort — the last choice kept on this device.

const T = Date.UTC(2026, 11, 28, 12) / 1000, DAY = 86400;
const TOP = [
  { name: "alt", type: "directory", path: "alt" },
  { name: "part10.ngc", type: "file", path: "/nc/part10.ngc", size: 5000, modified: T - 2 * DAY },
  { name: "part2.ngc", type: "file", path: "/nc/part2.ngc", size: 90, modified: T - DAY },
  { name: "bracket.ngc", type: "file", path: "/nc/bracket.ngc", size: 700, modified: T - 800 * DAY },
];
const DEEP = [...TOP.slice(1).map(f => ({ ...f, folder: "" })),
  { name: "part2.ngc", type: "file", path: "/nc/alt/part2.ngc", size: 91, modified: T - 3 * DAY, folder: "alt" },
  { name: "ring.ngc", type: "file", path: "/nc/alt/2025/ring.ngc", size: 12, modified: T - 500 * DAY, folder: "alt/2025" }];

async function openFiles(page: Page, vp: LayoutViewport = VIEWPORTS[0]!, whole = true) {
  const asked: string[] = [];
  await page.route(url => url.pathname === "/files", route => {
    const q = new URL(route.request().url()).searchParams, sub = q.get("subdir") ?? "", deep = q.get("deep") === "true";
    asked.push(`${sub}${deep ? "+" : ""}`);
    return route.fulfill({ json: { ok: true, nc_dir: "/nc", subdir: sub, ...(deep ? { entries: DEEP.filter(f => f.folder.startsWith(sub)), whole } : { entries: sub ? [] : TOP }) } });
  });
  await openLayout(page, PROFILES[0]!, vp);
  await clickMore(page.locator(".ctrlRow"), "Files");
  const browser = page.getByRole("region", { name: "Server programs" });
  await expect(browser.locator(".fileItem")).toHaveCount(4);
  return { browser, asked, names: () => browser.locator(".fileItem").evaluateAll(els => els.map(e => e.getAttribute("aria-label"))) };
}

test("the newest first, folders over them; a head sorts, and the choice is kept", async ({ page }) => {
  const { browser, names } = await openFiles(page);
  expect(await names()).toEqual(["alt", "part2.ngc", "part10.ngc", "bracket.ngc"]);
  await expect(browser.locator(".fileItem", { hasText: "bracket" }).locator(".fileDate")).toContainText("2024");
  await ctl({ op: "clearCmds" });
  await browser.getByRole("button", { name: "Sort by name", exact: true }).click();
  expect(await names(), "numbers count").toEqual(["alt", "bracket.ngc", "part2.ngc", "part10.ngc"]);
  await browser.getByRole("button", { name: "Sort by name, now ascending", exact: true }).click();
  expect(await names()).toEqual(["alt", "part10.ngc", "part2.ngc", "bracket.ngc"]);
  await browser.getByRole("button", { name: "Sort by size", exact: true }).click();
  expect(await names()).toEqual(["alt", "part10.ngc", "bracket.ngc", "part2.ngc"]);
  await expect.poll(async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd?: string; section?: string; data?: { files?: unknown } }[])
    .filter(c => c.cmd === "save_settings" && c.section === "panels").map(c => c.data?.files).at(-1)).toEqual({ by: "size", up: false });
  await clickMore(page.locator(".ctrlRow"), "Files");
  await expect(browser).toHaveCount(0);
  await clickMore(page.locator(".ctrlRow"), "Files");
  await expect(browser.getByRole("button", { name: "Sort by size, now descending", exact: true })).toBeVisible();
});

test("the search finds in every folder below, says where, reads once, and opens what it found", async ({ page }) => {
  const { browser, asked, names } = await openFiles(page);
  const search = browser.getByRole("textbox", { name: "Search files" });
  await search.fill("part2");
  await expect(browser.locator(".fileItem")).toHaveCount(2);
  expect(await names()).toEqual(["part2.ngc", "part2.ngc in alt"]);
  await search.fill("alt part");
  await expect(browser.locator(".fileItem")).toHaveCount(1);
  await search.fill("nothing like it");
  await expect(browser.getByText("No matching files", { exact: true })).toBeVisible();
  expect(asked, "one read for all the letters").toEqual(["", "+"]);
  await search.fill("");
  await expect(browser.locator(".fileItem")).toHaveCount(4);
  await search.fill("ring");
  await expect(browser.locator(".fileItem")).toHaveCount(1);
  await ctl({ op: "clearCmds" });
  await browser.getByRole("button", { name: "ring.ngc in alt/2025", exact: true }).click();
  await expect.poll(async () => ((await ctl({ op: "lastCmds" })).cmds as { cmd?: string; path?: string }[])
    .filter(c => c.cmd === "load_file").map(c => c.path)).toEqual(["/nc/alt/2025/ring.ngc"]);
});

test("a search that did not see every folder says so", async ({ page }) => {
  const { browser } = await openFiles(page, VIEWPORTS[0]!, false);
  await browser.getByRole("textbox", { name: "Search files" }).fill("ring");
  await expect(browser.getByText("Not every folder was searched — open one first", { exact: true })).toBeVisible();
});

for (const vp of VIEWPORTS) test(`${vp.name}: heads over their columns, nothing runs out`, async ({ page }, info) => {
  const { browser } = await openFiles(page, vp);
  await browser.getByRole("textbox", { name: "Search files" }).fill("ring");
  await expect(browser.locator(".fileItem")).toHaveCount(1);
  await settleLayout(page);
  expect(await sidewaysOverflow(browser)).toEqual([]);
  expect((await measureLayout(browser, "files")).issues).toEqual([]);
  const edges = await browser.evaluate(el => {
    const x = (s: string, right: boolean) => { const e = el.querySelector(s); const r = e?.getBoundingClientRect(); return r && r.width ? Math.round(right ? r.right : r.left) : null; };
    return { date: [x(".fileHead .date", false), x(".fileItem .fileDate", false)], size: [x(".fileHead .size", true), x(".fileItem .fileSize", true)] };
  });
  expect(edges.date[0]).toBe(edges.date[1]);
  expect(edges.size[0]).toBe(edges.size[1]);
  await info.attach(`${vp.name}-files.png`, { body: await browser.screenshot(), contentType: "image/png" });
});
