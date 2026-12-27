import * as path from "path";
import * as vscode from "vscode";
import { ReviewDecorationProvider } from "./decorations";
import { UserError, checkClaudeCode, gitUserName, runRevsurfCli } from "./engine";
import { GraphPanel, ReviewKind, ReviewRequest, openHelp } from "./graphPanel";
import { chooseProvider, deleteApiKey, getKeys, getProvider, setApiKey } from "./providers";
import { GraphNodeItem, ReviewTreeProvider } from "./tree";

const CLAUDE_CODE_SETUP = "https://code.claude.com/docs/en/setup";

export function activate(context: vscode.ExtensionContext): void {
  const output = vscode.window.createOutputChannel("Review Surface");
  const folder = vscode.workspace.workspaceFolders?.[0];
  const workspaceRoot = folder ? folder.uri.fsPath : process.cwd();
  const dataDir = path.join(workspaceRoot, ".review", "cache", "export");

  const treeProvider = new ReviewTreeProvider(dataDir);
  const decorations = new ReviewDecorationProvider();
  decorations.updateFromNodes(treeProvider.getNodes());

  const viewerDir = path.join(context.extensionPath, "..", "viewer");
  const reviewer = (): Promise<string> => gitUserName(workspaceRoot);
  const graph = new GraphPanel(viewerDir, dataDir, reviewer, (request) => saveFromGraph(request));

  const run = (args: string[], keys?: Record<string, string>): Promise<string> =>
    runRevsurfCli(context.extensionPath, workspaceRoot, args, output, keys);

  const exportAndReload = async (): Promise<void> => {
    await run(["export", workspaceRoot, "--out", dataDir]);
    treeProvider.reload();
    decorations.updateFromNodes(treeProvider.getNodes());
  };

  let busy = false;
  /** Run one engine task at a time in a trusted workspace. Throws if it cannot run or fails. */
  const task = async (title: string, work: () => Promise<void>): Promise<void> => {
    if (!vscode.workspace.isTrusted) {
      throw new UserError("Trust this workspace before running Review Surface.", "failed");
    }
    if (busy) {
      throw new UserError("Review Surface is still working. Try again shortly.", "failed");
    }
    busy = true;
    try {
      const location = vscode.ProgressLocation.Notification;
      await vscode.window.withProgress({ location, title: `Review Surface: ${title}` }, work);
    } finally {
      busy = false;
    }
  };
  /** Show a failed command's error as a notification. */
  const reporting =
    <A extends unknown[]>(command: (...args: A) => Promise<unknown>) =>
    async (...args: A): Promise<void> => {
      try {
        await command(...args);
      } catch (err) {
        void showError(err, output);
      }
    };

  const analyse = async (): Promise<void> => {
    const provider = await getProvider();
    if (!provider) return;
    const keys = await getKeys(context.secrets, provider);
    if (!keys) return;
    await task("analysing…", async () => {
      if (provider === "claude-code") await checkClaudeCode();
      const mode = provider === "offline" ? ["--offline"] : ["--provider", provider];
      await run(["analyse", workspaceRoot, ...mode], keys);
      await exportAndReload();
      await graph.reload();
      if (provider === "offline") {
        vscode.window.showWarningMessage(
          "Offline analysis finished. The summaries are placeholders, not real AI output."
        );
      }
    });
  };

  /** Save a review and update the states. It never calls an AI or rewrites the summaries. */
  const save = (request: ReviewRequest): Promise<void> =>
    task("saving…", async () => {
      const { kind, id, text, hash } = request;
      // The space stops text such as "- typo" from being read as an option. The engine trims it.
      const words = kind === "accept" ? [] : [` ${text}`];
      const version = hash ? ["--hash", hash] : [];
      const author = `--reviewer=${await reviewer()}`;
      await run([kind, id, ...words, workspaceRoot, "--refresh", author, ...version]);
      await exportAndReload();
    });

  const saveFromGraph = async (request: ReviewRequest): Promise<string | undefined> => {
    try {
      await save(request);
      return undefined;
    } catch (err) {
      return err instanceof Error ? err.message : String(err);
    }
  };

  const review = (kind: ReviewKind) => async (item?: GraphNodeItem | string) => {
    const id =
      (typeof item === "string" ? item : item?.id) ??
      (await vscode.window.showInputBox({ prompt: `Node id to ${kind}` }));
    if (!id) return;
    let text = "";
    if (kind !== "accept") {
      const prompt = kind === "contest" ? "What do you disagree with?" : "Your comment";
      const typed = await vscode.window.showInputBox({ title: id, prompt, ignoreFocusOut: true });
      text = typed?.trim() ?? "";
      if (!text) return;
    }
    await save({ kind, id, text });
    graph.notifyChanged();
  };

  const command = vscode.commands.registerCommand;
  context.subscriptions.push(
    output,
    vscode.window.registerTreeDataProvider("reviewSurface.outline", treeProvider),
    vscode.window.registerFileDecorationProvider(decorations),
    command("reviewSurface.analyse", reporting(analyse)),
    command("reviewSurface.openGraph", () => graph.open()),
    command("reviewSurface.acceptNode", reporting(review("accept"))),
    command("reviewSurface.contestNode", reporting(review("contest"))),
    command("reviewSurface.commentNode", reporting(review("comment"))),
    command("reviewSurface.help", () => openHelp(viewerDir)),
    command("reviewSurface.chooseProvider", chooseProvider),
    command("reviewSurface.setApiKey", () => setApiKey(context.secrets)),
    command("reviewSurface.deleteApiKey", () => deleteApiKey(context.secrets))
  );
}

async function showError(err: unknown, output: vscode.OutputChannel): Promise<void> {
  const kind = err instanceof UserError ? err.kind : "failed";
  const message = err instanceof Error ? err.message : String(err);
  const actions: Record<string, () => unknown> = {};
  if (kind === "engine-missing") {
    actions["Set Engine Path"] = () =>
      vscode.commands.executeCommand("workbench.action.openSettings", "reviewSurface.enginePath");
  }
  if (kind === "claude-missing") {
    actions["Install Claude Code"] = () => vscode.env.openExternal(vscode.Uri.parse(CLAUDE_CODE_SETUP));
    actions["Choose Provider"] = () => chooseProvider();
  }
  actions["Show Log"] = () => output.show();
  const picked = await vscode.window.showErrorMessage(message, ...Object.keys(actions));
  if (picked) await actions[picked]();
}

export function deactivate(): void {
  // Nothing to clean up.
}
