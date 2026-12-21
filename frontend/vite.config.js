import { defineConfig } from 'vite'
import { fileURLToPath } from 'node:url'

export default defineConfig(({ mode }) => ({
  resolve: { alias: { '@ui': fileURLToPath(new URL(
    mode === 'offline' ? './offline.tsx' : './ui.tsx', import.meta.url
  )) } },
  server: { proxy: { '/health': 'http://127.0.0.1:8000', '/api': 'http://127.0.0.1:8000' } }
}))
