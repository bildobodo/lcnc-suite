import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/toolsetter-setup\.spec\.ts|tool-preview\.spec\.ts|tabs\.spec\.ts|jog-lease\.spec\.ts/,workers:1,retries:0,forbidOnly:true,reporter:[['line'],['json',{outputFile:'/tmp/r583-review/browser.json'}]],outputDir:'/tmp/r583-review/browser-results',webServer:[]});
