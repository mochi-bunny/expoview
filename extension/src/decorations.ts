import * as vscode from "vscode";
import { GraphNodeItem } from "./tree";

const BADGES: Record<string, string> = {
  needs_correction: "!",
  unverified: "?",
  contested: "C",
  created: "A",
  edited: "M",
  deleted: "D",
  renamed: "R",
  stale: "S",
  accepted: "✓",
};

const COLOR_IDS: Record<string, string> = {
  needs_correction: "reviewSurface.needsCorrection",
  unverified: "reviewSurface.unverified",
  contested: "reviewSurface.contested",
  created: "reviewSurface.created",
  edited: "reviewSurface.edited",
  deleted: "reviewSurface.deleted",
  renamed: "reviewSurface.renamed",
  stale: "reviewSurface.stale",
  accepted: "reviewSurface.accepted",
};

const PRECEDENCE = [
  "needs_correction",
  "unverified",
  "contested",
  "created",
  "edited",
  "deleted",
  "renamed",
  "stale",
  "accepted",
];

export class ReviewDecorationProvider implements vscode.FileDecorationProvider {
  private _onDidChange = new vscode.EventEmitter<vscode.Uri | vscode.Uri[] | undefined>();
  readonly onDidChangeFileDecorations = this._onDidChange.event;
  private stateByPath = new Map<string, string>();

  updateFromNodes(nodes: GraphNodeItem[]): void {
    this.stateByPath.clear();
    for (const n of nodes) {
      if (!n.path) continue;
      const cur = this.stateByPath.get(n.path);
      if (!cur || PRECEDENCE.indexOf(n.state) < PRECEDENCE.indexOf(cur)) {
        this.stateByPath.set(n.path, n.state);
      }
    }
    this._onDidChange.fire(undefined);
  }

  provideFileDecoration(uri: vscode.Uri): vscode.FileDecoration | undefined {
    const norm = uri.fsPath.replace(/\\/g, "/");
    for (const [rel, st] of this.stateByPath.entries()) {
      if (norm.endsWith(`/${rel}`)) {
        return {
          badge: BADGES[st] ?? "?",
          tooltip: `Review Surface: ${st}`,
          color: st === "accepted" ? undefined : new vscode.ThemeColor(COLOR_IDS[st] ?? "reviewSurface.unverified"),
        };
      }
    }
    return undefined;
  }
}
