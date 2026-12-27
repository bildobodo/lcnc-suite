import { test, expect, type Page } from "./test";
import { ctl } from "./ctl";
import { openLayout, settleLayout, setLayoutState, PROFILES, VIEWPORTS, type Profile } from "./layout-fixtures";
import { assertLayout, measureLayout } from "./layout-audit";

// The jog buttons in pages (operator 2026-12-20 / 26): one per axis GROUP
// the machine has — X Y Z, the rotary axes, U V W —, Stop on each, all in
// one place. A machine with X Y Z alone looks as it always did.
const [XYZ, XYZAC, TWP] = PROFILES;
const XYZUVW: Profile = { name: "6axis-xyzuvw", axes: ["X", "Y", "Z", "U", "V", "W"], kins: null };
const NINE: Profile = { name: "9axis", axes: ["X", "Y", "Z", "A", "B", "C", "U", "V", "W"], kins: null };

const strip = (page: Page) => page.locator('[data-strip="jog"]');
const pages = (page: Page) => page.getByRole("radiogroup", { name: "Jog axes", exact: true });
const turn = (page: Page, name: string) => pages(page).getByRole("radio", { name, exact: true }).click();
const keys = async (page: Page) => (await strip(page).locator(".jogLabel").filter({ visible: true }).allInnerTexts()).sort();
const both = (axes: string) => [...axes.split(" ").flatMap(l => [`${l}+`, `${l}-`]), "Stop"].sort();
async function sent(): Promise<{ cmd?: string; axis?: number; vel?: number; lease?: number }[]> {
  return (await ctl({ op: "lastCmds" }) as { cmds?: { cmd?: string }[] }).cmds ?? [];
}

for (const [profile, labels] of [[XYZAC, ["X Y Z", "A C"]], [TWP, ["X Y Z", "A B C"]], [XYZUVW, ["X Y Z", "U V W"]],
  [NINE, ["X Y Z", "A B C", "U V W"]]] as [Profile, string[]][]) {
  for (const viewport of VIEWPORTS) {
    test(`${profile.name}, ${viewport.name}: a page per group, whole and in one place`, async ({ page }, info) => {
      await openLayout(page, profile, viewport);
      await expect(pages(page).getByRole("radio")).toHaveText(labels);
      const place = async () => ({ jog: await strip(page).boundingBox(), setup: await page.locator('[data-strip="setup"]').boundingBox() });
      const before = await place();
      for (const label of labels) {
        await turn(page, label);
        await settleLayout(page);
        expect(await keys(page), label).toEqual(both(label));
        await assertLayout(strip(page), await measureLayout(strip(page), `${profile.name}-${viewport.name}-${label}`), info);
        expect(await place(), "turning a page moves nothing").toEqual(before);
        const cut = await strip(page).locator(".jogBtn").filter({ visible: true }).evaluateAll(all => all.flatMap(b => {
          const r = b.getBoundingClientRect(), t = b.querySelector(".jogInner")!.getBoundingClientRect();
          return t.left < r.left || t.right > r.right || t.top < r.top || t.bottom > r.bottom || r.width < 44 || r.height < 36
            ? [`${(b as HTMLElement).innerText} ${Math.round(r.width)} × ${Math.round(r.height)}`] : [];
        }));
        expect(cut, `${label}: every key holds its text`).toEqual([]);
      }
    });
  }
}

test("a machine with X Y Z alone has no pages", async ({ page }) => {
  await openLayout(page, XYZ, VIEWPORTS[4]);
  await expect(pages(page)).toHaveCount(0);
  expect(await keys(page)).toEqual(both("X Y Z"));
});

test("turning a page stops a running jog; each page jogs its own axes at their own speed", async ({ page }) => {
  // the INI's two defaults, told apart (without them both are 10)
  await openLayout(page, NINE, VIEWPORTS[4], () => ctl({ op: "setViewerInit", data: { units: "mm", axes: NINE.axes, parts: [], kinematics: [],
    stl_base_url: "/machine/", ini_config: { default_jog_velocity: 20, max_jog_velocity: 40, default_angular_jog_velocity: 7, max_angular_jog_velocity: 30 } } }));
  await turn(page, "U V W");
  await ctl({ op: "clearCmds" });
  const press = (name: string, type: string, pointerId: number) => strip(page).getByRole("button", { name, exact: true })
    .dispatchEvent(type, { pointerId, isPrimary: true, button: 0, bubbles: true });
  await press("V-", "pointerdown", 7);
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "jog_cont").map(c => c.axis)).toEqual([7]);
  const v = (await sent()).find(c => c.cmd === "jog_cont")!;
  await turn(page, "A B C");
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "jog_lease_end").map(c => c.lease)).toEqual([v.lease]);
  await press("B+", "pointerdown", 8);
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "jog_cont").map(c => c.axis)).toEqual([7, 4]);
  const b = (await sent()).filter(c => c.cmd === "jog_cont")[1]!;
  expect([v.vel, b.vel], "degrees and millimetres have a speed each").toEqual([-20, 7]);
  await ctl({ op: "clearCmds" });
  await strip(page).getByRole("button", { name: "Stop", exact: true }).click();
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "jog_stop").map(c => c.axis)).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8]);
});

test("turning a page stops a stick's jog too, until the stick was at rest; the page shown stops none", async ({ page }) => {
  await page.addInitScript(() => {
    const pad = { id: "Test Pad (Vendor: 045e Product: 028e)", index: 0, connected: true, mapping: "standard", timestamp: 0,
                  axes: [0, 0, 0, 0], buttons: Array.from({ length: 17 }, () => ({ pressed: false, touched: false, value: 0 })) };
    (window as unknown as { __pad: typeof pad }).__pad = pad;
    Object.defineProperty(navigator, "getGamepads", { value: () => [pad, null, null, null] });
  });
  await openLayout(page, XYZAC, VIEWPORTS[4]);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { gamepad: { jogEnabled: true, mapping: { btn_rt: "dead_man" } } } } });
  const stick = (x: number) => page.evaluate(v => { (window as unknown as { __pad: { axes: number[] } }).__pad.axes[0] = v; }, x);
  await page.waitForTimeout(300);   // the pad is seen at rest first
  await page.evaluate(() => { Object.assign((window as unknown as { __pad: { buttons: object[] } }).__pad.buttons[7]!, { pressed: true, value: 1 }); });   // the dead man (RT)
  const of = async (cmd: string) => (await sent()).filter(c => c.cmd === cmd);
  await ctl({ op: "clearCmds" });
  await stick(1);
  await expect.poll(async () => (await of("jog_cont")).length).toBeGreaterThan(0);
  const lease = (await of("jog_cont"))[0]!.lease;
  await turn(page, "X Y Z");
  await page.waitForTimeout(300);
  expect(await of("jog_lease_end"), "it runs on").toEqual([]);
  await turn(page, "A C");
  await expect.poll(async () => (await of("jog_lease_end")).map(c => c.lease)).toEqual([lease]);
  await ctl({ op: "clearCmds" });
  await stick(0.9);
  await expect(pages(page).getByRole("radio", { name: "A C", exact: true })).toBeChecked();
  await page.waitForTimeout(400);   // several looks at the pad: none may start it again
  expect(await of("jog_cont"), "spent until it was at rest").toEqual([]);
  await stick(0);
  await page.waitForTimeout(100);
  await stick(1);
  await expect.poll(async () => (await of("jog_cont")).length, "every axis, whichever page is shown").toBeGreaterThan(0);
  await stick(0);
});

test("a disarmed screen turns the pages and stops; its jog keys are closed", async ({ page }) => {
  await openLayout(page, XYZAC, VIEWPORTS[4]);
  await setLayoutState(page, XYZAC, "disarmed");
  await turn(page, "A C");
  await expect(strip(page).getByRole("button", { name: "A+", exact: true })).toBeDisabled();
  await expect(strip(page).getByRole("button", { name: "Stop", exact: true })).toBeEnabled();
});

/** The keyboard jogs, U V W is shown: what the next arrow does depends on the focus alone. */
async function nineOnUvw(page: Page) {
  await openLayout(page, NINE, VIEWPORTS[4]);
  await ctl({ op: "raw", frame: { type: "settings_init", settings: { keyboard: { jogEnabled: true, buttonsEnabled: true } } } });
  await turn(page, "U V W");
  await expect(pages(page).getByRole("radio", { name: "U V W", exact: true })).toBeChecked();
}
const focusIn = (page: Page) => page.evaluate(() => {
  const el = document.activeElement;
  return el?.closest(".pageChoice") ? "choice" : el?.closest(".stepBlock") ? "step" : el?.closest(".jogPages") ? "key" : el?.tagName;
});

for (const [to, holder] of [[XYZAC, "choice"], [XYZ, "step"]] as const) {
  for (const from of ["key", "choice"]) {
    for (const gap of [false, true]) {
      test(`another machine without the shown group (${to.name}), focus on a ${from}${gap ? ", connection lost between" : ""}: no arrow jogs`, async ({ page }) => {
        await nineOnUvw(page);
        const el = from === "key" ? strip(page).getByRole("button", { name: "W+", exact: true })
          : pages(page).getByRole("radio", { name: "U V W", exact: true });
        await el.focus();
        await expect(el).toBeFocused();
        if (gap) {
          await ctl({ op: "refuseWs", on: true });
          try {
            await ctl({ op: "shutdownClose" });
            await expect(page.locator(".pill.armed")).toHaveCount(0);
            await expect.poll(() => focusIn(page), "the key is closed, the choice is not").toBe("choice");
            await ctl({ op: "setAxes", axes: to.axes });
          } finally {
            await ctl({ op: "refuseWs", on: false });
          }
          await expect(page.locator(".pill.armed")).toHaveCount(1, { timeout: 20000 });
          await ctl({ op: "raw", frame: { type: "settings_init", settings: { keyboard: { jogEnabled: true, buttonsEnabled: true } } } });
        } else {
          await ctl({ op: "setAxes", axes: to.axes });
        }
        await expect(page.locator("input.setupInput")).toHaveCount(to.axes.length);
        await expect.poll(() => focusIn(page)).toBe(holder);
        expect(await keys(page)).toEqual(both("X Y Z"));
        await ctl({ op: "clearCmds" });
        const step = strip(page).getByRole("radiogroup", { name: "Jog step", exact: true }).getByRole("radio", { checked: true });
        const chosen = await step.getAttribute("data-label");
        await page.keyboard.press("ArrowRight", { delay: 300 });
        await settleLayout(page);
        expect((await sent()).filter(c => c.cmd?.startsWith("jog_"))).toEqual([]);
        expect(await step.getAttribute("data-label"), "nor chooses another step").toBe(chosen);
      });
    }
  }
}

test("a jog key closed under the focus gives it to the choice; a focus that went elsewhere is left alone", async ({ page }) => {
  await nineOnUvw(page);
  await strip(page).getByRole("button", { name: "W+", exact: true }).focus();
  await setLayoutState(page, NINE, "disarmed");
  await expect.poll(() => focusIn(page)).toBe("choice");
  const other = page.getByRole("tab", { name: "MDI", exact: true });
  await other.focus();
  await setLayoutState(page, NINE, "homed");
  await ctl({ op: "setAxes", axes: XYZ.axes });
  await expect(pages(page)).toHaveCount(0);
  await expect(other).toBeFocused();
});

test("a group that goes stops a running jog once, and is not chosen again when it comes back", async ({ page }) => {
  await nineOnUvw(page);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await ctl({ op: "clearCmds" });
  await page.keyboard.down("ArrowRight");
  await expect.poll(async () => (await sent()).filter(c => c.cmd === "jog_cont").length).toBe(1);
  const lease = (await sent()).find(c => c.cmd === "jog_cont")!.lease;
  const ended = async () => (await sent()).filter(c => c.cmd === "jog_lease_end").map(c => c.lease);
  await ctl({ op: "setAxes", axes: XYZAC.axes });
  await expect.poll(ended, "before the key is let go").toEqual([lease]);
  await page.keyboard.up("ArrowRight");
  await ctl({ op: "setAxes", axes: NINE.axes });
  await expect(pages(page).getByRole("radio")).toHaveCount(3);
  await expect(pages(page).getByRole("radio", { name: "X Y Z", exact: true })).toBeChecked();
  expect(await ended()).toEqual([lease]);
});
