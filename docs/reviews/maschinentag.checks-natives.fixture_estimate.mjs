// Runs fixture_estimate.ts through the tree's own Vite module runner (as
// scripts/runSimDump.mjs does): node fixture_estimate.mjs <tree> [z] [rows] [len] [pitch]
import path from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
const tree = path.resolve(process.argv[2]);
const { createServer } = await import(pathToFileURL(path.join(tree, "lcnc-webui/node_modules/vite/dist/node/index.js")).href);
globalThis.__FIX_ARGS = process.argv.slice(2);
const here = path.dirname(fileURLToPath(import.meta.url));
const server = await createServer({
  root: path.join(tree, "lcnc-webui"), configFile: false, logLevel: "error",
  server: { middlewareMode: true, watch: null, ws: false, hmr: false, fs: { allow: ["/home/cnc"] } },
  optimizeDeps: { noDiscovery: true, include: [] }, appType: "custom",
});
try { await server.ssrLoadModule("/@fs" + path.join(here, "fixture_estimate.ts")); }
finally { await server.close(); }
