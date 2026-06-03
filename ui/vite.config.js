import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const isTauriBuild = process.env.TAURI_ENV_TARGET_TRIPLE !== undefined

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react()],

  // Tauri: don't clear the terminal — Tauri CLI captures output
  clearScreen: false,

  server: {
    port: 5173,
    // Tauri: allow port to shift if 5173 is busy
    strictPort: false,
    proxy: {
      // Proxy all /api requests to the FastAPI backend (browser dev mode)
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      // Proxy WebSocket events (browser dev mode)
      '/ws': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
        changeOrigin: true,
      },
    },
  },

  // Tauri: use env variables for conditional production behavior
  envPrefix: ['VITE_', 'TAURI_ENV_'],

  build: {
    outDir: 'dist',
    // Relative assets so FastAPI StaticFiles and Tauri custom protocol both work
    assetsDir: 'assets',
    // Tauri: smaller sourcemaps in debug, none in production
    sourcemap: isTauriBuild ? false : true,
    // Tauri: ensure chunks are small enough for WebView
    chunkSizeWarningLimit: 1000,
  },
})
