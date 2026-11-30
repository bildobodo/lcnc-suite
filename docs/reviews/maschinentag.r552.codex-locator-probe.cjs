// R552: actual Playwright locator behavior on an independent page, no app or gateway.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { performance } = require('node:perf_hooks');
const { chromium } = require('/home/cnc/lcnc-suite-sl/lcnc-webui/node_modules/playwright');
const HINT = '[data-btn-hint]';
const NOT_TAKEN = 'Abort not taken — press E-Stop if it still moves';
const NO_REPLY = 'No reply from the gateway — press E-Stop if it moves';

(async () => {
  const browser = await chromium.launch({headless: true});
  const result = {browser: browser.version(), rows: []};
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(250);
    await page.setContent('<!doctype html><div data-btn-hint></div>');
    await page.locator(HINT).evaluate((el, text) => {el.textContent = text;}, NOT_TAKEN);
    const current = await page.locator(HINT).allTextContents();
    assert.equal(current.length, 1);
    assert(current.every(t => t === NOT_TAKEN));
    result.rows.push({case: 'newest answer present', texts: current, accepted: true});

    // The same disappearance the product timer causes: the element is gone.
    await page.locator(HINT).evaluate(el => el.remove());
    let errorName = null;
    let start = performance.now();
    const old = await page.locator(HINT).textContent().catch(e => {errorName = e.name; return null;});
    result.rows.push({case: 'old read after disappearance', text: old, errorName, milliseconds: performance.now() - start});
    assert.equal(errorName, 'TimeoutError');
    assert.equal(old, null);
    start = performance.now();
    const absent = await page.locator(HINT).allTextContents();
    result.rows.push({case: 'new read after disappearance', texts: absent, accepted: absent.every(t => t === NOT_TAKEN), milliseconds: performance.now() - start});
    assert.deepEqual(absent, []);

    await page.setContent('<!doctype html><div data-btn-hint></div>');
    await page.locator(HINT).evaluate((el, text) => {el.textContent = text;}, NO_REPLY);
    const stale = await page.locator(HINT).allTextContents();
    assert.equal(stale.every(t => t === NOT_TAKEN), false);
    result.rows.push({case: 'older answer present', texts: stale, accepted: false});

    await page.evaluate(text => {
      const el = document.createElement('div'); el.dataset.btnHint = ''; el.textContent = text;
      document.body.append(el);
    }, NOT_TAKEN);
    const mixed = await page.locator(HINT).allTextContents();
    assert.equal(mixed.every(t => t === NOT_TAKEN), false);
    result.rows.push({case: 'new and older answer together', texts: mixed, accepted: false});
  } finally {await browser.close();}
  fs.writeFileSync('/tmp/codex-r552-review/locator-probe.json', JSON.stringify(result,null,2)+'\n');
  console.log(JSON.stringify(result));
})().catch(e => {console.error(e); process.exitCode=1;});
