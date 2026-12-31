// Apply the theme before the first paint: the editor's inside VS Code, the system's elsewhere.
// The choice lives in host.js, so every host is handled in one place.
import { appHost } from "./host.js";

if (appHost.theme() === "dark") document.documentElement.setAttribute("data-theme", "dark");
