import { defineConfig } from '@playwright/test';
import full from './playwright.config';
export default defineConfig({ ...full, webServer: [], workers: 1, retries: 0,
  testMatch: /(?:codex-r547|soft-limit)\.spec\.ts$/, reporter: [['list'],['json',{outputFile:'/tmp/codex-r547-review/browser.json'}]],
  timeout: 25000 });
