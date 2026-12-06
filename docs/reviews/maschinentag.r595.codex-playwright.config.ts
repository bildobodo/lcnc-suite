import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/(toolsetter.viewer|r595-review)\.spec\.ts/,workers:1,retries:0,forbidOnly:true,
 reporter:[['line'],['json',{outputFile:'/tmp/r595-review/browser.json'}]],outputDir:'/tmp/r595-review/browser-results',webServer:[]});
