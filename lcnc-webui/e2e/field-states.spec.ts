// A control's bar against the server (settings package 5c, plan v3, Codex
// R792–R794): every carrier — a field, a switch, a radio group, a slider, a
// key's cell, a pad button's select, a text — says "changed here, not held
// yet" (amber) or "refused" (red) beside or in the control, and nothing on the
// page moves for it, whatever the density. A text typed on the on-screen
// keyboard is saved like one from a physical one, once, and never when the arm
// goes. The tool editor marks what Save would change.
import { test, expect, type Locator, type Page } from "./test";
import { ctl, publishToolTable } from "./ctl";
import { openLayout, PROFILES, settleLayout, VIEWPORTS, type LayoutViewport } from "./layout-fixtures";
import { clickMore } from "./more";
import { closeSettings, openSettings, settingsPanel } from "./settingsDialog";

type Save = { cmd?: string; section?: string; data?: any; base_rev?: number; req_id?: string; device?: string };
const saves = async (section: string) => (((await ctl({ op: "lastCmds" })).cmds ?? []) as Save[])
  .filter(c => c.cmd === "save_settings" && c.section === section);
const MACHINE = { runFromLine: true, rflSpindleDir: "forward", rflSpindleRpm: 8000, rflSafeZ: true, toolChangeMode: "m6g43",
  spindleFeedbackUnit: "rps", autoDisarmMin: 0, spindleLoadPin: "" };
const SETTINGS = { machine: MACHINE, gamepad: { jogEnabled: true, buttonsEnabled: true }, keyboard: { jogEnabled: true, buttonsEnabled: true },
  simulation: { enabled: false } };

async function open(page: Page, vp: LayoutViewport, zoom = 1) {
  // a pad the browser reports: its mapping table and stick rows show
  await page.addInitScript(() => {
    const pad = { id: "Xbox 360 Controller (STANDARD GAMEPAD Vendor: 045e Product: 028e)", index: 0, connected: true, mapping: "standard",
      timestamp: 0, axes: [0, 0, 0, 0], buttons: Array.from({ length: 17 }, () => ({ pressed: false, touched: false, value: 0 })) };
    Object.defineProperty(navigator, "getGamepads", { value: () => [pad, null, null, null] });
  });
  await openLayout(page, PROFILES[1]!, vp);
  if (zoom !== 1) await page.evaluate(z => { document.documentElement.style.zoom = String(z); }, zoom);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: SETTINGS } });
  await ctl({ op: "settingsEcho", on: false });          // no save is answered but by the test
  await ctl({ op: "clearCmds" });
}

interface Carrier { name: string; tab: string; section: string; at: (panel: Locator) => Locator; change: (panel: Locator, page: Page) => Promise<unknown> }
const field = (label: string) => (p: Locator) => p.locator(".formField").filter({ has: p.page().getByText(label, { exact: true }) });
const radios = (label: string) => (p: Locator) => p.getByRole("radiogroup", { name: label, exact: true });
const toggle = (name: string | RegExp) => (p: Locator) => p.locator(".toggleRow").filter({ has: p.page().getByRole("checkbox", { name }) });
const flip = (name: string | RegExp) => (p: Locator) => p.getByRole("checkbox", { name }).click({ force: true });
const pick = (group: string, name: string | RegExp) => (p: Locator) =>
  p.getByRole("radiogroup", { name: group, exact: true }).getByRole("radio", { name }).click({ force: true });
const CARRIERS: Carrier[] = [
  { name: "radio group", tab: "Machine", section: "machine", at: radios("Tool load behavior"), change: pick("Tool load behavior", /^M600/) },
  { name: "inline radio group", tab: "Machine", section: "machine", at: radios("Idle auto-disarm"), change: pick("Idle auto-disarm", "10 min") },
  { name: "radio group with descriptions", tab: "Machine", section: "machine", at: radios("Spindle feedback unit"), change: pick("Spindle feedback unit", /^RPM/) },
  { name: "text", tab: "Machine", section: "machine", at: p => p.locator("div:has(> [aria-label='Spindle Load HAL Pin'])"),
    change: async p => { const f = p.getByLabel("Spindle Load HAL Pin", { exact: true }); await f.fill("load.pin"); await f.blur(); } },
  { name: "radio group in a form", tab: "Machine", section: "machine", at: field("Default Spindle Preset"), change: pick("Default Spindle Preset", "Rev") },
  { name: "switch in a form's section", tab: "Machine", section: "machine", at: toggle("Retract to safe Z by default"), change: flip("Retract to safe Z by default") },
  { name: "switch with help", tab: "Features", section: "features", at: toggle("Camera"), change: flip("Camera") },
  { name: "switch", tab: "Keyboard", section: "keyboard", at: toggle("Enable keyboard commands"), change: flip("Enable keyboard commands") },
  { name: "key cell", tab: "Keyboard", section: "keyboard", at: p => p.locator("tr").filter({ hasText: "Abort" }).locator(".kbKeyCell"),
    change: async (p, page) => { await p.locator("tr").filter({ hasText: "Abort" }).locator(".kbKeyCell").click(); await page.keyboard.press("F9"); } },
  { name: "pad switch", tab: "Gamepad", section: "gamepad", at: toggle("Invert X"), change: flip("Invert X") },
  { name: "slider", tab: "Gamepad", section: "gamepad", at: field("Dead Zone"),
    change: p => p.getByLabel("Dead Zone", { exact: true }).evaluate((el: HTMLInputElement) => {
      el.value = "0.3"; el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true })); }) },
  { name: "pad button's select", tab: "Gamepad", section: "gamepad", at: p => p.locator("td:has(select[aria-label$=' action'])").first(),
    change: p => p.locator("select[aria-label$=' action']").first().selectOption({ label: "Abort" }) },
  { name: "this device's simulation", tab: "Devices", section: "simulation", at: toggle("Simulation on this device"), change: flip("Simulation on this device") },
];

/** Every element's box in the dialog, but for its head: the save's own words
 *  stand there and in a section's status lines. In the narrow portrait dialog
 *  a long reason takes the head a line more — there the section's own content
 *  is measured from its first element. */
const boxes = (page: Page, narrow: boolean) => page.getByRole("dialog", { name: "Settings", exact: true }).evaluate((dialog, narrow) => {
  const root = narrow ? [...dialog.querySelectorAll(".scrollContent")].find(e => (e as HTMLElement).offsetHeight > 0)! : dialog;
  const from = narrow ? root.firstElementChild!.getBoundingClientRect() : { x: 0, y: 0 };
  return [...root.querySelectorAll("*")].filter(e => e.getClientRects().length && !e.closest(".settingsHead, .sectionLine, [role=status], svg")).map(e => {
    const r = e.getBoundingClientRect();
    return `${e.tagName}.${e.getAttribute("class")?.replace(/\s*fs-\w+/g, "") ?? ""} ${[r.x - from.x, r.y - from.y, r.width, r.height].map(n => (Math.round(n * 2) / 2).toFixed(1)).join(" ")}`;
  });
}, narrow);

/** The bar as drawn: its place beside the control (or in its field), whole in every clipping box and over nothing. */
const bar = (at: Locator) => at.evaluate(el => {
  const input = el.querySelector(".inputField");
  if (input) return { kind: "in", colour: getComputedStyle(input).boxShadow, clipped: false, over: "" };
  const s = getComputedStyle(el, "::before"), r = el.getBoundingClientRect();
  const scale = r.width / (el as HTMLElement).offsetWidth || 1;
  const x = r.left + parseFloat(s.left) * scale, w = parseFloat(s.borderLeftWidth) * scale;
  let clipped = false;
  for (let p = el.parentElement; p; p = p.parentElement) {
    if (getComputedStyle(p).overflowX !== "visible" && x < p.getBoundingClientRect().left + p.clientLeft * scale - 0.5) clipped = true;
  }
  const y = r.top + r.height / 2;
  const hit = [...el.closest("[role=dialog]")!.querySelectorAll("button, input, select, label, .formLabel, td")].find(o => {
    const b = o.getBoundingClientRect();
    return !o.contains(el) && !(o === el) && b.width > 0 && b.left < x + w - 0.5 && b.right > x + 0.5 && b.top < y && b.bottom > y;
  });
  return { kind: s.content !== "none" && w > 0 ? "beside" : "none", colour: s.borderLeftColor, clipped, over: hit ? `${hit.tagName} ${hit.textContent?.trim().slice(0, 30)}` : "" };
});

async function sweep(page: Page, narrow: boolean) {
  for (const c of CARRIERS) {
    await openSettings(page, c.tab);
    const panel = settingsPanel(page, c.tab), at = c.at(panel);
    await expect(at, c.name).toHaveCount(1);
    await expect(at, `${c.name}: held`).not.toHaveClass(/fs-/);
    await ctl({ op: "clearCmds" });
    await at.scrollIntoViewIfNeeded();
    await c.change(panel, page);
    await expect(at, c.name).toHaveClass(/fs-draft/);
    await expect.poll(async () => (await saves(c.section)).length, { message: c.name }).toBe(1);
    const save = (await saves(c.section))[0]!;
    await settleLayout(page);
    const draft = await boxes(page, narrow), amber = await bar(at);
    expect(amber, c.name).toMatchObject({ kind: expect.stringMatching(/^(in|beside)$/), clipped: false, over: "" });
    if (amber.kind === "in") expect(amber.colour, `${c.name}: the bar is drawn`).toMatch(/3px 0px 0px 0px inset/);
    // described, in words that are on the page
    const words = (state: string) => at.evaluate((el, s) => [el, ...el.querySelectorAll("*")].some(n =>
      (n.getAttribute("aria-describedby") ?? "").split(" ").some(id => document.getElementById(id)?.textContent === s)), state);
    expect(await words("Not saved yet"), `${c.name}: described`).toBe(true);

    await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id: save.req_id, ok: false, section: c.section,
      error: "OSError: [Errno 28] No space left on device" } });
    await expect(at, c.name).toHaveClass(/fs-refused/);
    await settleLayout(page);
    expect(await boxes(page, narrow), `${c.name}: refused moves nothing`).toEqual(draft);
    const red = await bar(at);
    expect(red, c.name).toMatchObject({ clipped: false, over: "" });
    expect(red.colour, `${c.name}: another colour`).not.toBe(amber.colour);
    expect(await words("Not saved — refused"), `${c.name}: described`).toBe(true);

    await ctl({ op: "foreignSave", section: c.section, data: save.data });
    await expect(at, `${c.name}: held now`).not.toHaveClass(/fs-/);
    await settleLayout(page);
    expect(await boxes(page, narrow), `${c.name}: held moves nothing`).toEqual(draft);
  }
}

for (const [name, vp, zoom] of [["desktop", "desktop", 1], ["touch landscape", "touch-landscape", 1], ["touch portrait at 150 %", "touch-portrait", 1.5]] as const) {
  test(`${name}: every control's bar — changed, refused, held — moves nothing and is whole`, async ({ page }) => {
    test.setTimeout(120_000);
    await open(page, VIEWPORTS.find(v => v.name === vp)!, zoom);
    await sweep(page, zoom !== 1);
  });
}

// 3 : 1 against what stands beside it, read from the painted pixels.
for (const theme of ["light", "dark"] as const) {
  test(`${theme}: both bars hold 3 : 1 beside a switch, and in forced colours they are still drawn`, async ({ page }) => {
    await open(page, VIEWPORTS[0]!);
    await page.evaluate(t => { document.documentElement.dataset.theme = t; }, theme);
    await openSettings(page, "Keyboard");
    const panel = settingsPanel(page, "Keyboard"), at = toggle("Enable keyboard commands")(panel);
    const measure = async () => {
      const box = (await at.boundingBox())!;
      const png = (await page.screenshot({ clip: { x: Math.round(box.x) - 10, y: Math.round(box.y + box.height / 2), width: 10, height: 1 } })).toString("base64");
      return page.evaluate(async b64 => {
        const img = new Image(); img.src = `data:image/png;base64,${b64}`; await img.decode();
        const cv = document.createElement("canvas"); cv.width = img.width; cv.height = 1;
        const cx = cv.getContext("2d")!; cx.drawImage(img, 0, 0);
        const d = cx.getImageData(0, 0, img.width, 1).data;
        const lum = (i: number) => [0, 1, 2].map(k => d[i * 4 + k]! / 255).map(v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
          .reduce((s, v, k) => s + v * [0.2126, 0.7152, 0.0722][k]!, 0);
        const ground = lum(img.width - 1);
        return Math.max(...Array.from({ length: img.width }, (_, i) => { const l = lum(i); return (Math.max(l, ground) + 0.05) / (Math.min(l, ground) + 0.05); }));
      }, png);
    };
    expect(await measure(), "held: no bar").toBeLessThan(1.1);
    await flip("Enable keyboard commands")(panel);
    await expect(at).toHaveClass(/fs-draft/);
    await page.mouse.move(0, 0);
    expect(await measure(), "changed").toBeGreaterThanOrEqual(3);
    await expect.poll(async () => (await saves("keyboard")).length).toBe(1);
    await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id: (await saves("keyboard"))[0]!.req_id, ok: false, section: "keyboard", error: "Refused" } });
    await expect(at).toHaveClass(/fs-refused/);
    expect(await measure(), "refused").toBeGreaterThanOrEqual(3);
    await page.emulateMedia({ forcedColors: "active" });
    expect(await measure(), "forced colours").toBeGreaterThanOrEqual(3);
  });
}

// The bar on a tinted ground (Codex R795 MT-I281): a key's cell under the
// pointer has the row's tint and its own, the capture a third look. Painted
// pixels, on both sides of the bar, at rest and in every tint, in every theme —
// and the same two bars IN a field, on the state's own tint.
for (const pass of ["light", "dark", "hc-light", "hc-dark", "auto-dark"] as const) {
  test(`${pass}: both bars hold 3 : 1 at a key's cell — at rest, under the pointer, while capturing — and in a field`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce", colorScheme: pass === "auto-dark" ? "dark" : "light" });
    await open(page, VIEWPORTS[0]!);
    await ctl({ op: "raw", frame: { type: "settings_init", settings: { ...SETTINGS, display: { theme: pass === "auto-dark" ? "auto" : pass } } } });
    if (pass === "auto-dark") await expect(page.locator("html")).not.toHaveAttribute("data-theme", /./);
    else await expect(page.locator("html")).toHaveAttribute("data-theme", pass);
    /** The bar's contrast to what stands left and right of it. The box's edge is at 2 of the strip: a cell's bar covers
     *  2–4, a field's 3–5 (inside its border) — 4 is the bar in both. */
    const measure = async (box: Locator) => {
      await box.evaluate(async el => {
        for (let i = 0; i < 3; i++) await new Promise(r => requestAnimationFrame(r));
        await Promise.allSettled((el.closest("tr") ?? el).getAnimations({ subtree: true }).map(a => a.finished));
      });
      const b = (await box.boundingBox())!;
      const png = (await page.screenshot({ clip: { x: Math.round(b.x) - 2, y: Math.round(b.y + b.height / 2), width: 9, height: 1 } })).toString("base64");
      return page.evaluate(async b64 => {
        const img = new Image(); img.src = `data:image/png;base64,${b64}`; await img.decode();
        const cv = document.createElement("canvas"); cv.width = img.width; cv.height = 1;
        const cx = cv.getContext("2d")!; cx.drawImage(img, 0, 0);
        const d = cx.getImageData(0, 0, img.width, 1).data;
        const lum = (i: number) => [0, 1, 2].map(k => d[i * 4 + k]! / 255).map(v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
          .reduce((s, v, k) => s + v * [0.2126, 0.7152, 0.0722][k]!, 0);
        const to = (i: number) => { const a = lum(4), c = lum(i); return (Math.max(a, c) + 0.05) / (Math.min(a, c) + 0.05); };
        return { inside: to(7), outside: to(0), pixels: Array.from({ length: 9 }, (_, i) => Array.from(d.slice(i * 4, i * 4 + 3)).join(",")).join(" | ") };
      }, png);
    };
    const refuse = async (section: string) => {
      await expect.poll(async () => (await saves(section)).length).toBe(1);
      await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id: (await saves(section))[0]!.req_id, ok: false, section, error: "Refused" } });
    };

    await openSettings(page, "Keyboard");
    const cell = settingsPanel(page, "Keyboard").locator("tr").filter({ hasText: "Abort" }).locator(".kbKeyCell");
    const looks = async (state: string) => {
      await page.mouse.move(0, 0);
      const rest = await measure(cell);
      await cell.hover();
      const over = await measure(cell);
      await cell.click();
      await expect(cell).toHaveClass(/listening/);
      const capture = await measure(cell);
      await page.mouse.click(2, 2);
      await expect(cell).not.toHaveClass(/listening/);
      for (const [look, m] of Object.entries({ rest, over, capture })) {
        expect.soft(m.inside, `${state}, ${look}: against the cell (${m.pixels})`).toBeGreaterThanOrEqual(3);
        expect.soft(m.outside, `${state}, ${look}: against the row (${m.pixels})`).toBeGreaterThanOrEqual(3);
      }
    };
    await cell.click();
    await page.keyboard.press("F9");
    await expect(cell).toHaveClass(/fs-draft/);
    await looks("changed");
    await refuse("keyboard");
    await expect(cell).toHaveClass(/fs-refused/);
    await looks("refused");

    await ctl({ op: "clearCmds" });
    await openSettings(page, "Machine");
    const at = settingsPanel(page, "Machine").locator("div:has(> [aria-label='Spindle Load HAL Pin'])"), box = at.locator(".inputField");
    await box.fill("load.pin"); await box.blur();
    // off the scroller's fade, which lies over whatever stands at its edge
    await box.evaluate(el => el.scrollIntoView({ block: "center" }));
    await settleLayout(page);
    await expect(at).toHaveClass(/fs-draft/);
    const changed = await measure(box);
    expect.soft(changed.inside, `changed, in the field (${changed.pixels})`).toBeGreaterThanOrEqual(3);
    await refuse("machine");
    await expect(at).toHaveClass(/fs-refused/);
    const refused = await measure(box);
    expect.soft(refused.inside, `refused, in the field (${refused.pixels})`).toBeGreaterThanOrEqual(3);
  });
}

// ── The HAL pin: a text typed on the on-screen keys fired no `change`, so it
//    was shown and never saved (found 2026-12-24, on every touchscreen). ──
const pin = (page: Page) => settingsPanel(page, "Machine").getByLabel("Spindle Load HAL Pin", { exact: true });
const keys = (page: Page) => page.locator(".tkStrip");
async function typePin(page: Page) {
  await pin(page).tap();
  await expect(keys(page)).toBeVisible();
  await keys(page).getByRole("button", { name: "ABC keys", exact: true }).click();
  for (const k of ["a", "b"]) await keys(page).getByRole("button", { name: k, exact: true }).click();
  await expect(pin(page)).toHaveValue("ab");
}
const pins = async () => (await saves("machine")).map(s => s.data.spindleLoadPin);
/** The machine asks for a tool over the half-typed pin, and has it: nothing was handed over, the text still stands. */
async function toolChangeOver(page: Page) {
  const typed = await pin(page).inputValue();
  const ask = page.getByRole("dialog", { name: "Load Tool into Spindle", exact: true });
  await ctl({ op: "status_delta", data: { tool_change_requested: true, tool_change_tool: 3 } });
  await expect(ask).toBeVisible();
  await expect(pin(page)).not.toBeFocused();
  await page.waitForTimeout(500);
  expect(await pins(), "nothing while it is asked").toEqual([]);
  await ctl({ op: "status_delta", data: { tool_change_requested: false } });
  await expect(ask).toHaveCount(0);
  await expect(pin(page)).toHaveValue(typed);
  await page.waitForTimeout(500);
  expect(await pins(), "nor by its end").toEqual([]);
}
test.describe("the HAL pin on a touchscreen", () => {
  test.use({ hasTouch: true });
  const ENDS: [string, (page: Page) => Promise<unknown>][] = [
    ["the confirm key", page => keys(page).locator(".tkEnter").click()],
    ["the keyboard's X", page => keys(page).getByRole("button", { name: "Close keyboard", exact: true }).click()],
    ["another section", page => openSettings(page, "Keyboard")],
    ["closing Settings", page => closeSettings(page)],
  ];
  for (const [name, end] of ENDS) {
    test(`typed on the on-screen keyboard and left by ${name}: saved, once`, async ({ page }) => {
      await open(page, VIEWPORTS.find(v => v.name === "touch-fullhd")!);
      await openSettings(page, "Machine");
      await typePin(page);
      expect(await pins(), "nothing before it is handed over").toEqual([]);
      await end(page);
      await expect.poll(pins).toEqual(["ab"]);
      await page.waitForTimeout(500);
      expect(await pins()).toEqual(["ab"]);
    });
  }

  test("a tool change request over half a text hands nothing over; typed on and left, it is saved once", async ({ page }) => {
    await open(page, VIEWPORTS.find(v => v.name === "touch-fullhd")!);
    await openSettings(page, "Machine");
    await typePin(page);
    await toolChangeOver(page);
    await pin(page).tap();
    await keys(page).getByRole("button", { name: "ABC keys", exact: true }).click();
    await keys(page).getByRole("button", { name: "c", exact: true }).click();
    await closeSettings(page);
    await expect.poll(pins).toEqual(["abc"]);
    await page.waitForTimeout(500);
    expect(await pins()).toEqual(["abc"]);
  });

  test("a tool change request over half a text, and Settings closed after it: the text is saved", async ({ page }) => {
    await open(page, VIEWPORTS.find(v => v.name === "touch-fullhd")!);
    await openSettings(page, "Machine");
    await typePin(page);
    await toolChangeOver(page);
    await closeSettings(page);
    await expect.poll(pins).toEqual(["ab"]);
  });

  for (const [name, end] of [["the confirm key", (page: Page) => keys(page).locator(".tkEnter").click()],
                             ["the physical Enter", (page: Page) => page.keyboard.press("Enter")]] as const) {
    test(`typed on both keyboards and ended by ${name}: one save, of the whole text`, async ({ page }) => {
      await open(page, VIEWPORTS.find(v => v.name === "touch-fullhd")!);
      await openSettings(page, "Machine");
      await typePin(page);
      await page.keyboard.type("cd");
      await keys(page).getByRole("button", { name: "e", exact: true }).click();
      await expect(pin(page)).toHaveValue("abcde");
      expect(await pins(), "nothing before it is handed over").toEqual([]);
      await end(page);
      await expect.poll(pins).toEqual(["abcde"]);
      await closeSettings(page);
      await page.waitForTimeout(500);
      expect(await pins()).toEqual(["abcde"]);
    });
  }

  test("a disarm while it is typed: nothing is saved, then or after the next arm", async ({ page }) => {
    await open(page, VIEWPORTS.find(v => v.name === "touch-fullhd")!);
    await openSettings(page, "Machine");
    await typePin(page);
    await ctl({ op: "status_delta", armed: false, data: {} });
    await expect(pin(page)).toHaveValue("");
    await ctl({ op: "status_delta", armed: true, data: {} });
    await expect(pin(page)).toBeEnabled();
    await page.waitForTimeout(500);
    expect(await pins()).toEqual([]);
  });
});

test("the HAL pin from a physical keyboard: one save an entry, none for a text typed back, none over a newer one", async ({ page }) => {
  await open(page, VIEWPORTS[0]!);
  await ctl({ op: "settingsEcho", on: true });
  await openSettings(page, "Machine");
  await pin(page).click();
  await page.keyboard.type("load");
  await page.keyboard.press("Tab");
  await expect.poll(pins).toEqual(["load"]);
  await pin(page).click();
  await page.keyboard.press("End");
  await page.keyboard.type("x");
  await page.keyboard.press("Backspace");
  await page.keyboard.press("Tab");
  await page.waitForTimeout(500);
  expect(await pins()).toEqual(["load"]);
  await pin(page).click();
  await page.keyboard.press("End");
  await page.keyboard.type("2");
  await ctl({ op: "foreignSave", section: "machine", data: { ...(await saves("machine"))[0]!.data, spindleLoadPin: "other" } });
  await page.waitForTimeout(200);
  await expect(pin(page), "what is typed stays").toHaveValue("load2");
  await page.keyboard.press("Tab");
  await expect(pin(page)).toHaveValue("other");
  await page.waitForTimeout(500);
  expect(await pins(), "the newer one is not replaced").toEqual(["load"]);
});

test("a tool change request over a pin half typed on a physical keyboard hands nothing over; it is typed on where it stood", async ({ page }) => {
  await open(page, VIEWPORTS[0]!);
  await openSettings(page, "Machine");
  await pin(page).click();
  await page.keyboard.type("lo");
  await toolChangeOver(page);
  await expect(pin(page), "the focus is back").toBeFocused();
  await page.keyboard.press("End");
  await page.keyboard.type("ad");
  await page.keyboard.press("Tab");
  await expect.poll(pins).toEqual(["load"]);
});

test("a pin not saved for the missing arm is entered again as it stands: a new save", async ({ page }) => {
  await open(page, VIEWPORTS[0]!);
  await openSettings(page, "Machine");
  await pin(page).click();
  await page.keyboard.type("load");
  await page.keyboard.press("Tab");
  await expect.poll(pins).toEqual(["load"]);
  await ctl({ op: "raw", frame: { type: "reply", cmd: "save_settings", req_id: (await saves("machine"))[0]!.req_id, ok: false, section: "machine",
    error: "Not armed — press Arm" } });
  await expect(page.getByRole("dialog").getByText(/Not armed/).first()).toBeVisible();
  await pin(page).click();
  await page.keyboard.press("End");
  await page.keyboard.press("Backspace");
  await page.keyboard.type("d");
  await page.keyboard.press("Tab");
  await expect.poll(pins).toEqual(["load", "load"]);
});

test("Settings closed from the header under a tool change request: the half-typed pin is saved, and a disarm there saves nothing", async ({ page }) => {
  await open(page, VIEWPORTS[0]!);
  const header = page.getByRole("button", { name: "Settings", exact: true });
  const settings = page.getByRole("dialog", { name: "Settings", exact: true });
  const ask = page.getByRole("dialog", { name: "Load Tool into Spindle", exact: true });
  for (const [text, armed, want] of [["gone", false, []], ["load", true, ["load"]]] as const) {
    await openSettings(page, "Machine");
    await pin(page).click();
    await page.keyboard.type(text);
    await ctl({ op: "status_delta", data: { tool_change_requested: true, tool_change_tool: 3 } });
    await expect(ask).toBeVisible();
    if (!armed) await ctl({ op: "status_delta", armed: false, data: {} });
    if (!armed) await expect(pin(page)).toHaveValue("");
    await header.click();
    await expect(settings).toHaveCount(0);
    await ctl({ op: "status_delta", armed: true, data: { tool_change_requested: false } });
    await expect(ask).toHaveCount(0);
    await page.waitForTimeout(500);
    expect(await pins(), text).toEqual(want);
  }
});

test("the tool editor marks what Save would change, and nothing in it moves; a new tool has no marks", async ({ page }) => {
  await openLayout(page, PROFILES[1]!, VIEWPORTS[0]!);
  await publishToolTable([{ T: 5, P: 5, Z: -40, D: 6, type: "endmill", description: "Test cutter" }]);
  await page.getByRole("tab", { name: "Tools", exact: true }).click();
  await page.getByRole("button", { name: "Edit T5", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "Edit Tool T5" });
  const text = editor.getByLabel("Description", { exact: true });
  const at = editor.locator(".formField").filter({ has: page.getByLabel("Description", { exact: true }) });
  await expect(editor.locator(".fs-draft, .fs-refused, .fs-changed")).toHaveCount(0);
  const rects = () => editor.evaluate(root => [...root.querySelectorAll("*")].map(e => { const r = e.getBoundingClientRect();
    return [r.x, r.y, r.width, r.height].map(n => n.toFixed(1)).join(" "); }));
  await text.focus();
  const before = await rects();
  await text.fill("Test cutteR");
  await expect(at).toHaveClass(/fs-changed/);
  await expect(editor.locator(".fs-draft, .fs-refused, .fs-changed")).toHaveCount(1);
  await expect(text).toHaveAccessibleDescription(/Changed/);
  expect(await rects()).toEqual(before);
  await text.fill("Test cutter");
  await expect(editor.locator(".fs-draft, .fs-refused, .fs-changed"), "typed back").toHaveCount(0);
  await editor.getByRole("button", { name: "Cancel", exact: true }).click();
  // everything in a new tool is new: no marks
  await clickMore(page.locator(".toolsHead"), "New");
  const fresh = page.getByRole("dialog", { name: "Add Tool", exact: true });
  await fresh.getByLabel("Description", { exact: true }).fill("Another cutter");
  await expect(fresh.locator(".fs-draft, .fs-refused, .fs-changed")).toHaveCount(0);
});
