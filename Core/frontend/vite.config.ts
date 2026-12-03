import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import type { Plugin } from 'vite';

const apiTarget = process.env.XGPT_DEV_API_TARGET ?? 'http://127.0.0.1:41813';

function shellPrecachePlugin(): Plugin {
  let buildAssets: string[] = [];
  return {
    name: 'xgpt-shell-precache',
    apply: 'build',
    generateBundle(_options, bundle) {
      buildAssets = Object.values(bundle)
        .filter((item) => item.fileName.startsWith('assets/') && (
          item.type === 'chunk' || (item.type === 'asset' && item.fileName.endsWith('.css'))
        ))
        .map((item) => `/${item.fileName}`)
        .sort();
    },
    closeBundle() {
      const serviceWorkerPath = resolve(process.cwd(), 'dist/sw.js');
      const source = readFileSync(serviceWorkerPath, 'utf8');
      const cacheHash = createHash('sha256').update(buildAssets.join('\n')).digest('hex').slice(0, 10);
      const updated = source
        .replace("const CACHE_VERSION = 'xgpt-shell-v1';", `const CACHE_VERSION = 'xgpt-shell-${cacheHash}';`)
        .replace('const BUILD_ASSETS = [];', `const BUILD_ASSETS = ${JSON.stringify(buildAssets)};`);
      if (updated === source) throw new Error('Could not inject the XGPT shell precache manifest');
      writeFileSync(serviceWorkerPath, updated, 'utf8');
    },
  };
}

export default defineConfig({
  plugins: [react(), shellPrecachePlugin()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
      },
      '/healthz': {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
  build: {
    sourcemap: false,
    assetsDir: 'assets',
  },
  test: {
    environment: 'node',
    // Android/Termux workers start slowly when many files run in parallel.
    testTimeout: 15000,
  },
});
