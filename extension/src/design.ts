import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import type { GraphNodeItem } from "./tree";

/** Open the design file at this item, adding an empty entry if it has none. */
export async function writeDesign(root: string, item: GraphNodeItem): Promise<void> {
  const dir = path.join(root, ".review", "ought");
  const anchor = `<!-- node: ${item.id} -->`;
  const area = item.id.split(":")[0].split(".")[0];
  const existing = fs.existsSync(dir)
    ? fs.readdirSync(dir).filter((f) => f.endsWith(".md")).map((f) => path.join(dir, f))
    : [];
  let file = existing.find((f) => fs.readFileSync(f, "utf8").includes(anchor));
  if (!file) {
    file = path.join(dir, `${area}.md`);
    fs.mkdirSync(dir, { recursive: true });
    const before = fs.existsSync(file)
      ? fs.readFileSync(file, "utf8").trimEnd()
      : `Design-Version: v1\n\n# Design: ${area}`;
    fs.writeFileSync(file, `${before}\n\n${anchor}\n## ${item.label}\n\n`);
    vscode.window.showInformationMessage(
      `Under the heading, write what ${item.label} should do: its arguments, exact numbers and errors. Save, then analyse again.`
    );
  }
  const document = await vscode.workspace.openTextDocument(file);
  const start = document.positionAt(document.getText().indexOf(anchor)).line;
  const line = Math.min(start + 2, document.lineCount - 1);
  await vscode.window.showTextDocument(document, { selection: new vscode.Range(line, 0, line, 0) });
}
