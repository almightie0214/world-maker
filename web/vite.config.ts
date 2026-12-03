import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  base: '/ui/',
  plugins: [react()],
  build: { outDir: 'builds/.check' },
  test: {
    environment: 'jsdom',
    css: { include: [/shell\.css/, /danger\.css/, /core\.css/, /outputs\.css/, /astryx\.css/] },
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
  },
});
