import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev: proxy the API so the browser sees one origin (no CORS needed).
// Prod: Caddy serves the build and proxies /api the same way.
const target = process.env.API_TARGET ?? "http://localhost:8000";
const proxy = { "/api": { target, ws: true }, "/docs": target, "/openapi.json": target };

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy },
  preview: { port: 4173, proxy },
});
