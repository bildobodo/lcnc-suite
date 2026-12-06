import {defineConfig} from '@playwright/test';
import base from './playwright.config';
export default defineConfig({...base,testMatch:/(toolsetter.viewer|hold-stall-mouse|r594-review)\.spec\.ts/,workers:1,retries:0,forbidOnly:true,
 grep:/R594|soft halo|never flicker|mouse:/,reporter:[['line'],['json',{outputFile:'/tmp/r594-review/browser-focused.json'}]],outputDir:'/tmp/r594-review/browser-focused-results',webServer:[]});
