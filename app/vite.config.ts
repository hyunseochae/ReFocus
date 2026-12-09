import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

/**
 * The production CSP in index.html is strict (no inline script, no network).
 * The Vite dev server needs inline preamble scripts, the HMR socket and blob: audio
 * for the mock bridge, so the policy is relaxed for `vite serve` only.
 */
const DEV_CSP = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  'media-src refocus-media: blob:',
  "connect-src 'self' ws:",
].join('; ');

function devCsp(): Plugin {
  return {
    name: 'refocus-dev-csp',
    apply: 'serve',
    transformIndexHtml(html) {
      return html.replace(/(http-equiv="Content-Security-Policy"\s+content=")[^"]*(")/, `$1${DEV_CSP}$2`);
    },
  };
}

export default defineConfig({
  // Loaded through file:// inside Electron, so every asset URL must be relative.
  base: './',
  plugins: [react(), devCsp()],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
  },
});
