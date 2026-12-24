import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";

export function openGraphPanel(extensionPath: string, dataDir: string): void {
  const panel = vscode.window.createWebviewPanel(
    "reviewSurfaceGraph",
    "Review Surface Graph",
    vscode.ViewColumn.One,
    {
      enableScripts: true,
      localResourceRoots: [
        vscode.Uri.file(path.join(extensionPath, "..", "viewer")),
        vscode.Uri.file(dataDir),
      ],
    }
  );

  const viewerDir = path.join(extensionPath, "..", "viewer");
  const indexHtmlPath = path.join(viewerDir, "index.html");
  if (!fs.existsSync(indexHtmlPath)) {
    panel.webview.html = "<html><body><p>Viewer files not found.</p></body></html>";
    return;
  }
  const styleUri = panel.webview.asWebviewUri(vscode.Uri.file(path.join(viewerDir, "styles.css")));
  const scriptUri = panel.webview.asWebviewUri(vscode.Uri.file(path.join(viewerDir, "viewer.js")));
  let html = fs.readFileSync(indexHtmlPath, "utf8");
  html = html.replace("./styles.css", styleUri.toString()).replace("./viewer.js", scriptUri.toString());
  panel.webview.html = html;
}
