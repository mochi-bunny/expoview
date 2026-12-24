import { execFile } from "child_process";
import * as path from "path";
import * as vscode from "vscode";

export function runRevsurfCli(
  workspaceRoot: string,
  args: string[],
  output: vscode.OutputChannel
): Promise<string> {
  return new Promise((resolve, reject) => {
    output.appendLine(`$ revsurf ${args.join(" ")}`);
    execFile("revsurf", args, { cwd: workspaceRoot }, (err, stdout, stderr) => {
      if (stdout) output.appendLine(stdout);
      if (stderr) output.appendLine(stderr);
      if (err) {
        // Fallback to module invocation when CLI script isn't on PATH.
        const engineSrc = path.join(workspaceRoot, "..", "engine", "src");
        execFile(
          "python3",
          ["-m", "revsurf.cli", ...args],
          { cwd: workspaceRoot, env: { ...process.env, PYTHONPATH: engineSrc } },
          (err2, out2, errOut2) => {
            if (out2) output.appendLine(out2);
            if (errOut2) output.appendLine(errOut2);
            if (err2) return reject(err2);
            resolve(out2);
          }
        );
        return;
      }
      resolve(stdout);
    });
  });
}
