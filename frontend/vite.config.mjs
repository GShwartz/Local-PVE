import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  css: {
    modules: {
      localsConvention: 'camelCase',
      generateScopedName: '[name]__[local]--[hash:base64:5]',
    },
    postcss: './postcss.config.js',
  },
  build: {
    target: 'es2022',
    // The Remote Desktop viewer's lazy IronRDP chunk is ~5.9 MB (the WASM is inlined as a data: URL).
    chunkSizeWarningLimit: 8000,
    rollupOptions: {
      output: {
        format: 'es',
      },
    },
  },
  esbuild: {
    target: 'es2022',
  },
  optimizeDeps: {
    // Keep esbuild's pre-bundling away from the WASM bundle (no WASM plugin needed under Vite 4).
    exclude: ['@devolutions/iron-remote-desktop-rdp'],
    esbuildOptions: {
      target: 'es2022',
    },
  },
});
