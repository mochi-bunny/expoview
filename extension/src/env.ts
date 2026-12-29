import * as os from "os";
import * as path from "path";

const API_KEY_VARS = ["GEMINI_API_KEY", "SARVAM_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"];

export type Problem = "wrong-folder" | "engine-missing" | "python-missing" | "claude-missing" | "failed";

/** A problem the user can fix, with a message that is ready to show. */
export class UserError extends Error {
  constructor(message: string, readonly kind: Problem) {
    super(message);
  }
}

/** The environment for programs the extension starts: no API keys unless passed in `extra`. */
export function buildEnv(extra: Record<string, string> = {}): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = { ...process.env };
  for (const name of API_KEY_VARS) delete env[name];
  // An editor opened from the Dock may not have the PATH that a terminal has. Windows spells it Path.
  const name = Object.keys(env).find((k) => k.toUpperCase() === "PATH") ?? "PATH";
  const usual = [path.join(os.homedir(), ".local", "bin")];
  if (process.platform !== "win32") usual.push("/opt/homebrew/bin", "/usr/local/bin");
  env[name] = [env[name], ...usual].filter(Boolean).join(path.delimiter);
  return { ...env, PYTHONUTF8: "1", ...extra };
}
