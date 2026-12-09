import { defineConfig } from 'vite';

export default defineConfig({
  server: { proxy: { '/api': { target: process.env.CHACOFLOOD_API ?? 'http://127.0.0.1:8000', changeOrigin: false } } },
});
