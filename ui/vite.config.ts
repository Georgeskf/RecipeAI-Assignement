// Development server: `npm run dev` on http://localhost:5173, with /api sent to the API on :8000
// (the same path the nginx container uses in production, so the code never needs CORS).
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": { target: "http://localhost:8000", rewrite: (path) => path.replace(/^\/api/, "") },
    },
  },
});
