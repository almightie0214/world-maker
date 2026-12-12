import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  base: '/ui/',
  plugins: [react()],
  build: {
    outDir: 'builds/.check',
    // The entry still carries the design system's shell runtime (AppShell, layers, motion, theme),
    // about 860 kB minified. Pages, overlays and the mobile sheet load lazily on top of it.
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        // React rarely changes; a separate chunk keeps it cached across app deploys.
        // The design system is left to Rollup so page-only components stay in lazy page chunks.
        manualChunks(id) {
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return 'vendor-react';
          return undefined;
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    css: { include: [/shell\.css/, /danger\.css/, /core\.css/, /outputs\.css/, /astryx\.css/] },
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
  },
});
