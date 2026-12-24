import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";

export interface GraphNodeItem {
  id: string;
  kind: string;
  label: string;
  parent: string | null;
  path: string;
  state: string;
  has_children: boolean;
}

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

export class ReviewTreeProvider implements vscode.TreeDataProvider<GraphNodeItem> {
  private _onDidChange = new vscode.EventEmitter<void>();
  readonly onDidChangeTreeData = this._onDidChange.event;
  private nodes: GraphNodeItem[] = [];

  constructor(private readonly dataDir: string) {
    this.reload();
  }

  reload(): void {
    const graphPath = path.join(this.dataDir, "graph", "root.json");
    if (!fs.existsSync(graphPath)) {
      this.nodes = [];
    } else {
      const payload = JSON.parse(fs.readFileSync(graphPath, "utf8"));
      this.nodes = payload.nodes || [];
    }
    this._onDidChange.fire();
  }

  getNodes(): GraphNodeItem[] {
    return this.nodes;
  }

  getTreeItem(item: GraphNodeItem): vscode.TreeItem {
    const ti = new vscode.TreeItem(
      `${BADGES[item.state] ?? "?"} ${item.label}`,
      item.has_children
        ? vscode.TreeItemCollapsibleState.Collapsed
        : vscode.TreeItemCollapsibleState.None
    );
    ti.description = item.state;
    ti.tooltip = `${item.id} (${item.state})`;
    ti.iconPath = new vscode.ThemeIcon(
      "circle-filled",
      new vscode.ThemeColor(COLOR_IDS[item.state] ?? "reviewSurface.unverified")
    );
    return ti;
  }

  getChildren(element?: GraphNodeItem): GraphNodeItem[] {
    const parentId = element ? element.id : null;
    return this.nodes
      .filter((n) => n.parent === parentId)
      .sort((a, b) => a.id.localeCompare(b.id));
  }
}
