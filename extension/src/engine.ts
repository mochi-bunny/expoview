import { execFile } from "child_process";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";

export const API_KEY_VARS = ["GEMINI_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"];

/** A problem the user can fix, with a message that is ready to show. */
export class UserError extends Error {
  constructor(message: string, readonly kind: "engine-missing" | "claude-missing" | "failed") {
    super(message);
  }
}

/** The engine's environment: no API keys unless passed in `extra`. */
function buildEnv(extra: Record<string, string> = {}): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = { ...process.env };
  for (const name of API_KEY_VARS) delete env[name];
  // An editor opened from the Dock may not have the PATH that a terminal has.
  const usual = [path.join(os.homedir(), ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin"];
  env.PATH = [env.PATH, ...usual].filter(Boolean).join(path.delimiter);
  return { ...env, ...extra };
}

/** The configured path, then this repository's own engine, then `revsurf` on the PATH. */
function findEngine(extensionPath: string): string {
  const configured = vscode.workspace
    .getConfiguration("reviewSurface")
    .get<string>("enginePath", "")
    .trim();
  if (configured) return configured;
  const local = path.join(extensionPath, "..", "engine", ".venv", "bin", "revsurf");
  return fs.existsSync(local) ? local : "revsurf";
}

export function runRevsurfCli(
  extensionPath: string,
  workspaceRoot: string,
  args: string[],
  output: vscode.OutputChannel,
  keys: Record<string, string> = {}
): Promise<string> {
  const engine = findEngine(extensionPath);
  return new Promise((resolve, reject) => {
    output.appendLine(`$ revsurf ${args.join(" ")}`);
    const options = { cwd: workspaceRoot, env: buildEnv(keys), maxBuffer: 32 * 1024 * 1024 };
    execFile(engine, args, options, (err, stdout, stderr) => {
      if (stdout) output.appendLine(stdout);
      if (stderr) output.appendLine(stderr);
      if (!err) return resolve(stdout);
      if (err.code === "ENOENT" || err.code === "EACCES") {
        output.appendLine(`Could not run ${engine}`);
        const message =
          engine === "revsurf"
            ? "The Review Surface engine (revsurf) was not found. Install it, or set its path."
            : `The Review Surface engine could not be run at ${engine}. Check the path.`;
        return reject(new UserError(message, "engine-missing"));
      }
      // The engine explains known problems on a line that starts with "error: ".
      const known = stderr.split("\n").find((line) => line.startsWith("error: "));
      const message = known?.slice("error: ".length) ?? "The engine failed. See the log.";
      reject(new UserError(message, "failed"));
    });
  });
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
