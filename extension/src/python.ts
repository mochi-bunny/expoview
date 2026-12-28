import { execFile } from "child_process";
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { UserError, buildEnv } from "./env";

const OLDEST = [3, 11];

interface Python {
  command: string;
  args: string[]; // needed before any other argument, for the Windows `py` launcher
}

let found: Python | undefined;

function runs(python: Python): Promise<boolean> {
  const check = `import sys; sys.exit(sys.version_info[:2] < (${OLDEST.join(", ")}))`;
  return new Promise((resolve) =>
    execFile(
      python.command,
      [...python.args, "-I", "-c", check],
      { env: buildEnv(), timeout: 15000, windowsHide: true },
      (err) => resolve(!err)
    )
  );
}

/** A Python that can run the engine: the one in settings, or the first suitable one installed. */
export async function findPython(): Promise<Python> {
  const configured = vscode.workspace
    .getConfiguration("reviewSurface")
    .get<string>("pythonPath", "")
    .trim();
  if (configured) {
    const python = { command: configured, args: [] };
    if (await runs(python)) return python;
    throw new UserError(
      `Python 3.11 or later could not be run at ${configured}. Check the path in settings.`,
      "python-missing"
    );
  }
  if (found) return found;
  const names = ["python3", "python", "python3.14", "python3.13", "python3.12", "python3.11"];
  const candidates: Python[] = names.map((command) => ({ command, args: [] }));
  if (process.platform === "win32") candidates.unshift({ command: "py", args: ["-3"] });
  for (const python of candidates) {
    if (await runs(python)) return (found = python);
  }
  throw new UserError(
    "Review Surface needs Python 3.11 or later, which was not found on this computer.",
    "python-missing"
  );
}

/**
 * The folder holding extra packages, downloaded from PyPI on first use. They have parts built for
 * one system and Python version, so they cannot be shipped inside the extension.
 */
export async function downloadPackages(
  python: Python,
  what: { name: string; requirementsFile: string },
  storageDir: string,
  onDownload: () => void
): Promise<string> {
  const text = fs.readFileSync(what.requirementsFile, "utf8");
  const requirements = text.split(/\r?\n/).filter(Boolean);
  const version = await new Promise<string>((resolve, reject) =>
    execFile(
      python.command,
      [...python.args, "-I", "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
      { env: buildEnv() },
      (err, stdout) => (err ? reject(err) : resolve(stdout.trim()))
    )
  );
  const target = path.join(storageDir, `${requirements[0].replace("==", "-")}-py${version}`);
  if (fs.existsSync(target)) return target;
  onDownload();
  fs.mkdirSync(storageDir, { recursive: true });
  const partial = fs.mkdtempSync(path.join(storageDir, "download-"));
  const args = ["-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-input"];
  const wheels = ["--only-binary", ":all:", "--target", partial, ...requirements];
  try {
    await new Promise<void>((resolve, reject) =>
      execFile(
        python.command,
        [...python.args, ...args, ...wheels],
        { env: buildEnv(), timeout: 300000, maxBuffer: 32 * 1024 * 1024 },
        (err, _stdout, stderr) => {
          if (!err) return resolve();
          const reason = stderr.trim().split("\n").pop() ?? "";
          reject(new UserError(`Could not download ${what.name}. ${reason}`, "failed"));
        }
      )
    );
    fs.renameSync(partial, target); // only a complete download gets the final name
  } finally {
    fs.rmSync(partial, { recursive: true, force: true });
  }
  return target;
}
