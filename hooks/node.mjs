// Lets a script import a project's source as it is: TypeScript, JSX, imports without a file ending, and the paths in tsconfig.json.
import { registerHooks, createRequire, stripTypeScriptTypes } from "node:module";
import { existsSync, readFileSync, statSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
import { dirname, resolve as join } from "node:path";

const root = process.cwd(), ends = [".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".json"];
let ts; try { ts = createRequire(root + "/x.js")("typescript"); if (!ts.transpileModule) ts = null; } catch { ts = null; }
let paths = [], base = root;
try {
  const c = JSON.parse(readFileSync(root + "/tsconfig.json", "utf8").replace(/^\s*\/\/.*$/gm, "").replace(/,(\s*[}\]])/g, "$1")).compilerOptions ?? {};
  base = join(root, c.baseUrl ?? "."); paths = Object.entries(c.paths ?? {});
} catch {}

const isFile = p => existsSync(p) && statSync(p).isFile();
function find(p) {
  if (isFile(p)) return p;
  const bare = p.replace(/\.([mc]?)jsx?$/, "");
  for (const b of new Set([p, bare])) for (const e of ends) if (isFile(b + e)) return b + e;
  for (const e of ends) if (isFile(p + "/index" + e)) return p + "/index" + e;
}

registerHooks({
  resolve(what, ctx, next) {
    try { return next(what, ctx); } catch (e) {
      let p;
      if (/^(\.|\/|file:)/.test(what)) p = find(what.startsWith("file:") ? fileURLToPath(what) : join(ctx.parentURL?.startsWith("file:") ? dirname(fileURLToPath(ctx.parentURL)) : root, what));
      else for (const [from, to] of paths) {
        const [a, z = null] = from.split("*");
        if (z === null ? what === from : what.startsWith(a) && what.endsWith(z)) for (const t of to) p ??= find(join(base, t.replace("*", what.slice(a.length, what.length - (z?.length ?? 0)))));
      }
      if (!p) throw e;
      return next(pathToFileURL(p).href, ctx);
    }
  },
  load(url, ctx, next) {
    if (!/^file:.*\.([mc]?ts|tsx|jsx)$/.test(url)) return next(url, ctx);
    const file = fileURLToPath(url), src = readFileSync(file, "utf8");
    const source = ts ? ts.transpileModule(src, { fileName: file, compilerOptions: { target: "es2022", module: "esnext", jsx: "react-jsx", experimentalDecorators: true, inlineSourceMap: true } }).outputText : stripTypeScriptTypes(src, { mode: "transform", sourceUrl: url });
    return { format: "module", source, shortCircuit: true };
  },
});
