// Follow the editor's theme inside VS Code, and the system's anywhere else.
const editorTheme = document.body.className.match(/vscode-(light|dark|high-contrast)/);
const dark = editorTheme
  ? editorTheme[1] !== "light" && !document.body.classList.contains("vscode-high-contrast-light")
  : window.matchMedia("(prefers-color-scheme: dark)").matches;
if (dark) document.documentElement.setAttribute("data-theme", "dark");
