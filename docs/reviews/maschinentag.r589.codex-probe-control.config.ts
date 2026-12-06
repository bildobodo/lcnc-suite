import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/(r589-review|preview-failed|preview-failed\.viewer)\.spec\.ts/,workers:1,retries:0,
  forbidOnly:true,reporter:[['line'],['json',{outputFile:'/tmp/r589-review/browser-control.json'}]],
  outputDir:'/tmp/r589-review/browser-results-control',webServer:[]});
