import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { ReviewDecorationProvider } from "./decorations";
import { writeDesign } from "./design";
import { checkClaudeCode, gitUserName, locateFiles, runRevsurfCli } from "./engine";
import { UserError } from "./env";
import { GraphPanel, ReviewKind, ReviewRequest, openHelp } from "./graphPanel";
import {
  Provider,
  chooseProvider,
  deleteApiKey,
  getKeys,
  getProvider,
  setApiKey,
} from "./providers";
import { isGlobalFolder, partOf, projectsInside } from "./scope";
import { GraphNodeItem, ReviewTreeProvider } from "./tree";

const CLAUDE_CODE_SETUP = "https://code.claude.com/docs/en/setup";
const PYTHON_DOWNLOADS = "https://www.python.org/downloads/";
const NOT_PROJECT_CODE =
  "**/{.*,node_modules,site-packages,venv,env,test,tests,vendor,dist,build,out,target,bin,obj,Pods}/**";
const MANY_FILES = 60;

export function activate(context: vscode.ExtensionContext): void {
  const output = vscode.window.createOutputChannel("Review Surface");
  const workspaceRoot = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ?? "";
  const dataDir = workspaceRoot && path.join(workspaceRoot, ".review", "cache", "export");

  const treeProvider = new ReviewTreeProvider(dataDir);
  const outline = vscode.window.createTreeView("reviewSurface.outline", { treeDataProvider: treeProvider });
  const decorations = new ReviewDecorationProvider();
  decorations.updateFromNodes(treeProvider.getNodes());

  const files = locateFiles(context);
  const { viewerDir } = files;
  const reviewer = (): Promise<string> => gitUserName(workspaceRoot);
  const graph = new GraphPanel(viewerDir, dataDir, reviewer, (request) => saveFromGraph(request));

  const codeIn = (folder: string, extensions: string[], limit: number): Thenable<vscode.Uri[]> => {
    const list = extensions.map((e) => e.slice(1)).join(",");
    const pattern = new vscode.RelativePattern(vscode.Uri.file(folder), `**/*.{${list}}`);
    return vscode.workspace.findFiles(pattern, NOT_PROJECT_CODE, limit);
  };
  /** Python is read without any extra package; every other language needs one. */
  const hasOtherLanguages = async (): Promise<boolean> => {
    const others = [...files.extensions].filter((e) => e !== ".py");
    return (await codeIn(workspaceRoot, others, 1)).length > 0;
  };

  const run = async (
    args: string[],
    keys?: Record<string, string>,
    cancel?: vscode.CancellationToken
  ): Promise<string> => {
    const needs = {
      languages: args[0] !== "export" && (await hasOtherLanguages()),
      onDownload: (name: string) => {
        output.appendLine(`Downloading ${name}…`);
        void vscode.window.showInformationMessage(`Downloading ${name}. This happens only once.`);
      },
    };
    return runRevsurfCli(files, workspaceRoot, args, output, needs, keys, cancel, (line) => reportLine?.(line));
  };

  const exportAndReload = async (): Promise<void> => {
    await run(["export", workspaceRoot, "--out", dataDir]);
    treeProvider.reload();
    showPart();
    decorations.updateFromNodes(treeProvider.getNodes());
  };

  const requireFolder = (): void => {
    if (!workspaceRoot) {
      throw new UserError("No folder is open. Open your project folder first.", "wrong-folder");
    }
    if (isGlobalFolder(workspaceRoot)) {
      throw new UserError(
        `${workspaceRoot} is a global folder, not a project. Open your project folder instead.`,
        "wrong-folder"
      );
    }
  };

  let busy = false;
  // Shows the engine's latest progress line in the running task's notification.
  let reportLine: ((line: string) => void) | undefined;
  /** Run one engine task at a time in a trusted workspace. Throws if it cannot run or fails. */
  const task = async (
    title: string,
    work: (cancel: vscode.CancellationToken) => Promise<void>,
    cancellable = false
  ): Promise<void> => {
    requireFolder();
    if (!vscode.workspace.isTrusted) {
      throw new UserError("Trust this workspace before running Review Surface.", "failed");
    }
    if (busy) {
      throw new UserError("Review Surface is still working. Try again shortly.", "failed");
    }
    busy = true;
    try {
      const location = vscode.ProgressLocation.Notification;
      const options = { location, title: `Review Surface: ${title}`, cancellable };
      await vscode.window.withProgress(options, (progress, cancel) => {
        reportLine = (line) => progress.report({ message: line });
        return work(cancel);
      });
    } finally {
      reportLine = undefined;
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
        if (!(err instanceof vscode.CancellationError)) void showError(err, output);
      }
    };

  /** The part the last analysis covered: a path, "" for the whole project, or undefined if none. */
  const lastPart = (): string | undefined => {
    if (!fs.existsSync(path.join(dataDir, "runs", "latest.json"))) return undefined;
    const file = path.join(workspaceRoot, ".review", "cache", "scope.txt");
    return fs.existsSync(file) ? fs.readFileSync(file, "utf8").trim() : "";
  };
  const showPart = (): void => {
    const part = lastPart();
    outline.message = part ? `Showing only ${part}` : undefined;
  };

  /** Ask before sending a lot of code to an AI. Returns the part to analyse, or undefined. */
  const confirmSize = async (part: string, provider: Provider): Promise<string | undefined> => {
    if (part && fs.statSync(path.join(workspaceRoot, part)).isFile()) return part;
    const found = await codeIn(path.join(workspaceRoot, part), [...files.extensions], 5000);
    const last = lastPart();
    const projects = part || last === "" ? [] : projectsInside(workspaceRoot);
    const large = found.length >= MANY_FILES && provider !== "offline" && last !== "" && last !== part;
    if (!large && !projects.length) return part;
    const count = found.length >= 5000 ? "more than 5,000" : String(found.length);
    const cost =
      "The first analysis makes an AI call for every file, class and function, so it can take a while and use a lot of your plan or credit. Later runs only cover what changed.";
    const separate = `This folder holds several projects (${projects.slice(0, 4).join(", ")}). Reviewing one at a time gives clearer results.`;
    const [all, one] = ["Analyse Everything", "Choose a Part"];
    const picked = await vscode.window.showWarningMessage(
      `${part || path.basename(workspaceRoot)} has ${count} code files.`,
      { modal: true, detail: [projects.length ? separate : "", large ? cost : ""].filter(Boolean).join("\n\n") },
      all,
      one
    );
    if (picked === one) {
      const chosen = await askForPart();
      return chosen === undefined ? undefined : confirmSize(chosen, provider);
    }
    return picked === all ? part : undefined;
  };

  /** Ask for a folder or file inside the opened folder. */
  const askForPart = async (): Promise<string | undefined> => {
    const active = vscode.window.activeTextEditor?.document;
    const open = active && files.extensions.has(path.extname(active.fileName).toLowerCase()) ? path.relative(workspaceRoot, active.fileName) : "";
    const typed = await vscode.window.showInputBox({
      title: "Analyse part of this project",
      prompt: `A folder or code file inside ${path.basename(workspaceRoot)}`,
      placeHolder: "For example: src/billing or src/billing/fees.ts",
      value: open.startsWith("..") ? "" : open,
      ignoreFocusOut: true,
      validateInput: (text) => {
        if (!text.trim()) return "Enter a path, or press Escape to cancel.";
        try {
          partOf(workspaceRoot, text, files.extensions);
          return undefined;
        } catch (err) {
          return (err as Error).message;
        }
      },
    });
    return typed === undefined ? undefined : partOf(workspaceRoot, typed, files.extensions);
  };

  const analysePart = async (target?: vscode.Uri): Promise<void> => {
    requireFolder();
    const part = target ? partOf(workspaceRoot, target.fsPath, files.extensions) : await askForPart();
    if (part !== undefined) await analyse(part);
  };

  const analyse = async (requested = ""): Promise<void> => {
    requireFolder();
    const provider = await getProvider();
    if (!provider) return;
    const part = await confirmSize(requested, provider);
    if (part === undefined) return;
    const keys = await getKeys(context.secrets, provider);
    if (!keys) return;
    const work = async (cancel: vscode.CancellationToken): Promise<void> => {
      if (provider === "claude-code") await checkClaudeCode();
      const mode = provider === "offline" ? ["--offline"] : ["--provider", provider];
      const summaries = vscode.workspace
        .getConfiguration("reviewSurface")
        .get<boolean>("writeSummaryFiles", true);
      const markdown = summaries ? [] : ["--no-markdown"];
      const only = part ? [`--only=${part}`] : [];
      const result = await run(["analyse", workspaceRoot, ...only, ...mode, ...markdown], keys, cancel);
      const skipped = (JSON.parse(result) as { skipped_files: string[] }).skipped_files;
      if (skipped.length) {
        const names = skipped.slice(0, 3).join(", ") + (skipped.length > 3 ? ", …" : "");
        vscode.window.showWarningMessage(
          `Skipped ${skipped.length} file(s) that could not be read, such as Python 2 or minified code: ${names}`
        );
      }
      await exportAndReload();
      await graph.reload();
      if (provider === "offline") {
        vscode.window.showWarningMessage(
          "Offline analysis finished. The summaries are placeholders, not real AI output."
        );
      }
    };
    await task("analysing…", work, true);
  };

  /** Save a review and update the states. It never calls an AI or rewrites the summaries. */
  const save = (request: ReviewRequest): Promise<void> =>
    task("saving…", async () => {
      const { kind, id, text, hash } = request;
      if (kind === "approve-layer") {
        // id is a layer map entry, or "*" for every proposal.
        const which = id === "*" ? ["--approve-all"] : ["--approve", id];
        await run(["layers", workspaceRoot, ...which, `--reviewer=${await reviewer()}`]);
        await exportAndReload();
        return;
      }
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

  if (workspaceRoot) showPart();

  const design = async (item?: GraphNodeItem): Promise<void> => {
    requireFolder();
    const picked = item ?? (await pickItem(treeProvider.getNodes()));
    if (picked) await writeDesign(workspaceRoot, picked);
  };

  const command = vscode.commands.registerCommand;
  context.subscriptions.push(
    output,
    outline,
    vscode.window.registerFileDecorationProvider(decorations),
    command("reviewSurface.analyse", reporting(() => analyse())),
    command("reviewSurface.analysePart", reporting(analysePart)),
    command("reviewSurface.openGraph", () => graph.open()),
    command("reviewSurface.writeDesign", reporting(design)),
    command("reviewSurface.acceptNode", reporting(review("accept"))),
    command("reviewSurface.contestNode", reporting(review("contest"))),
    command("reviewSurface.commentNode", reporting(review("comment"))),
    command("reviewSurface.help", () => openHelp(viewerDir)),
    command("reviewSurface.chooseProvider", chooseProvider),
    command("reviewSurface.setApiKey", () => setApiKey(context.secrets)),
    command("reviewSurface.deleteApiKey", () => deleteApiKey(context.secrets))
  );
}

async function pickItem(nodes: GraphNodeItem[]): Promise<GraphNodeItem | undefined> {
  if (!nodes.length) throw new UserError("Analyse the workspace first.", "failed");
  const items = nodes.map((node) => ({ node, label: node.label, description: node.id }));
  const title = "Write the design for";
  return (await vscode.window.showQuickPick(items, { title, matchOnDescription: true }))?.node;
}

async function showError(err: unknown, output: vscode.OutputChannel): Promise<void> {
  const kind = err instanceof UserError ? err.kind : "failed";
  const message = err instanceof Error ? err.message : String(err);
  const actions: Record<string, () => unknown> = {};
  if (kind === "engine-missing") {
    actions["Set Engine Path"] = () =>
      vscode.commands.executeCommand("workbench.action.openSettings", "reviewSurface.enginePath");
  }
  if (kind === "wrong-folder") {
    actions["Open Project Folder"] = () => vscode.commands.executeCommand("vscode.openFolder");
  }
  if (kind === "python-missing") {
    actions["Get Python"] = () => vscode.env.openExternal(vscode.Uri.parse(PYTHON_DOWNLOADS));
    actions["Set Python Path"] = () =>
      vscode.commands.executeCommand("workbench.action.openSettings", "reviewSurface.pythonPath");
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
