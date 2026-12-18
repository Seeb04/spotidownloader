import { cp, mkdir, rm, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const sourceDir = join(root, "cadence", "web");
const outDir = process.env.NINAMAN_OUTPUT_DIR
  ? resolve(process.env.NINAMAN_OUTPUT_DIR)
  : join(root, "public");

const rawBase = process.env.NINAMAN_API_URL || "http://127.0.0.1:8000";
const apiBase = rawBase.trim().replace(/\/+$/, "");

await rm(outDir, { recursive: true, force: true });
await mkdir(join(outDir, "assets"), { recursive: true });
await cp(join(sourceDir, "index.html"), join(outDir, "index.html"));
for (const name of ["app.js", "styles.css", "favicon.svg"]) {
  await cp(join(sourceDir, name), join(outDir, "assets", name));
}
await writeFile(
  join(outDir, "config.js"),
  `window.NINAMAN_CONFIG = ${JSON.stringify({ apiBase })};\n`,
  "utf8",
);
console.log(`Built website assets in ${outDir}`);
