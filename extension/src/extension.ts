import * as path from "path";
import * as vscode from "vscode";
import { ReviewDecorationProvider } from "./decorations";
import { runRevsurfCli } from "./engine";
import { openGraphPanel } from "./graphPanel";
import { ReviewTreeProvider } from "./tree";

export function activate(context: vscode.ExtensionContext): void {
  const output = vscode.window.createOutputChannel("Review Surface");
  const folder = vscode.workspace.workspaceFolders?.[0];
  const workspaceRoot = folder ? folder.uri.fsPath : process.cwd();
  const dataDir = path.join(workspaceRoot, ".review", "cache", "export");

  const treeProvider = new ReviewTreeProvider(dataDir);
  const decorations = new ReviewDecorationProvider();
  decorations.updateFromNodes(treeProvider.getNodes());

  context.subscriptions.push(
    output,
    vscode.window.registerTreeDataProvider("reviewSurface.outline", treeProvider),
    vscode.window.registerFileDecorationProvider(decorations),
    vscode.commands.registerCommand("reviewSurface.analyse", async () => {
      if (!vscode.workspace.isTrusted) {
        vscode.window.showWarningMessage("Trust this workspace before running Review Surface.");
        return;
      }
      await vscode.window.withProgress(
        { location: vscode.ProgressLocation.Notification, title: "Review Surface: analysing…" },
        async () => {
          await runRevsurfCli(workspaceRoot, ["analyse", workspaceRoot, "--offline"], output);
          await runRevsurfCli(workspaceRoot, ["export", workspaceRoot, "--out", dataDir], output);
          treeProvider.reload();
          decorations.updateFromNodes(treeProvider.getNodes());
        }
      );
    }),
    vscode.commands.registerCommand("reviewSurface.openGraph", () => {
      openGraphPanel(context.extensionPath, dataDir);
    }),
    vscode.commands.registerCommand("reviewSurface.acceptNode", async (nodeId?: string) => {
      const target = nodeId ?? (await vscode.window.showInputBox({ prompt: "Node id to accept" }));
      if (!target) return;
      await runRevsurfCli(workspaceRoot, ["accept", target, workspaceRoot], output);
      await runRevsurfCli(workspaceRoot, ["analyse", workspaceRoot, "--offline"], output);
      await runRevsurfCli(workspaceRoot, ["export", workspaceRoot, "--out", dataDir], output);
      treeProvider.reload();
      decorations.updateFromNodes(treeProvider.getNodes());
    })
  );
}

export function deactivate(): void {
  // Nothing to clean up.
}
