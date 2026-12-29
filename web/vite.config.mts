import { readFile } from "node:fs/promises";
import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import { tanstackRouter } from "@tanstack/router-plugin/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin, type ViteDevServer } from "vite";

/** Paths the API serves on the web app's origin; production routes them at the ingress. */
const API_PREFIXES = ["/api", "/.well-known/oauth-protected-resource", "/.well-known/oauth-authorization-server"];

/**
 * The Share Link page's script. The API sends that page and names this file in it, so the
 * build keeps the name fixed (what it imports is fingerprinted as usual).
 */
const SHARE_ENTRY = { served: "/share/entry.js", built: "share/entry.js", source: "/src/share-entry.tsx" };

/**
 * The dev server has no built file to serve under the Share Link script's fixed name, so
 * it answers with a module that loads the source, after what React's dev transform needs.
 */
function shareEntryInDev(): Plugin {
  return {
    name: "share-entry-in-dev",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        if ((request.url ?? "").split("?")[0] !== SHARE_ENTRY.served) return next();
        response.setHeader("Content-Type", "text/javascript");
        response.end(
          [
            `import { injectIntoGlobalHook } from "/@react-refresh";`,
            `injectIntoGlobalHook(window);`,
            `window.$RefreshReg$ = () => {};`,
            `window.$RefreshSig$ = () => (type) => type;`,
            `import(${JSON.stringify(SHARE_ENTRY.source)});`,
          ].join("\n"),
        );
      });
    },
  };
}

/**
 * The response headers the production web server (nginx/default.conf.template) puts on
 * pages, so the dev and preview servers refuse framing the same way.
 */
function pageHeaders(): Plugin {
  const apply = (server: { middlewares: ViteDevServer["middlewares"] }) => {
    server.middlewares.use((request, response, next) => {
      const path = (request.url ?? "/").split("?")[0];
      response.setHeader("X-Frame-Options", "DENY");
      if (path === "/login" || path === "/login/" || path.startsWith("/oauth/")) {
        response.setHeader("Content-Security-Policy", "frame-ancestors 'none'");
      }
      next();
    });
  };
  return { name: "page-headers", configureServer: apply, configurePreviewServer: apply };
}

/**
 * Asks the browser for the text font as soon as it reads the page, instead of after the
 * stylesheet names it, so the first text is drawn in its own font.
 */
function preloadFont(): Plugin {
  return {
    name: "preload-font",
    transformIndexHtml: {
      order: "post",
      handler(_html, context) {
        const font = Object.keys(context.bundle ?? {}).find((file) =>
          /geist-latin-wght-normal-[^/]+\.woff2$/.test(file),
        );
        if (!font) return [];
        return [
          {
            tag: "link",
            attrs: { rel: "preload", as: "font", type: "font/woff2", href: `/${font}`, crossorigin: "" },
            injectTo: "head-prepend",
          },
        ];
      },
    },
  };
}

/**
 * Answers a Share Link as the production web server does (nginx/default.conf.template):
 * the API sends the page, with its own status and link-preview card, and when the API
 * can't, the reader gets the web app's own "can't be shown right now" page.
 */
function sharePage(backendUrl: string): Plugin {
  const apply = (server: { middlewares: ViteDevServer["middlewares"] }) => {
    server.middlewares.use(async (request, response, next) => {
      const token = /^\/s\/([A-Za-z0-9_-]+)$/.exec((request.url ?? "").split("?")[0])?.[1];
      if (!token || request.method !== "GET") return next();
      try {
        const answer = await fetch(`${backendUrl}/api/v1/public/shared-transcripts/${token}/page`, {
          headers: { "x-forwarded-host": request.headers.host ?? "localhost", "x-forwarded-proto": "http" },
          signal: AbortSignal.timeout(10_000),
        });
        if (answer.status < 500) {
          const body = await answer.text();
          response.statusCode = answer.status;
          answer.headers.forEach((value, name) => {
            if (!["content-encoding", "content-length", "transfer-encoding", "connection"].includes(name)) {
              response.setHeader(name, value);
            }
          });
          response.end(body);
          return;
        }
      } catch {
        // Unreachable or too slow: answered below, like a failure.
      }
      response.statusCode = 503;
      response.setHeader("Content-Type", "text/html; charset=utf-8");
      response.setHeader("Content-Security-Policy", SHARE_UNAVAILABLE_POLICY);
      response.setHeader("X-Robots-Tag", "noindex, nofollow");
      response.setHeader("Referrer-Policy", "no-referrer");
      response.setHeader("Cache-Control", "private, no-store");
      response.end(await readFile(new URL("./public/share/unavailable.html", import.meta.url)));
    });
  };
  return { name: "share-page", configureServer: apply, configurePreviewServer: apply };
}

/** The fallback page is a file, so its stylesheet can't carry a per-response nonce. */
const SHARE_UNAVAILABLE_POLICY =
  "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; " +
  "font-src 'self'; connect-src 'none'; manifest-src 'self'; base-uri 'none'; form-action 'none'; " +
  "frame-ancestors 'none'; object-src 'none'";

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
    plugins: [
      tanstackRouter({ target: "react", autoCodeSplitting: true }),
      react(),
      tailwindcss(),
      pageHeaders(),
      preloadFont(),
      shareEntryInDev(),
      sharePage(backendUrl),
    ],
    resolve: {
      alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
    },
    server: { port: 3000, strictPort: true, proxy },
    preview: { port: 3000, strictPort: true, proxy },
    build: {
      outDir: "dist",
      sourcemap: false,
      rolldownOptions: {
        input: { index: "index.html", share: SHARE_ENTRY.source.slice(1) },
        output: {
          entryFileNames: (chunk) => (chunk.name === "share" ? SHARE_ENTRY.built : "assets/[name]-[hash].js"),
        },
      },
    },
  };
});
