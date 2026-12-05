import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/r581-review\.spec\.ts|camera\.spec\.ts|strip-fit\.spec\.ts/,workers:1,retries:0,forbidOnly:true,reporter:[['line'],['json',{outputFile:'/tmp/r581-review/report.json'}]],outputDir:'/tmp/r581-review/test-results',webServer:[]});
