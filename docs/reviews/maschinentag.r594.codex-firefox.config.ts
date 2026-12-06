import {defineConfig} from '@playwright/test';
import base from './playwright.firefox.config';
export default defineConfig({...base,testMatch:/hold-stall-mouse\.spec\.ts/,workers:1,retries:0,forbidOnly:true,
 reporter:[['line'],['json',{outputFile:'/tmp/r594-review/firefox.json'}]],outputDir:'/tmp/r594-review/firefox-results',webServer:[]});
