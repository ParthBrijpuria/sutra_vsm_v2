import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The engine (FastAPI) serves the built UI in production and listens on 127.0.0.1:8787 in development.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
  server: {
    // The mock event source imports the recorded fixtures from ../fixtures.
    fs: { allow: ['..'] },
    proxy: {
      '/api': { target: 'http://127.0.0.1:8787', ws: true },
    },
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'], setupFiles: ['src/test/setup.ts'],
    testTimeout: 20_000, // on a busy computer the longest screen test needs more than the default 5 s
  },
})
