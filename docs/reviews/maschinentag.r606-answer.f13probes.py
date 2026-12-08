"""Make R606 MT-I99 counterprobes: copies of hold-stall-mouse.spec.ts with
injections in the F13 test's FIRST attempt only. Usage: f13probes.py <e2e dir>"""
import sys
from pathlib import Path

e2e = Path(sys.argv[1])
src = (e2e / "hold-stall-mouse.spec.ts").read_text()


def rep(s, old, new):
    assert s.count(old) == 1, old[:70]
    return s.replace(old, new)


def base(s):
    s = rep(s, "    await page.evaluate(() => {\n      const w = window as unknown as { __f13: F13; __f13Sends",
            "    await page.evaluate((first) => {\n      const w = window as unknown as { __f13: F13; __f13Sends")
    s = rep(s, "      }, { once: true });\n    });\n    await page.mouse.down();",
            "      }, { once: true });\n    }, attempt === 1);\n    await page.mouse.down();")
    s = rep(s, "        requestAnimationFrame(() => requestAnimationFrame(frame => {",
            "        READ_DEF\n        READ(frame => {\n          REMOVE")
    s = rep(s, "          w.__f13.duration = typeof d === \"number\" ? d : null;\n        }));",
            "          w.__f13.duration = typeof d === \"number\" ? d : null;\n        });")
    return s


DEF = "const READ = (cb: FrameRequestCallback) => requestAnimationFrame(() => requestAnimationFrame(cb));"
LATE = lambda ms: ("const READ = (cb: FrameRequestCallback) => first ? setTimeout(() => requestAnimationFrame(cb), %d)"
                   " : requestAnimationFrame(() => requestAnimationFrame(cb));" % ms)
REMOVE = 'if (first) document.querySelector<HTMLElement>("button.holding")?.classList.remove("holding");'
DEFER = """      if (first) {
        const inner = Worker.prototype.postMessage;
        Worker.prototype.postMessage = function (this: Worker, m: unknown, t?: Transferable[] | StructuredSerializeOptions) {
          const msg = m as { type?: string; cmd?: string } | null;
          if (msg && msg.type === "send" && msg.cmd === "unhome_all") {
            setTimeout(() => inner.call(this, m, t as StructuredSerializeOptions | undefined), 200); return;
          }
          return inner.call(this, m, t as StructuredSerializeOptions | undefined);
        } as typeof Worker.prototype.postMessage;
      }
      window.addEventListener("pointerdown", () => {"""
POLL = "    await expect.poll(() => page.evaluate(() => (window as unknown as { __f13: F13 }).__f13.since ?? null)).not.toBeNull();\n"
LATE_STALL = POLL + """    if (attempt === 1) {
      expect(await readHints(page), "PROBE: no stall hint before the later stall").not.toContain(STALL_HINT);
      expect(await page.evaluate(() => (window as unknown as { __f13Sends: number[] }).__f13Sends.length), "PROBE: nothing sent before").toBe(0);
      await page.evaluate(() => { const t = performance.now(); while (performance.now() - t < 300) { /* probe */ } });
      await expect(page.locator("[data-btn-hint]")).toHaveText(STALL_HINT);
      console.log("PROBE late stall shown after the read");
    }
"""
LOG_SENDS = """    await page.mouse.up();
    await sleep(300);
    console.log("PROBE attempt " + attempt + " sends " + JSON.stringify(await page.evaluate(() => (window as unknown as { __f13Sends: number[]; __f13: F13 }).__f13Sends.map(x => x - ((window as unknown as { __f13: F13 }).__f13.press ?? 0)))));
"""


PRE = POLL + """    if (attempt === 1) {
      const pre = await page.evaluate(() => (window as unknown as { __f13: F13 }).__f13);
      if ((pre.hintsAtRead ?? []).length) throw new Error("PROBE INCONCLUSIVE: a stall before the read " + JSON.stringify(pre));
    }
"""


def make(name, read, remove, defer=False, late_stall=False, stall_first=False, pre=False):
    s = base(src)
    s = rep(s, "    await open(page);\n    await record(page);\n",
            "    await open(page);\n    if (attempt === 1) await sleep(1500);          // PROBE: the page's start work settles\n    await record(page);\n")
    if pre:
        s = rep(s, POLL, PRE)
    s = s.replace("READ_DEF", read).replace("          REMOVE", "          " + remove if remove else "")
    if defer:
        s = rep(s, "      }\n      window.addEventListener(\"pointerdown\", () => {", "      }\n" + DEFER)
    if late_stall:
        s = rep(s, POLL, LATE_STALL)
    if stall_first:
        s = rep(s, "        w.__f13.press = press;\n",
                "        w.__f13.press = press;\n        if (first) setTimeout(() => { const t = performance.now(); while (performance.now() - t < 300) { /* stall */ } }, 0);\n")
    s = rep(s, "    await page.mouse.up();\n    await sleep(300);                                // the hold's own end (a stall's hint) is in by now\n",
            LOG_SENDS)
    (e2e / f"r606p-{name}.spec.ts").write_text(s)


make("latehint", DEF, REMOVE, late_stall=True)        # expected RED (a hint after the read excuses nothing)
make("latefire", LATE(520), REMOVE, defer=True, pre=True)       # expected RED (a send after the read excuses nothing)
make("latefirectl", LATE(520), REMOVE, pre=True)                 # expected GREEN (the send before the read excuses)
make("stallfirst", LATE(350), "", stall_first=True)    # expected GREEN (the stall's hint before the read excuses)
print("made", sorted(p.name for p in e2e.glob("r606p-*.spec.ts")))
