// Gathers the viewer, the engine and its pure-Python packages into bundle/, so the .vsix works
// without this repository. Needs uv. Runs before packaging.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const extension = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repo = path.resolve(extension, "..");
const bundle = path.join(extension, "bundle");
const vendor = path.join(bundle, "vendor");
const skip = (src) => !/__pycache__|\.pyc$|\.DS_Store$/.test(src);
const uv = (...args) => execFileSync("uv", args, { encoding: "utf8", stdio: ["ignore", "pipe", "inherit"] });

fs.rmSync(bundle, { recursive: true, force: true });
fs.mkdirSync(bundle);
fs.cpSync(path.join(repo, "viewer"), path.join(bundle, "viewer"), { recursive: true, filter: skip });
fs.cpSync(path.join(repo, "engine", "src"), path.join(bundle, "engine"), { recursive: true, filter: skip });
fs.copyFileSync(path.join(extension, "launcher", "run.py"), path.join(bundle, "run.py"));

// The same versions the engine is tested with.
const locked = path.join(bundle, "locked.txt");
fs.writeFileSync(
  locked,
  uv("export", "--project", path.join(repo, "engine"), "--frozen", "--no-hashes", "--no-emit-project", "--no-header", "-q")
);
uv("pip", "install", "-q", "--target", vendor, "--python-version", "3.11", "-c", locked, "httpx", "pyyaml");
const anthropic = fs.readFileSync(locked, "utf8").match(/^anthropic==[\w.]+/m);
if (!anthropic) throw new Error("anthropic is not in uv.lock");
fs.writeFileSync(path.join(bundle, "anthropic.txt"), `${anthropic[0]}\n`);
const languages = fs.readFileSync(locked, "utf8").match(/^tree-sitter[\w-]*==[\w.]+/gm) ?? [];
const pack = languages.find((l) => l.startsWith("tree-sitter-language-pack=="));
if (!pack) throw new Error("tree-sitter-language-pack is not in uv.lock");
const others = languages.filter((l) => l !== pack);
fs.writeFileSync(path.join(bundle, "languages.txt"), `${[pack, ...others].join("\n")}\n`);
fs.rmSync(locked);

// PyYAML falls back to Python code without its compiled part, which works on one system only.
fs.rmSync(path.join(vendor, "bin"), { recursive: true, force: true });
fs.rmSync(path.join(vendor, ".lock"), { force: true });
const files = fs.readdirSync(vendor, { recursive: true }).map(String);
for (const file of files.filter((f) => /^yaml[\\/]_yaml\..*(so|pyd)$/.test(f))) fs.rmSync(path.join(vendor, file));
const compiled = fs.readdirSync(vendor, { recursive: true }).map(String).filter((f) => /\.(so|pyd|dylib)$/.test(f));
if (compiled.length) throw new Error(`These only work on one system: ${compiled.join(", ")}`);
