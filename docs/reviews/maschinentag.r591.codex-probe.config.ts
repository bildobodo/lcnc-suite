import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/(r591-review|preview-failed|preview-failed\.viewer)\.spec\.ts/,workers:1,retries:0,
  forbidOnly:true,reporter:[['line'],['json',{outputFile:'/tmp/r591-review/browser.json'}]],
  outputDir:'/tmp/r591-review/browser-results',webServer:[]});
