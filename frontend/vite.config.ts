import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const apiProxy = {
  '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false },
  '/health': { target: 'http://127.0.0.1:8000', changeOrigin: false },
};

/**
 * Один origin: в разработке Vite проксирует /api и /health на локальный API,
 * в поставке статика раздаётся из контейнера API по тем же относительным путям.
 */
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: apiProxy,
  },
  preview: { proxy: apiProxy },
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    sourcemap: false,
    target: 'es2022',
  },
});
