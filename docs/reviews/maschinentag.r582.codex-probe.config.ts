import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/r58[12]-review\.spec\.ts|camera\.spec\.ts/,workers:1,retries:0,forbidOnly:true,reporter:[['line'],['json',{outputFile:'/tmp/r582-review/report.json'}]],outputDir:'/tmp/r582-review/test-results',webServer:[]});
