/// <reference types="vitest/config" />
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

const src = (p: string) => fileURLToPath(new URL(`./src/${p}`, import.meta.url));

const csp: Plugin = {
  name: "hud-web-csp",
  apply: "build",
  transformIndexHtml: (html) =>
    html.replace(
      "<head>",
      `<head>\n    <meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' data: blob:; worker-src 'self'; manifest-src 'self'; frame-src http://127.0.0.1:* http://localhost:* http://*.ts.net:* https://*.ts.net:*; connect-src 'self' https://api.openai.com https://ntfy.sh https://ntfy.envs.net https://ntfy.adminforge.de http://127.0.0.1:* http://localhost:* http://*.ts.net:* https://*.ts.net:*; object-src 'none'; base-uri 'self'; form-action 'self'" />`,
    ),
};

// Tests and `npm run mock` use the mock IPC; the ipc.web.*.test.ts files cover the real one.
export default defineConfig(({ mode }) => ({
  base: "./",
  plugins: [react(), csp],
  resolve: { alias: { "@ipc": src(mode === "test" || mode === "mock" ? "ipc.mock.ts" : "ipc.web.ts") } },
  build: {
    target: "es2022",
    sourcemap: false,
    outDir: "dist",
    emptyOutDir: true,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["src/test-setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
}));
