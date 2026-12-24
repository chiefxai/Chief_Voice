import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
const backend = process.env.VOICE_BACKEND_URL || 'http://127.0.0.1:8080';

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1', port: 5173, strictPort: true,
    proxy: {
      '/api': { target: backend, changeOrigin: true, ws: true, rewrite: path => path.replace(/^\/api/, '') },
      '/media': { target: backend, ws: true, changeOrigin: true },
    },
  },
});
