import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/tabs\.spec\.ts/,workers:1,retries:0,forbidOnly:true,reporter:[['line'],['json',{outputFile:'/tmp/r584-review/browser.json'}]],outputDir:'/tmp/r584-review/browser-results',webServer:[]});
