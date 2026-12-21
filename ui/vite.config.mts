import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import { tanstackRouter } from "@tanstack/router-plugin/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin, type ViteDevServer } from "vite";

/** Paths the API serves on the web app's origin; production routes them at the ingress. */
const API_PREFIXES = [
  "/api",
  "/.well-known/oauth-protected-resource",
  "/.well-known/oauth-authorization-server",
];

/**
 * The response headers the production web server (nginx/default.conf.template) puts on
 * pages, so the dev and preview servers refuse framing the same way.
 */
function pageHeaders(): Plugin {
  const apply = (server: { middlewares: ViteDevServer["middlewares"] }) => {
    server.middlewares.use((request, response, next) => {
      const path = (request.url ?? "/").split("?")[0];
      response.setHeader("X-Frame-Options", "DENY");
      if (path === "/login" || path.startsWith("/oauth/")) {
        response.setHeader("Content-Security-Policy", "frame-ancestors 'none'");
      }
      next();
    });
  };
  return { name: "page-headers", configureServer: apply, configurePreviewServer: apply };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const backendUrl = env.BACKEND_URL || "http://localhost:8000";
  const proxy = {
    ...Object.fromEntries(API_PREFIXES.map((prefix) => [prefix, { target: backendUrl, changeOrigin: false }])),
    // Public developer content lives on the Product API.
    "^/llms(-full)?\\.txt$": {
      target: backendUrl,
      rewrite: (path: string) => `/api/v1${path}`,
    },
  };

  return {
    // The router plugin must run before the React plugin.
    plugins: [tanstackRouter({ target: "react", autoCodeSplitting: true }), react(), tailwindcss(), pageHeaders()],
    resolve: {
      alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
    },
    server: { port: 3000, strictPort: true, proxy },
    preview: { port: 3000, strictPort: true, proxy },
    build: { outDir: "dist", sourcemap: false },
  };
});
