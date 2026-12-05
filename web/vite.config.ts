import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';

// `npm run dev` serves the page with hot reload and forwards the API and WebSocket to `utone-tuner gui` (8765).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': 'http://localhost:8765',
      '/ws': {target: 'ws://localhost:8765', ws: true},
    },
  },
});
