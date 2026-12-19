// Two IIFEs let the same React view and comparison worker run over file://.
// Vite includes the project's React and transforms JSX in the build. There are
// no fonts, chunks, runtime CDN requests or backend calls in the saved file.
import { build } from "vite";
import { fileURLToPath } from "node:url";
import { readFileSync, readdirSync } from "node:fs";

const root = fileURLToPath(new URL(".", import.meta.url));
const folder = new URL("./src/agency/", import.meta.url);
const path = (name) => fileURLToPath(new URL(name, folder));
const read = (name) => readFileSync(path(name), "utf8");

async function bundle(entry) {
  const out = await build({
    root, configFile: false, envFile: false, publicDir: false, logLevel: "error",
    esbuild: { jsx: "automatic" },
    define: { "process.env.NODE_ENV": '"production"' },
    build: {
      target: "es2022", minify: "esbuild", write: false, emptyOutDir: false,
      lib: { entry: path(entry), name: "AttainlyPilot", formats: ["iife"] },
      rollupOptions: { output: { inlineDynamicImports: true } },
    },
  });
  const chunks = (Array.isArray(out) ? out : [out]).flatMap((x) => x.output);
  if (chunks.length !== 1 || chunks[0].type !== "chunk" || chunks[0].imports.length) {
    throw Error("The offline pilot requires one self-contained chunk per entry.");
  }
  return chunks[0].code;
}

async function render() {
  const [worker, app] = await Promise.all([bundle("worker.js"), bundle("main.jsx")]);
  let html = read("agency.html");
  for (const [slot, content] of Object.entries({ worker, app, styles: read("agency.css") })) {
    const marker = "/* pilot " + slot + " */";
    if (!html.includes(marker) || /<\/(?:style|script)/i.test(content)) throw Error("Invalid pilot slot " + slot);
    html = html.replace(marker, () => content);
  }
  return html;
}

export function agencyPlugin() {
  return {
    name: "attainly-offline-agency-pilot",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        if (!["/agency.html", "/app/agency.html"].includes(req.url?.split("?")[0])) return next();
        try {
          const html = await render();
          res.setHeader("Content-Type", "text/html; charset=utf-8");
          res.end(html);
        } catch (error) { next(error); }
      });
    },
    buildStart() {
      for (const name of [...readdirSync(folder), "../handoff/check.js"]) this.addWatchFile(path(name));
    },
    async generateBundle() {
      this.emitFile({ type: "asset", fileName: "agency.html", source: await render() });
    },
  };
}
