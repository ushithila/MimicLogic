import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// /api/... is forwarded to the Python server, so the browser never needs CORS.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000" } },
});
