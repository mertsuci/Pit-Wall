import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run dev` proxies to the running web container
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8050", "/ws": { target: "ws://127.0.0.1:8050", ws: true } } },
});
