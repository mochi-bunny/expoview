// The one place that knows which environment the viewer runs in: the VS Code extension's
// webview, the local `revsurf serve` server, or a published static site. Everything else
// in the viewer calls `appHost`, so a new home for the graph (a desktop app, another
// editor's webview) only has to provide this interface:
//
//   kind            "extension" in a webview, "web" anywhere served over http(s)
//   theme()         "dark" or "light" — the editor's theme in VS Code, the system's otherwise
//   openHelp()      show the help page (the extension opens it as a tab; elsewhere it is a link)
//   session(base)   Promise<{ writable, reviewer }> — whether reviews can be saved here
//   saveReview(m)   persist { kind, id, hash, text }; rejects with the reason on failure
//   onExternalChange(cb)  something was reviewed outside this page (extension only)
//
// Reviews go to the extension over postMessage, or to the review server over http. A page
// served as plain files (the published site) cannot save: session() reports writable false.

const vscode = window.acquireVsCodeApi ? window.acquireVsCodeApi() : null;
const isExtension = Boolean(vscode);

function theme() {
  // The editor's theme inside VS Code, the system's anywhere else.
  const editorTheme = document.body.className.match(/vscode-(light|dark|high-contrast)/);
  if (editorTheme) {
    const dark = editorTheme[1] !== "light" && !document.body.classList.contains("vscode-high-contrast-light");
    return dark ? "dark" : "light";
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** Save through the extension, which answers with { type: "saved", error? }. */
function saveInExtension(message) {
  return new Promise((resolve, reject) => {
    const done = ({ data }) => {
      if (data.type !== "saved") return;
      window.removeEventListener("message", done);
      if (data.error) reject(new Error(data.error));
      else resolve();
    };
    window.addEventListener("message", done);
    vscode.postMessage(message);
  });
}

async function saveOnServer(nodeId, path, body) {
  const res = await fetch(`../nodes/${encodeURIComponent(nodeId)}/${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-review-surface": "1" },
    body: JSON.stringify(body),
  });
  if (res.ok) return;
  const reply = await res.json().catch(() => ({}));
  throw new Error(typeof reply.detail === "string" ? reply.detail : "Could not save.");
}

export const appHost = {
  kind: isExtension ? "extension" : "web",
  isExtension,
  theme,

  openHelp() {
    if (isExtension) vscode.postMessage({ type: "help" });
    // Elsewhere the help link is a plain anchor and needs nothing.
  },

  async session(dataBase) {
    if (isExtension) return { writable: true, reviewer: document.body.dataset.reviewer || "" };
    try {
      const res = await fetch(`${dataBase}/session.json`);
      if (!res.ok) throw new Error(String(res.status));
      return await res.json();
    } catch {
      return { writable: false, reviewer: "" };
    }
  },

  /** Persist a review. kind: "accept" | "contest" | "comment" | "approve-layer". */
  saveReview({ kind, id, hash, text }) {
    if (isExtension) return saveInExtension({ type: "review", kind, id, hash, text });
    if (kind === "approve-layer") {
      return fetch("../layers/approve", {
        method: "POST",
        headers: { "content-type": "application/json", "x-review-surface": "1" },
        body: JSON.stringify({ path: id }),
      }).then(async (res) => {
        if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || "Could not save.");
      });
    }
    let body, endpoint;
    if (kind === "contest") {
      body = { hash, reason: text };
      endpoint = "contest";
    } else if (kind === "comment") {
      body = { hash, text };
      endpoint = "comments";
    } else {
      body = { hash };
      endpoint = "accept";
    }
    return saveOnServer(id, endpoint, body);
  },

  onExternalChange(callback) {
    if (!isExtension) return;
    window.addEventListener("message", ({ data }) => {
      if (data.type === "changed") callback();
    });
  },
};
