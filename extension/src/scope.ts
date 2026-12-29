import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { UserError } from "./env";

const PERSONAL = [
  "Desktop", "Documents", "Downloads", "Library", "Movies", "Music", "Pictures", "Public", "Videos",
  "OneDrive", "Dropbox", "iCloudDrive", "Google Drive", "Applications", "AppData",
];
const PROJECT_FILES = [
  ".git", ".review", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt",
  "package.json", "go.mod", "Cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts", "composer.json",
  "Gemfile", "Package.swift", "pubspec.yaml", "CMakeLists.txt", "mix.exs",
];

/** The real location, so that links and different spellings of a folder compare equal. */
function real(folder: string): string {
  try {
    return fs.realpathSync.native(folder);
  } catch {
    return path.resolve(folder);
  }
}

const sameCase = (p: string): string => (process.platform === "linux" ? p : p.toLowerCase());

/** Whether `inner` is `outer` or somewhere below it. */
function isWithin(inner: string, outer: string): boolean {
  const rel = path.relative(sameCase(outer), sameCase(inner));
  return rel === "" || (rel !== ".." && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel));
}

/** A folder that belongs to the user or the system as a whole, such as Desktop, not to a project. */
export function isGlobalFolder(folder: string, home: string = os.homedir()): boolean {
  const target = real(folder);
  const base = real(home);
  // Covers the home folder and everything above it, up to the top of the disk.
  if (isWithin(base, target) || path.dirname(target) === target) return true;
  const personal = PERSONAL.map((name) => sameCase(real(path.join(base, name))));
  if (personal.includes(sameCase(target))) return true;
  const system = ["/tmp", "/var", "/etc", "/usr", "/opt", "/Applications", "/Library", "/System", "/Volumes", "/mnt", "/media", "/srv"];
  if (process.env.SystemRoot) system.push(process.env.SystemRoot);
  if (process.env.ProgramFiles) system.push(process.env.ProgramFiles);
  return system.some((dir) => sameCase(real(dir)) === sameCase(target));
}

/** Names of separate projects directly inside a folder that is not a project itself. */
export function projectsInside(folder: string): string[] {
  const isProject = (dir: string): boolean => PROJECT_FILES.some((f) => fs.existsSync(path.join(dir, f)));
  if (isProject(folder)) return [];
  const names = fs
    .readdirSync(folder, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && !entry.name.startsWith("."))
    .map((entry) => entry.name)
    .filter((name) => isProject(path.join(folder, name)));
  return names.length > 1 ? names : [];
}

/**
 * The part of the project at `typed` (absolute, or relative to the project), relative to the
 * project. Empty means all of it. Throws if it is outside the project or is not a kind of code the engine reads.
 */
export function partOf(root: string, typed: string, extensions: Set<string>): string {
  const cleaned = typed.trim().replace(/^(["'])(.*)\1$/, "$2");
  const target = path.resolve(root, cleaned);
  if (!fs.existsSync(target)) throw new UserError(`${cleaned} was not found in this project.`, "failed");
  if (!isWithin(real(target), real(root))) {
    throw new UserError(
      `${cleaned} is outside the folder you opened. Open its project folder instead.`,
      "failed"
    );
  }
  if (fs.statSync(target).isFile() && !extensions.has(path.extname(target).toLowerCase())) {
    throw new UserError("That kind of file cannot be analysed. Choose a folder or a code file.", "failed");
  }
  return path.relative(real(root), real(target)).split(path.sep).join("/");
}
