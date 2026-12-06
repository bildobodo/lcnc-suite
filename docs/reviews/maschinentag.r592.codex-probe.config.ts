import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/(soft-limit|joint-jog|r592-review)\.spec\.ts/,workers:1,retries:0,
  forbidOnly:true,reporter:[['line'],['json',{outputFile:'/tmp/r592-review/browser.json'}]],
  outputDir:'/tmp/r592-review/browser-results',webServer:[]});
