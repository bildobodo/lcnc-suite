import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { httpRestartPing } from './viteHttpRestartPing'

// https://vite.dev/config/
export default defineConfig({
  // httpRestartPing: dev only — Vite's restart ping over HTTP, so it cannot
  // hold the browser's one-connecting-WebSocket-per-IP slot the gateway socket
  // needs after a suite restart (see viteHttpRestartPing.ts).
  plugins: [vue(), httpRestartPing()],
  build: {
    assetsDir: 'static',  // avoid conflict with gateway /assets mount (machine STLs)
    rollupOptions: {
      output: {
        // Split the heavy 3D vendor code into its own chunk (issue #23). Three.js
        // + troika dominate the bundle and change rarely, so isolating them keeps
        // the main app chunk smaller and lets the viewer code cache across app
        // updates. msgpack likewise.
        manualChunks(id) {
          if (id.includes('node_modules/three') || id.includes('troika')) return 'three'
          if (id.includes('node_modules/@msgpack')) return 'msgpack'
        },
      },
    },
  },
  server: {
    proxy: {
      // NOTE: in dev the app's WebSocket does NOT use this proxy — lcncWs builds
      // ws://<hostname>:8000 directly (the deadman heartbeat must not ride the
      // single-threaded dev server: a transform storm delayed relayed frames
      // > 3 s and false-disarmed the client). Override the gateway port via
      // VITE_GATEWAY_PORT if it isn't 8000. The /ws entry below stays only as
      // a fallback for manual testing.
      '/ws': {
        target: 'http://127.0.0.1:8000',
        ws: true,
      },
      '/files': 'http://127.0.0.1:8000',
      '/gcode': 'http://127.0.0.1:8000',
      '/preview': 'http://127.0.0.1:8000',
      '/surface_points': 'http://127.0.0.1:8000',
      '/surface_scan': 'http://127.0.0.1:8000',
      '/comp_grid': 'http://127.0.0.1:8000',
      '/upload': 'http://127.0.0.1:8000',
      '/save': 'http://127.0.0.1:8000',
      '/hal': 'http://127.0.0.1:8000',
      '/g30': 'http://127.0.0.1:8000',
      '/assets': 'http://127.0.0.1:8000',
      '/import-tool-library': 'http://127.0.0.1:8000',
      '/tool-library-file': 'http://127.0.0.1:8000',
      '/telemetry': 'http://127.0.0.1:8000',
      // Package 5's macro routes, the sub view's source, the page-hide
      // settings beacon and the camera stream: missing here, dev answered
      // with index.html ("JSON parse error" in the Macros tab, live
      // 2026-10-02). src/viteProxyCoverage.test.ts ties this list to the
      // gateway's routes.
      '/macros': 'http://127.0.0.1:8000',
      '/macro': 'http://127.0.0.1:8000',
      '/macro-upload': 'http://127.0.0.1:8000',
      '/tool-table': 'http://127.0.0.1:8000',
      '/subfile': 'http://127.0.0.1:8000',
      '/settings': 'http://127.0.0.1:8000',
      '/devices': 'http://127.0.0.1:8000',
      '/camera': 'http://127.0.0.1:8000',
    },
  },
})
