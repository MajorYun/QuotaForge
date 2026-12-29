import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: Number(process.env.QF_VITE_PORT || 5173),
    strictPort: true,
    proxy: {
      '/api': {
        target: process.env.QF_API_TARGET || 'http://127.0.0.1:8765',
        changeOrigin: false,
        ws: true,
      },
    },
  },
  optimizeDeps: {
    exclude: ['monaco-editor'],
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 1400,
    rollupOptions: {
      output: {
        manualChunks: {
          react: ['react', 'react-dom', 'react-router-dom'],
          data: ['@tanstack/react-query', '@tanstack/react-virtual'],
          markdown: ['react-markdown', 'remark-gfm'],
          editor: ['@monaco-editor/react'],
          terminal: ['@xterm/xterm', '@xterm/addon-fit', '@xterm/addon-web-links'],
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    css: false,
    pool: 'forks',
    poolOptions: { forks: { singleFork: true } },
  },
})
