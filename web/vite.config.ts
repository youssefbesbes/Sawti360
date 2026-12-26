/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

/**
 * In development every /api/* request goes to the FastAPI server (web/backend, `npm run dev:api`,
 * uvicorn on port 8000), the same app the Vercel Python function serves in production.
 * SAWTI_API_URL changes the target (e.g. a deployed preview).
 */
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const target = env.SAWTI_API_URL || "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    server: { proxy: { "/api": { target, changeOrigin: true } } },
    test: { environment: "node", include: ["src/**/*.test.ts", "scripts/**/*.test.ts"] },
  };
});
