# The Review Surface

Code can pass its own tests and still not do what it was designed to do. The Review Surface finds
where they disagree. For every module, class and function in your project, it compares:

- **Is**: what the code does. An AI writes this from the code alone and never sees the design.
- **Ought**: what the code should do. You write and approve this.
- **Checked**: what your tests cover.

## What You Need

- Python 3.11 or later, in any project. The tool itself runs on it.
- One AI option: [Claude Code](https://code.claude.com/docs/en/setup) installed and logged in, a
  [Gemini API key](https://aistudio.google.com/apikey), an
  [Anthropic API key](https://platform.claude.com/keys/api-keys), or a
  [Sarvam API key](https://dashboard.sarvam.ai).

## Install

Click **Install** on this page, or in VS Code open the Extensions view, search for **Review Surface**
and click **Install**. From a terminal:

```bash
code --install-extension MeghaManoj.review-surface
```

## Languages

Python, JavaScript, TypeScript, Vue, Svelte, Java, Kotlin, Scala, C, C++, C#, Go, Rust, PHP, Ruby,
Swift, Objective-C, Dart, Bash, PowerShell, Lua, R, Julia, Elixir, Haskell, SQL and about 55 more. A
project can mix them. For a few rarer languages, whole files are summarized instead of each function.

Data and markup files (JSON, YAML, HTML, CSS, Markdown), tests, and downloaded or built code are
skipped.

## Start

1. Open a folder with code.
2. Click the **Review Surface** icon in the left bar, then **Analyse Workspace**.
3. Choose which AI to use. A small project takes about a minute.
4. Run **Review: Open graph** from the Command Palette and click an item to see what it does.

**To review only part of a project,** right-click a folder or code file in the Explorer and choose
**Review: Analyse a folder or file**, or run that command and type its path. Only that part is sent to
the AI and shown.

It works only inside the folder you opened. It refuses global folders such as Desktop or your home
folder, and asks before analysing a large project or a folder that holds several projects.

Without designs you get summaries, a dependency graph, and checks for import cycles and duplicate
code. To find code that does not follow its design, right-click an item in the outline, choose
**Review: Write design**, describe what it should do, save, and analyse again.

**Layers.** Every file is put in a layer: Front end, API, Logic, Data, Background jobs or Operations,
from what its code does rather than its name. The graph shows one lane per layer; click a layer to see
only its files. The guesses are saved in `.review/structure.yaml` as proposed. Open a layer and click
**Approve** once you agree; approved entries are never changed by the tool. A call between layers
that breaks a rule, such as business code depending on the API, needs correction once both layers
are approved.

Use **Accept**, **Contest** and **Comment** to record what you think of each item. The **?** button
explains the marks.

## What It Sends and Saves

- **Your code is sent to the AI you choose.** Nothing is sent with `offline`, but its summaries are
  only placeholders. On Gemini's free tier, Google may use what you send to improve its products.
- **API keys** are kept in VS Code's secure storage.
- **Your tests are run** when you analyse: the files in `tests/acceptance` and `tests/developer`. Only
  use this on projects you trust.
- **In your project** it creates a `.review/` folder and a `SUMMARY.md` in each code folder. It never
  changes your code. Turn the summary files off with the `reviewSurface.writeSummaryFiles` setting.
- **The first time you use Anthropic with an API key,** it downloads the Anthropic package from PyPI.
  This needs `pip`.
- **The first time you analyse a language other than Python,** it downloads language support from PyPI
  once, about 17 to 33 MB. This also needs `pip`. No project code is sent.

## Limits

- If you open several folders at once, only the first is used.
- Links between files are worked out from names. In languages other than Python, calls on objects
  whose type is not written nearby are left out of the graph.
- Python tests must be plain functions, without pytest fixtures. They run with the Python this extension
  finds. If they need installed packages, set `reviewSurface.pythonPath` to your project's Python.
- For tests in other languages, add `.review/tests.yaml` with a command that runs one file, and put
  `revsurf: node=<item>` in a comment in each test file:

  ```yaml
  acceptance: node --test {file}
  ```
- AI checks can be wrong. Read a finding before you act on it.
