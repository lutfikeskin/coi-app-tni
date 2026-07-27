import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const backend = env.VITE_API_PROXY_TARGET || "http://127.0.0.1:8080";

  return {
    base: "/app/",
    plugins: [react()],
    server: {
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": backend,
        "/auth": backend,
        // Auth gate HTML pulls tokens/auth CSS from FastAPI static mounts.
        "/static": backend,
      },
    },
    test: {
      environment: "jsdom",
      restoreMocks: true,
    },
  };
});
