import { defineConfig } from 'vite';
import path from 'node:path';
import { copyFileSync } from 'node:fs';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// Keep ui/public/obs*.html in sync with the canonical src/static/obs*.html.
// Both files must be identical: Python serves src/static/, Tauri/Vite serves public/.
const syncObsHtml = {
  name: 'sync-obs-html',
  buildStart() {
    for (const file of ['obs.html', 'obs-events.html', 'obs-comments.html']) {
      copyFileSync(
        path.join(__dirname, `../src/static/${file}`),
        path.join(__dirname, `public/${file}`),
      );
    }
  },
};

export default defineConfig({
  plugins: [
    tailwindcss(),
    react(),
    syncObsHtml,
  ],
  resolve: {
    alias: {
      '@': path.join(__dirname, 'renderer'),
    },
  },
  build: {
    outDir: '../dist/web',
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    strictPort: true,
  },
});
