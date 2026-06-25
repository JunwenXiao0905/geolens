import path from 'node:path';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import vitePluginCesium from 'vite-plugin-cesium';

// Local dev: where the FastAPI agent listens (CLAUDE.md: --port 2024).
const AGENT_TARGET = process.env.VITE_AGENT_TARGET || 'http://localhost:2024';

// Replicates x-dimension's app/api/langgraph/[[...path]]/route.ts rewrite:
//   browser /api/langgraph/<rest>  ->  agent /threads/<rest>
// and the other Next API routes we eliminated by moving off Next.
const PROXY = {
  target: AGENT_TARGET,
  changeOrigin: true,
  secure: false,
} as const;

export default defineConfig({
  plugins: [
    react(),
    // Serves Cesium Assets/ThirdParty/Workers/Widgets to /cesium and sets
    // window.CESIUM_BASE_URL='/cesium' — replaces the next.config.ts webpack
    // alias + the manual public/cesium tree. lib/cesium-config.ts is kept as
    // an idempotent fallback.
    vitePluginCesium(),
  ],
  resolve: {
    alias: { '@': path.resolve(__dirname, 'src') },
  },
  server: {
    port: 5173,
    proxy: {
      '/api/langgraph': {
        ...PROXY,
        rewrite: (p) => p.replace(/^\/api\/langgraph/, '/threads'),
      },
      '/api/runtime': {
        ...PROXY,
        rewrite: (p) => p.replace(/^\/api\/runtime/, ''),
      },
      '/api/ai-webgis-health': {
        ...PROXY,
        rewrite: () => '/system/health',
      },
      // Runtime artifacts served by FastAPI (was app/data/.../generated route)
      '/data/ai-webgis-agent/generated': PROXY,
      '/data/ai-webgis-agent/uploads': PROXY,
    },
  },
  test: {
    environment: 'node',
    globals: true,
    include: ['src/**/*.test.ts'],
  },
});
