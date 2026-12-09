import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Vendor libraries change rarely, so they get their own long-lived chunks.
const VENDOR_CHUNKS: Record<string, string[]> = {
  "vendor-react": [
    "react/",
    "react-dom/",
    "react-router/",
    "react-router-dom/",
    "@remix-run/",
    "scheduler/",
  ],
  "vendor-charts": [
    "recharts",
    "d3-",
    "internmap/",
    "victory-vendor/",
    "decimal.js-light/",
    "lodash/",
    "eventemitter3/",
    "fast-equals/",
    "react-smooth/",
    "react-transition-group/",
    "dom-helpers/",
    "clsx/",
    "tiny-invariant/",
    "react-is/",
    "prop-types/",
  ],
  "vendor-tanstack": ["@tanstack/"],
  "vendor-icons": ["lucide-react/"],
};

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules")) return undefined;
          const path = id.split("node_modules/").pop() ?? "";
          for (const [chunk, prefixes] of Object.entries(VENDOR_CHUNKS)) {
            if (prefixes.some((prefix) => path.startsWith(prefix))) return chunk;
          }
          return undefined;
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
});
