import { execFile } from "child_process";
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { UserError, buildEnv } from "./env";
import { downloadPackages, findPython } from "./python";

export interface EngineFiles {
  bundleDir: string; // the engine shipped with the extension
  devEngine?: string; // this repository's own engine, when the extension is being developed
  storageDir: string;
  /** File extensions of the languages the engine reads, such as ".ts". */
  extensions: Set<string>;
}

/** Packages that are only downloaded when a project or provider needs them. */
export interface Needs {
  languages: boolean;
  onDownload: (name: string) => void;
}

interface Launch {
  command: string;
  args: string[];
  env: Record<string, string>;
}

/** The path in settings, then this repository's engine, then the bundled one run with Python. */
async function findEngine(files: EngineFiles, needsAnthropic: boolean, needs: Needs): Promise<Launch> {
  const configured = vscode.workspace
    .getConfiguration("reviewSurface")
    .get<string>("enginePath", "")
    .trim();
  const command = configured || files.devEngine;
  if (command) return { command, args: [], env: {} };
  const python = await findPython();
  const wanted = [
    ...(needsAnthropic ? [{ name: "the Anthropic package", file: "anthropic.txt" }] : []),
    ...(needs.languages ? [{ name: "language support", file: "languages.txt" }] : []),
  ];
  const folders: string[] = [];
  for (const { name, file } of wanted) {
    const what = { name, requirementsFile: path.join(files.bundleDir, file) };
    folders.push(await downloadPackages(python, what, files.storageDir, () => needs.onDownload(name)));
  }
  const env: Record<string, string> = folders.length ? { REVSURF_PACKAGES: folders.join(path.delimiter) } : {};
  const script = path.join(files.bundleDir, "run.py");
  return { command: python.command, args: [...python.args, "-I", "-B", script], env };
}

export async function runRevsurfCli(
  files: EngineFiles,
  workspaceRoot: string,
  args: string[],
  output: vscode.OutputChannel,
  needs: Needs,
  keys: Record<string, string> = {},
  cancel?: vscode.CancellationToken,
  onLine?: (line: string) => void
): Promise<string> {
  const engine = await findEngine(files, "ANTHROPIC_API_KEY" in keys, needs);
  if (cancel?.isCancellationRequested) throw new vscode.CancellationError();
  return new Promise((resolve, reject) => {
    output.appendLine(`$ revsurf ${args.join(" ")}`);
    const options = {
      cwd: workspaceRoot,
      env: buildEnv({ ...engine.env, ...keys }),
      maxBuffer: 32 * 1024 * 1024,
      windowsHide: true,
    };
    const child = execFile(engine.command, [...engine.args, ...args], options, (err, stdout, stderr) => {
      stopListening?.dispose();
      if (partial) output.appendLine(partial); // a last line without a newline
      if (stdout) output.appendLine(stdout);
      if (cancel?.isCancellationRequested) return reject(new vscode.CancellationError());
      if (!err) return resolve(stdout);
      if (err.code === "ENOENT" || err.code === "EACCES") {
        const message = `The Review Surface engine could not be run at ${engine.command}. Check the path.`;
        return reject(new UserError(message, "engine-missing"));
      }
      // The engine explains known problems on a line that starts with "error: ".
      const known = stderr.split(/\r?\n/).find((line) => line.startsWith("error: "));
      const message = known?.slice("error: ".length) ?? "The engine failed. See the log.";
      reject(new UserError(message, "failed"));
    });
    // The engine reports what it is doing on stderr, one line at a time. Show each as it comes.
    let partial = "";
    child.stderr?.on("data", (chunk: Buffer | string) => {
      const lines = (partial + chunk.toString()).split(/\r?\n/);
      partial = lines.pop() ?? "";
      for (const line of lines) {
        output.appendLine(line);
        if (line.trim()) onLine?.(line.trim());
      }
    });
    // SIGINT lets the engine stop its own work first.
    const stopListening = cancel?.onCancellationRequested(() => child.kill("SIGINT"));
  });
}

/** Where the viewer and engine are: in this repository while developing, otherwise bundled. */
export function locateFiles(context: vscode.ExtensionContext): EngineFiles & { viewerDir: string } {
  const bundleDir = path.join(context.extensionPath, "bundle");
  const storageDir = context.globalStorageUri.fsPath;
  const repo = path.join(context.extensionPath, "..");
  const extensionsIn = (engine: string): Set<string> => {
    const file = path.join(engine, "revsurf", "languages.json");
    return new Set([".py", ...Object.keys(JSON.parse(fs.readFileSync(file, "utf8")))]);
  };
  const developing = context.extensionMode !== vscode.ExtensionMode.Production;
  if (developing && fs.existsSync(path.join(repo, "viewer"))) {
    const venv = path.join(repo, "engine", ".venv");
    const devEngine = [path.join(venv, "bin", "revsurf"), path.join(venv, "Scripts", "revsurf.exe")];
    return {
      bundleDir,
      storageDir,
      extensions: extensionsIn(path.join(repo, "engine", "src")),
      viewerDir: path.join(repo, "viewer"),
      devEngine: devEngine.find((f) => fs.existsSync(f)),
    };
  }
  return {
    bundleDir,
    storageDir,
    extensions: extensionsIn(path.join(bundleDir, "engine")),
    viewerDir: path.join(bundleDir, "viewer"),
  };
}

/** The reviewer's git name, the same one their commits carry. */
export function gitUserName(workspaceRoot: string): Promise<string> {
  return new Promise((resolve) => {
    execFile("git", ["config", "user.name"], { cwd: workspaceRoot, timeout: 5000 }, (_, stdout) =>
      resolve((stdout ?? "").trim() || "human")
    );
  });
}

export function checkClaudeCode(): Promise<void> {
  return new Promise((resolve, reject) => {
    execFile("claude", ["--version"], { env: buildEnv(), timeout: 15000 }, (err) => {
      if (!err) return resolve();
      const message =
        err.code === "ENOENT"
          ? "Claude Code was not found. Install its command-line tool and log in, or choose another AI provider."
          : "Claude Code is installed but did not start. Run `claude` in a terminal to check it.";
      reject(new UserError(message, "claude-missing"));
    });
  });
}
