import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const require = createRequire(import.meta.url);
const target = process.env.CNC_API_ORIGIN || 'http://127.0.0.1:8000';
const apiProxy = {
  '/api': { target, changeOrigin: true },
  '/health': { target, changeOrigin: true },
};

/**
 * Один origin: в разработке Vite проксирует /api и /health на локальный API,
 * в поставке статика раздаётся из контейнера API по тем же относительным путям.
 */
export default defineConfig(({ mode }) => ({
  plugins: [
    react(),
    {
      name: 'occt-license-notices',
      generateBundle() {
        if (mode === 'desktop') {
          this.emitFile({ type: 'asset', fileName: 'favicon.svg', source: readFileSync('public/favicon.svg') });
        }
        for (const name of ['license.occt.txt', 'license.occt-import-js.txt']) {
          const source = readFileSync(require.resolve('occt-import-js/dist/' + name));
          this.emitFile({ type: 'asset', fileName: 'assets/licenses/' + name, source });
        }
      },
    },
  ],
  server: {
    port: 5173,
    proxy: apiProxy,
  },
  preview: { proxy: apiProxy },
  build: {
    outDir: 'dist',
    copyPublicDir: mode !== 'desktop',
    assetsDir: 'assets',
    sourcemap: false,
    target: 'es2022',
  },
}));
