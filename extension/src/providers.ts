import * as vscode from "vscode";

export type Provider = "claude-code" | "gemini" | "anthropic" | "sarvam" | "offline";
type KeyProvider = "gemini" | "anthropic" | "sarvam";

const KEYS: Record<KeyProvider, { env: string; label: string; url: string }> = {
  gemini: {
    env: "GEMINI_API_KEY",
    label: "Gemini",
    url: "https://aistudio.google.com/apikey",
  },
  anthropic: {
    env: "ANTHROPIC_API_KEY",
    label: "Anthropic",
    url: "https://platform.claude.com/keys/api-keys",
  },
  sarvam: {
    env: "SARVAM_API_KEY",
    label: "Sarvam",
    url: "https://dashboard.sarvam.ai",
  },
};

const CHOICES: (vscode.QuickPickItem & { provider: Provider })[] = [
  {
    provider: "claude-code",
    label: "Claude Code",
    detail: "Uses the Claude Code login on this computer. No API key needed.",
  },
  { provider: "gemini", label: "Gemini", detail: "Uses your Gemini API key." },
  { provider: "anthropic", label: "Anthropic", detail: "Uses your Anthropic API key." },
  { provider: "sarvam", label: "Sarvam", detail: "Uses your Sarvam API key." },
  {
    provider: "offline",
    label: "Offline",
    detail: "No AI. Summaries are placeholders and most design mismatches are missed.",
  },
];

const secretName = (provider: KeyProvider): string => `reviewSurface.${provider}.apiKey`;

/** The chosen provider, asking the first time. Undefined if the user cancels. */
export async function getProvider(): Promise<Provider | undefined> {
  const value = vscode.workspace.getConfiguration("reviewSurface").get<string>("provider");
  const known = CHOICES.find((c) => c.provider === value);
  return known ? known.provider : chooseProvider();
}

export async function chooseProvider(): Promise<Provider | undefined> {
  const picked = await vscode.window.showQuickPick(CHOICES, {
    title: "Which AI should review this code?",
    placeHolder: "All except Offline send your code to that provider",
    ignoreFocusOut: true,
  });
  if (!picked) return undefined;
  await vscode.workspace
    .getConfiguration("reviewSurface")
    .update("provider", picked.provider, vscode.ConfigurationTarget.Global);
  return picked.provider;
}

/** Environment variables for the provider, asking for a missing key. Undefined if cancelled. */
export async function getKeys(
  secrets: vscode.SecretStorage,
  provider: Provider
): Promise<Record<string, string> | undefined> {
  if (provider === "claude-code" || provider === "offline") return {};
  const { env } = KEYS[provider];
  const key =
    (await secrets.get(secretName(provider))) ||
    process.env[env] ||
    (await askForKey(secrets, provider));
  return key ? { [env]: key } : undefined;
}

async function askForKey(
  secrets: vscode.SecretStorage,
  provider: KeyProvider
): Promise<string | undefined> {
  const { label, url } = KEYS[provider];
  const typed = await vscode.window.showInputBox({
    title: `${label} API key`,
    prompt: `Saved in VS Code's secure storage. Create a key at ${url}`,
    password: true,
    ignoreFocusOut: true,
    validateInput: (v) => (v.trim() ? undefined : "Enter a key, or press Escape to cancel."),
  });
  const key = typed?.trim();
  if (key) await secrets.store(secretName(provider), key);
  return key || undefined;
}

async function pickKeyProvider(title: string): Promise<KeyProvider | undefined> {
  const items = (Object.keys(KEYS) as KeyProvider[]).map((id) => ({ id, label: KEYS[id].label }));
  return (await vscode.window.showQuickPick(items, { title }))?.id;
}

export async function setApiKey(secrets: vscode.SecretStorage): Promise<void> {
  const provider = await pickKeyProvider("Set the API key for");
  if (provider && (await askForKey(secrets, provider))) {
    vscode.window.showInformationMessage(`${KEYS[provider].label} API key saved.`);
  }
}

export async function deleteApiKey(secrets: vscode.SecretStorage): Promise<void> {
  const provider = await pickKeyProvider("Delete the saved API key for");
  if (!provider) return;
  await secrets.delete(secretName(provider));
  vscode.window.showInformationMessage(`${KEYS[provider].label} API key deleted.`);
}
