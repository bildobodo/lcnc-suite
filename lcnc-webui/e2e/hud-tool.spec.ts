// The loaded tool in the HUD (speeds plan S3, operator 2026-12-19: "ich würde
// es ins headup packen. nur diese eine warnung … ein button im headup …, der
// es erweitert"): the Tool section left the strip. The HUD's tool line carries
// a chevron that opens the details (pocket, the offset in effect, type,
// description, the table read's failure + Retry); the findings card carries
// ONE warning line while the spindle tool's own length is not in effect —
// its words by state (viewer/toolOffsetState.ts toolOffsetWarning).
import { test, expect, type Page } from "./test";
import { ctl, publishToolTable } from "./ctl";
import { openLayout, settleLayout, PROFILES, VIEWPORTS } from "./layout-fixtures";

const TOOL = { T: 123, P: 17, D: 25.4, Z: 65, type: "endmill", description: "Twelve mm three flute carbide roughing end mill" };
const nine = (z: number) => [0, 0, z, 0, 0, 0, 0, 0, 0];
const FULLHD = VIEWPORTS.find(v => v.name === "touch-fullhd")!;

async function loadTool(page: Page, offsetZ: number, gcodes: number[] | null) {
  await ctl({ op: "status_delta", data: { tool_in_spindle: TOOL.T, tool_number: TOOL.T, tool_diameter: TOOL.D,
    tool_length: TOOL.Z, tool_table_z: TOOL.Z, tool_offset: nine(offsetZ), gcodes } });
  await expect(page.locator(".hudCard .hudToolText")).toContainText(`T${TOOL.T}`);
}
const show = (page: Page) => page.getByRole("button", { name: "Show tool details", exact: true });
const hide = (page: Page) => page.getByRole("button", { name: "Hide tool details", exact: true });
const warnLine = (page: Page) => page.locator(".hudNotes [data-tool-offset-warn]");
/** "N warnings" of the findings card's folded line (rendered, shown only
 *  when folded; no card: none). Read at once — a locator would wait for it. */
const warnCount = (page: Page) => page.evaluate(() => {
  const m = /(\d+) warnings?/.exec(document.querySelector(".hudNotesSummary > span")?.textContent ?? "");
  return m ? Number(m[1]) : 0;
});

test("the tool line's chevron opens the details — pocket, the offset in effect, type, description — and folds them again", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, FULLHD);
  await publishToolTable([TOOL]);
  await loadTool(page, TOOL.Z, [430]);
  await expect(page.locator(".hudToolDetails")).toBeHidden();
  await expect(show(page)).toHaveAttribute("aria-expanded", "false");
  await show(page).click();
  const details = page.locator(".hudToolDetails");
  await expect(hide(page)).toHaveAttribute("aria-expanded", "true");
  await expect(details).toContainText("Pocket");
  await expect(details).toContainText(String(TOOL.P));
  await expect(details.locator("[data-tool-offset]")).toHaveText("G43");
  await expect(details).toContainText("End Mill");
  await expect(details).toContainText(TOOL.description);
  // the strip shows no tool section any more
  await expect(page.locator('[data-strip="tool"]')).toHaveCount(0);
  await hide(page).click();
  await expect(details).toBeHidden();
  await expect(show(page)).toHaveAttribute("aria-expanded", "false");
});

test("the warning line by state: G49 names the nose, no offset names the missing offset, another offset names both numbers; applied none — and it joins the count", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, FULLHD);
  await publishToolTable([TOOL]);
  await loadTool(page, TOOL.Z, [430]);
  await expect(warnLine(page)).toHaveCount(0);
  const base = await warnCount(page);
  const cases: [string, number, number[] | null, string, string][] = [
    ["G49", 0, [490], "T123 length not in effect — G49", "spindle nose"],
    ["no offset, G43.1", 0, [431], "T123: no length offset in effect", "No Z offset is in effect"],
    ["another offset", 42, [430], "T123: length offset differs (42.000 in effect, table 65.000)", "is not T123's table length"],
  ];
  for (const [name, z, g, text, help] of cases) {
    await loadTool(page, z, g);
    await expect(warnLine(page), name).toContainText(text);
    await expect(warnLine(page).locator(".helpIcon"), `${name}: its help`).toHaveCount(1);
    expect(await warnLine(page).textContent(), `${name}: the help says it`).toContain(help);
    if (name !== "G49") expect(await warnLine(page).textContent(), `${name}: never G49`).not.toContain("G49");
    if (name === "another offset") expect(await warnLine(page).textContent(), `${name}: never the nose`).not.toContain("nose");
    await expect.poll(() => warnCount(page), { message: `${name}: the line joins the count` }).toBe(base + 1);
  }
  await loadTool(page, TOOL.Z, [430]);
  await expect(warnLine(page)).toHaveCount(0);
  await expect.poll(() => warnCount(page)).toBe(base);
  // HUD off: the line goes with it (told to the operator)
  await loadTool(page, 0, [490]);
  await expect(warnLine(page)).toHaveCount(1);
  await ctl({ op: "raw", frame: { type: "settings_changed", settings: { viewer: { layers: { hud: false } } } } });
  await expect(warnLine(page)).toHaveCount(0);
});

// The table read's failure is the details' (the Tool section showed it until
// S3): the note never runs out of the viewer sideways, its Retry takes the
// pointer through the click-through card — or, where the card cannot hold
// the note, the fit folds the details and the chevron says so.
const PATH = (n: number) => "Tool table file unreadable: permission denied on /home/cnc/linuxcnc/configs/" + "customer_fixture_123456/".repeat(n) + "tool.tbl";
for (const [kind, error] of [["unbroken 108", PATH(1)], ["unbroken 372", PATH(12)]] as const) {
  test(`a read failure in the details (${kind}): whole inside the viewer, Retry hit-testable — or the details folded`, async ({ page }) => {
    await openLayout(page, PROFILES[0]!, FULLHD);
    await publishToolTable([TOOL]);
    await loadTool(page, TOOL.Z, [430]);
    await show(page).click();
    await expect(page.locator(".hudToolDetails")).toBeVisible();
    await ctl({ op: "replyFor", cmd: "get_tool_table", reply: { ok: false, error } });
    await ctl({ op: "raw", frame: { type: "tool_table_changed", version: 9200 } });
    await expect.poll(async () => (await page.locator(".hudToolDetails .statusNote").count())
      + (await show(page).count()), { message: "the note shows, or the fit folded the details" }).toBeGreaterThan(0);
    await settleLayout(page);
    if (await show(page).count()) {
      await expect(show(page)).toHaveAttribute("aria-expanded", "false");
      return;
    }
    const note = page.locator(".hudToolDetails .statusNote");
    const fit = await note.evaluate(el => {
      const r = el.getBoundingClientRect();
      const pane = (el.closest(".viewerTop")!.parentElement as HTMLElement).getBoundingClientRect();
      return { inside: r.left >= pane.left - 0.5 && r.right <= pane.right + 0.5 && r.top >= pane.top - 0.5 && r.bottom <= pane.bottom + 0.5,
               sideways: el.scrollWidth - el.clientWidth };
    });
    expect(fit.inside, "the note inside the viewer").toBe(true);
    expect(fit.sideways, "the note runs out sideways").toBeLessThanOrEqual(0);
    const retry = note.getByRole("button", { name: "Retry", exact: true });
    expect(await retry.evaluate(el => {
      const r = el.getBoundingClientRect();
      const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return !!at && (at === el || el.contains(at));
    }), "Retry hit-testable").toBe(true);
    await ctl({ op: "replyFor", cmd: "get_tool_table", reply: { ok: true, tools: [TOOL] } });
    await retry.click();
    await expect(note).toHaveCount(0);
    await expect(page.locator(".hudToolDetails")).toContainText(TOOL.description);
  });
}

// The fit (fitHud): opened details are the FIRST fold — a card that does not
// fit collapses them and the chevron says so; the tool line folds LAST of the
// lines, and its T stands in the head's corner then (the one place the
// loaded tool shows since the Tool section left the strip).
test("a card that does not fit folds the details first; the folded tool line leaves its T in the corner", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, { name: "short", width: 1280, height: 800, touch: false });
  await publishToolTable([TOOL]);
  await loadTool(page, TOOL.Z, [430]);
  await show(page).click();
  await expect(page.locator(".hudToolDetails")).toBeVisible();
  const card = page.locator(".hudCard");
  const tag = card.locator(".hudToolTag");
  // Fine steps (a coarse step folded several at once and hid the order — the
  // red probe with the tool line before Machine passed).
  let detailsAt: number | null = null, machAt: number | null = null, fsAt: number | null = null, toolAt: number | null = null;
  for (let h = 800; h >= 200; h -= 6) {
    await page.setViewportSize({ width: 1280, height: h });
    await settleLayout(page);
    await settleLayout(page);
    const cls = (await card.getAttribute("class")) ?? "";
    if (detailsAt === null && !(await page.locator(".hudToolDetails").isVisible())) {
      detailsAt = h;
      await expect(show(page), "the chevron says the details are folded").toHaveAttribute("aria-expanded", "false");
    }
    if (machAt === null && /\bhudFoldMach\b/.test(cls)) machAt = h;
    if (fsAt === null && /\bhudFoldFS\b/.test(cls)) fsAt = h;
    if (/\bhudFoldTool\b/.test(cls)) {
      toolAt = h;
      await expect(tag, "the T in the head's corner").toBeVisible();
      await expect(tag).toHaveText(`T${TOOL.T}`);
      await expect(card.locator(".hudToolText")).toBeHidden();
      break;
    }
    await expect(tag, `${h} px: no corner T while the tool line shows`).toBeHidden();
  }
  const order = `details ${detailsAt}, Machine ${machAt}, F / S ${fsAt}, tool line ${toolAt} (px of window height)`;
  expect(detailsAt, order).not.toBeNull();
  expect(machAt, order).not.toBeNull();
  expect(fsAt, order).not.toBeNull();
  expect(toolAt, order).not.toBeNull();
  // Machine folds WIDTH (a column): a shrinking height may take it and F / S
  // in one step — never after F / S; the details before both, the tool line
  // after both.
  expect(detailsAt! > machAt! && machAt! >= fsAt! && fsAt! > toolAt!, `the details first, the tool line last: ${order}`).toBe(true);
});

// Opening the details never shrinks the DRO (Fable R728 Q-F728-1; the
// operator: the HUD grows to show them): at every height the card keeps the
// scale it has closed — the details open where they fit at that scale, or
// stay folded (the chevron says so).
test("opening the tool details never changes the DRO's scale — a chevron opens them or is dimmed with its reason, never a tap that does nothing", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, { name: "short", width: 1280, height: 800, touch: false });
  await publishToolTable([TOOL]);
  await loadTool(page, TOOL.Z, [430]);
  const card = page.locator(".hudCard");
  const scaleOf = async () => /\bhudScale-(\w+)\b/.exec((await card.getAttribute("class")) ?? "")?.[1] ?? null;
  const why = page.getByRole("button", { name: "Why is this unavailable? No room for the details — enlarge the viewer", exact: true });
  const seen: string[] = [];
  let opened = 0, dimmed = 0;
  test.setTimeout(90_000);
  for (let h = 800; h >= 300; h -= 20) {
    await page.setViewportSize({ width: 1280, height: h });
    await settleLayout(page);
    await settleLayout(page);
    if (await hide(page).count()) { await hide(page).click(); await settleLayout(page); }
    // Below the tool line's own fold there is no chevron to ask with.
    if (!(await show(page).isVisible())) break;
    const closed = await scaleOf();
    if (await show(page).isDisabled()) {
      // Fable R729 F3: no room at the closed card's pick — dimmed, and the
      // tap answers at the control.
      dimmed++;
      seen.push(`${h}: ${closed} dimmed`);
      await why.click();
      await expect(page.locator(".btnHint"), `${h} px`).toContainText("No room for the details");
      expect(await scaleOf(), `${h} px: the explanation changes nothing`).toBe(closed);
      continue;
    }
    await show(page).click();
    await settleLayout(page);
    await settleLayout(page);
    const open = await scaleOf();
    const isOpen = await page.locator(".hudToolDetails").isVisible();
    seen.push(`${h}: ${closed} → ${open}${isOpen ? " open" : " NOTHING"}`);
    expect(isOpen, `${h} px: an enabled chevron opens the details (${seen.join(", ")})`).toBe(true);
    expect(open, `${h} px: the scale with the details open (${seen.join(", ")})`).toBe(closed);
    opened++;
  }
  expect(opened, seen.join(", ")).toBeGreaterThan(0);
  expect(dimmed, seen.join(", ")).toBeGreaterThan(0);
});

// Codex R729 MT-I188: folded details change no size an observer sees, so a
// new row measured nothing — after short → long the chevron stayed offered
// (its tap opened and closed them in one pass), after long → short it stayed
// dimmed. A change of what the details would show re-measures their room:
// same viewport, same T, both directions.
test("the chevron's room follows the details' content — a longer row dims it, a shorter one offers it again (same viewport, same tool)", async ({ page }) => {
  await openLayout(page, PROFILES[0]!, { name: "short", width: 1280, height: 800, touch: false });
  await publishToolTable([TOOL]);
  await loadTool(page, TOOL.Z, [430]);
  await expect(page.locator(".hudToolDetails")).toContainText(TOOL.description);
  await settleLayout(page);
  await expect(show(page), "short: room for the details").toBeEnabled();
  const long = "Long reach four flute carbide finishing end mill with corner radius, ".repeat(20).trim();
  await publishToolTable([{ ...TOOL, description: long }]);
  await expect(page.locator(".hudToolDetails")).toContainText("corner radius", { useInnerText: false });
  await expect(show(page), "long: no room — dimmed").toBeDisabled();
  await expect(page.getByRole("button", { name: "Why is this unavailable? No room for the details — enlarge the viewer", exact: true })).toBeVisible();
  await publishToolTable([TOOL]);
  await expect(show(page), "short again: offered again").toBeEnabled();
  await show(page).click();
  await expect(page.locator(".hudToolDetails")).toBeVisible();
  await expect(hide(page)).toHaveAttribute("aria-expanded", "true");
});
