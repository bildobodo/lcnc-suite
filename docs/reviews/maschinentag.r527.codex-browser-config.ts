import { defineConfig } from '@playwright/test';
import full from './playwright.config';
export default defineConfig({ ...full, workers: 1, webServer: [],
  testMatch: ['**/banner-abort.spec.ts', '**/contrast.spec.ts'],
  grep: /configuration's name lands between presses|banner's Abort keeps a 3 : 1 edge/,
  reporter: [['list'], ['json', {outputFile:'/tmp/codex-r527-review/browser.json'}]],
});
