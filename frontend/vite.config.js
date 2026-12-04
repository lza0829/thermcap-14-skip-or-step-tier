import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    // 本地 `npm run dev` 时把 /api 对拍到后端（生产由 nginx 反代 /api/ -> api:12800）
    proxy: {
      "/api": {
        target: process.env.VITE_API_TARGET || "http://127.0.0.1:12800",
        changeOrigin: true,
      },
    },
  },
});
