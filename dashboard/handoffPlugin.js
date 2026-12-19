import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// Serve and build the same standalone document. The offline file must work
// after cancellation, without an API, a module server or internet access.
const dir = new URL("./src/handoff/", import.meta.url);
const sources = { styles: "handoff.css", worker: "check.js", view: "view.js" };
const read = (name) => readFileSync(new URL(name, dir), "utf8");

function render() {
  let page = read("handoff.html");
  for (const [slot, file] of Object.entries(sources)) {
    const marker = "/* checker " + slot + " */";
    if (!page.includes(marker)) throw new Error("Missing checker slot " + slot);
    // Chromium cannot load an ES module blob worker from a file: page.
    // Only the public function exports used by Node tests need to be stripped.
    const content = slot === "worker" ? read(file).replace(/^export (?=(?:async )?function\*? )/gm, "") + "\n" + read("worker.js") : read(file);
    if (/<\/(script|style)/i.test(content)) throw new Error("Unsafe closing tag in " + file);
    page = page.replace(marker, () => content);
  }
  return page;
}

export function handoffPlugin() {
  return {
    name: "attainly-offline-handoff",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (!["/app/handoff.html", "/handoff.html"].includes(req.url?.split("?")[0])) return next();
        res.setHeader("Content-Type", "text/html; charset=utf-8");
        res.end(render());
      });
    },
    buildStart() {
      for (const name of ["handoff.html", "worker.js", ...Object.values(sources)]) {
        this.addWatchFile(fileURLToPath(new URL(name, dir)));
      }
    },
    generateBundle() {
      this.emitFile({ type: "asset", fileName: "handoff.html", source: render() });
    },
  };
}
