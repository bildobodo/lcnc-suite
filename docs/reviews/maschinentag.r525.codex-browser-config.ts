import { defineConfig } from '@playwright/test';
import full from './playwright.config';
export default defineConfig({...full, workers:1, webServer:[], testMatch:/codex-r525\.spec\.ts$/, reporter:[['list'],['json',{outputFile:'/tmp/codex-r525-review/browser.json'}]], timeout:60000});
