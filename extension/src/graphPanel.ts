import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";

export type ReviewKind = "accept" | "contest" | "comment" | "approve-layer";

export interface ReviewRequest {
  kind: ReviewKind;
  id: string;
  text: string;
  hash?: string; // the version the reviewer saw
}

const escapeAttr = (text: string): string =>
  text.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");

/** A viewer page as webview HTML, allowed to load only its own files and the exported data. */
function pageHtml(
  webview: vscode.Webview,
  viewerDir: string,
  page: string,
  attributes: Record<string, string> = {}
): string {
  const csp = [
    "default-src 'none'",
    `script-src ${webview.cspSource}`,
    `style-src ${webview.cspSource} 'unsafe-inline'`,
    `img-src ${webview.cspSource} data:`,
    `connect-src ${webview.cspSource}`,
  ].join("; ");
  const extra = Object.entries(attributes)
    .map(([name, value]) => ` data-${name}="${escapeAttr(value)}"`)
    .join("");
  return fs
    .readFileSync(path.join(viewerDir, page), "utf8")
    .replace("<head>", () => `<head>\n  <meta http-equiv="Content-Security-Policy" content="${csp}" />`)
    .replace("<body>", () => `<body${extra}>`)
    .replace(/(src|href)="\.\/([\w-]+\.(?:css|js))"/g, (_, attr: string, file: string) => {
      const uri = webview.asWebviewUri(vscode.Uri.file(path.join(viewerDir, file)));
      return `${attr}="${uri.toString()}"`;
    });
}

/** The viewer in an editor tab. It asks the extension to save reviews. */
export class GraphPanel {
  private panel: vscode.WebviewPanel | undefined;
  private version = 0;

  constructor(
    private readonly viewerDir: string,
    private readonly dataDir: string,
    private readonly reviewer: () => Promise<string>,
    private readonly saveReview: (request: ReviewRequest) => Promise<string | undefined>
  ) {}

  async open(): Promise<void> {
    if (!fs.existsSync(path.join(this.dataDir, "runs", "latest.json"))) {
      const analyse = "Analyse Now";
      const picked = await vscode.window.showInformationMessage(
        "There is no graph yet. Analyse the workspace first.",
        analyse
      );
      if (picked !== analyse) return;
      await vscode.commands.executeCommand("reviewSurface.analyse");
      if (!fs.existsSync(path.join(this.dataDir, "runs", "latest.json"))) return;
    }
    if (this.panel) {
      this.panel.reveal();
      return;
    }
    const panel = vscode.window.createWebviewPanel(
      "reviewSurfaceGraph",
      "Review Surface Graph",
      vscode.ViewColumn.One,
      {
        enableScripts: true,
        retainContextWhenHidden: true, // keeps open cards and zoom when you switch tabs
        localResourceRoots: [vscode.Uri.file(this.viewerDir), vscode.Uri.file(this.dataDir)],
      }
    );
    this.panel = panel;
    panel.onDidDispose(() => (this.panel = undefined));
    panel.webview.onDidReceiveMessage(async (message: { type: string } & ReviewRequest) => {
      if (message.type === "help") await vscode.commands.executeCommand("reviewSurface.help");
      if (message.type === "review") {
        const error = await this.saveReview(message);
        await panel.webview.postMessage({ type: "saved", error });
      }
    });
    await this.reload();
  }

  /** Load the page again, after a new analysis. */
  async reload(): Promise<void> {
    if (!this.panel) return;
    const reviewer = await this.reviewer();
    if (!this.panel) return;
    const { webview } = this.panel;
    this.version += 1; // VS Code reloads the page only if its HTML changed
    webview.html = pageHtml(webview, this.viewerDir, "index.html", {
      base: webview.asWebviewUri(vscode.Uri.file(this.dataDir)).toString(),
      reviewer,
      version: String(this.version),
    });
  }

  /** Update states in place, keeping open cards, after a review made outside the graph. */
  notifyChanged(): void {
    void this.panel?.webview.postMessage({ type: "changed" });
  }
}

let helpPanel: vscode.WebviewPanel | undefined;

export function openHelp(viewerDir: string): void {
  if (helpPanel) {
    helpPanel.reveal();
    return;
  }
  helpPanel = vscode.window.createWebviewPanel(
    "reviewSurfaceHelp",
    "How Review Surface Works",
    vscode.ViewColumn.Active,
    { enableScripts: true, localResourceRoots: [vscode.Uri.file(viewerDir)] }
  );
  helpPanel.onDidDispose(() => (helpPanel = undefined));
  helpPanel.webview.html = pageHtml(helpPanel.webview, viewerDir, "help.html");
}
