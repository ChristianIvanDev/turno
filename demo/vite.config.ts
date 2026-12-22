/// <reference types="vitest/config" />
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

/**
 * Política de seguridad del contenido. GitHub Pages no deja poner cabeceras, así que va como
 * <meta>. Solo en la versión publicada: en desarrollo, Vite y React inyectan scripts en línea.
 */
const CSP = [
  "default-src 'self'",
  "script-src 'self' 'wasm-unsafe-eval'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self'",
  "connect-src 'self'",
  "worker-src 'self' blob:",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join('; ');

const politica = (): Plugin => ({
  name: 'politica-de-contenido',
  apply: 'build',
  transformIndexHtml: () => [{ tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: CSP }, injectTo: 'head-prepend' }],
});

export default defineConfig({
  // Publicado en GitHub Pages bajo /turno/
  base: process.env.GITHUB_PAGES ? '/turno/' : '/',
  plugins: [react(), politica()],
  build: { sourcemap: false, target: 'es2022' },
  // La demostración lee ../db: es el mismo SQL de la API.
  server: { fs: { allow: ['..'] } },
  optimizeDeps: { exclude: ['@electric-sql/pglite'] },
  test: { environment: 'node' },
});
