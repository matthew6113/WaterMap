import { resolve } from 'node:path';
import { defineConfig } from 'vite';

// BASE_PATH is set by the Pages deploy (e.g. /WaterMap/); local dev serves from /.
export default defineConfig({
  base: process.env.BASE_PATH ?? '/',
  build: {
    target: 'es2022',
    sourcemap: true,
    rollupOptions: {
      input: {
        main: resolve(__dirname, 'index.html'),
        about: resolve(__dirname, 'about.html'),
        sources: resolve(__dirname, 'sources.html'),
      },
    },
  },
  test: {
    include: ['tests/unit/**/*.test.ts'],
  },
} as Parameters<typeof defineConfig>[0]);
