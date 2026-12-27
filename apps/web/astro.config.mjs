// @ts-check
import { defineConfig } from 'astro/config';
import node from '@astrojs/node';
import vercel from '@astrojs/vercel';

// Vercel sets VERCEL=1 during its builds; everywhere else (local, Docker) keep the standalone Node server.
const onVercel = process.env.VERCEL === '1';

export default defineConfig({
  output: 'server',
  adapter: onVercel ? vercel() : node({ mode: 'standalone' }),
  trailingSlash: 'never',
  // Fetch the next page on hover/focus so ClientRouter swaps feel instant. The pages' short browser cache
  // (src/lib/server/cache.ts) lets the click reuse the prefetched response.
  prefetch: { prefetchAll: true, defaultStrategy: 'hover' },
  // Keep scripts and styles in files, so the Content-Security-Policy needs no inline exceptions.
  build: { inlineStylesheets: 'never' },
  vite: { build: { assetsInlineLimit: 0 } },
  server: { host: '127.0.0.1', port: 4321 },
});
