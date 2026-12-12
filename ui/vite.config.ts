import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react-swc'
import path from "path"

const manualChunkPackages = {
  vendor: ['react', 'react-dom', 'react-router-dom', '@tanstack/react-query', 'react-i18next', 'i18next'],
  radix_ui: ['@radix-ui/react-accordion', '@radix-ui/react-alert-dialog', '@radix-ui/react-avatar', '@radix-ui/react-checkbox', '@radix-ui/react-slot', 'class-variance-authority', 'cmdk', 'sonner'],
  forms: ['react-hook-form', '@hookform/resolvers', 'zod'],
  icons: ['lucide-react'],
  utils: ['date-fns', 'date-fns-tz', 'clsx', 'tailwind-merge'],
}

export default defineConfig({
  plugins: [react()],
  cacheDir: '/app/.vite-cache',
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
      react: path.resolve(__dirname, "./node_modules/react"),
      "react-dom": path.resolve(__dirname, "./node_modules/react-dom"),
      "react/jsx-runtime": path.resolve(__dirname, "./node_modules/react/jsx-runtime.js"),
      "lucide-react": path.resolve(__dirname, "./node_modules/lucide-react"),
      sonner: path.resolve(__dirname, "./node_modules/sonner"),
    },
    dedupe: ['react', 'react-dom', 'react-router-dom', '@tanstack/react-query', 'react-i18next', 'date-fns', 'react-hook-form', '@hookform/resolvers', 'zod'],
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          const normalizedId = id.replaceAll('\\', '/')
          return Object.entries(manualChunkPackages).find(([, packages]) =>
            packages.some(name => normalizedId.includes(`/node_modules/${name}/`))
          )?.[0]
        }
      }
    },
    chunkSizeWarningLimit: 1000
  },
  server: {
    port: 8080,
    host: '0.0.0.0',
    allowedHosts: ['ui', 'localhost', '127.0.0.1', '0.0.0.0', 'demo.yourfinanceworks.com'],
    warmup: {
      clientFiles: ['./src/App.tsx', './src/main.tsx'],
    },
    hmr: {
      clientPort: 443, // Assuming they use HTTPS on the demo site
    },
    fs: {
      allow: [".."],
    },
    watch: {
      usePolling: true,
      interval: 1000,
      ignored: ['**/node_modules/**', '**/.git/**', '**/../yfw-*/**', '**/../api/**'],
    },
  },
})
