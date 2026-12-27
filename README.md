# The Review Surface

A review tool for AI-generated code that compares three layers for every module, class, and function:

- **Is** — a blind AI summary written from the code alone (design hidden).
- **Ought** — a human-ratified design statement committed in `.review/ought/*.md`.
- **Checked** — executable tests and evals tagged by origin (`acceptance` vs `developer`).

Divergence between them is the finding.

## Repository Layout

- `engine/` — Python library `revsurf` + thin CLI (`analyse`, `export`, `accept`, `contest`, `comment`, `check`, `loop`, `serve`).
- `viewer/` — Standalone HTML/CSS/JS graph viewer (zero CDN loads) shared by the VS Code extension and GitHub Pages site.
- `site/` — Landing page deployed to GitHub Pages by CI with generated `site/data/`.
- `extension/` — Minimal TypeScript VS Code extension (Analyse command, tree view, file decorations, graph webview).
- `demos/demo-repo/` — Billing & ledger sample repository with seeded drift, cycle, layer violation, near-duplicate utility, and unverified node.
- `demo_seeds/` — The planted problems and expected results for each demo. Kept outside `demos/` so the agents cannot read the answers.
- `.github/workflows/` — `ci.yml` (lint + tests) and `review.yml` (analyse `demos/demo-repo/`, export JSON, deploy Pages).
- `docs/` — Design note, architecture, prompt caching guide, and open questions.

## Run Locally

```bash
# Analyse demos/demo-repo offline (recorded-response fake for reproducible CI/local runs)
PYTHONPATH=engine/src python3 -m revsurf.cli analyse demos/demo-repo --offline

# Export static JSON matching the API shapes in engine/src/revsurf/export/shapes.py
PYTHONPATH=engine/src/ python3 -m revsurf.cli export demos/demo-repo --out site/data

# Copy viewer into site/viewer (handled automatically by CI and optional --viewer flag)
PYTHONPATH=engine/src python3 -m revsurf.cli check demos/demo-repo
```

Or with `uv`:

```bash
cd engine && uv sync --extra dev
uv run pytest
uv run lint-imports
```

## Choose the AI Provider

`analyse` and `loop` take `--provider`:

| Provider | Needs | Models |
|---|---|---|
| `anthropic` (default) | `ANTHROPIC_API_KEY` | Claude Haiku and Sonnet |
| `claude-code` | A local Claude Code login | Claude Haiku and Sonnet |
| `gemini` | `GEMINI_API_KEY` from [Google AI Studio](https://aistudio.google.com/apikey) | Gemini Flash-Lite and Flash |

```bash
cd engine
uv run --extra dev revsurf analyse ../demos/demo-repo --provider gemini
```

Gemini models and prices are set in `engine/src/revsurf/config.py`. On Gemini's free tier, Google
may use what you send to improve its products, so use a paid key for private code. Summaries are
regenerated when the provider changes.

## Agent Loop

`loop` runs QA → developer → manager on one function:

```bash
cd engine
uv run --extra dev revsurf loop billing.retry:with_backoff ../demos/demo-repo --provider claude-code
```

After each developer try, the engine runs every test and structure check itself. A failed try goes
straight back to the developer with the reason. The manager takes over once the checks pass or after
3 tries. It passes the work, or explains what is wrong so a human can decide. If it rejects work that
passed the checks, the developer uses any tries that are left.

The agents work on a temporary copy, so your project is not changed. If they change anything, the
result is saved as `.review/cache/loop-changes.patch`. Read it, then apply it from the project
folder with `patch -p1 < .review/cache/loop-changes.patch`.

If a loop is interrupted, run the same command again: it continues from the next step. The step that
was running starts over. A finished loop starts again, and so does an interrupted one if your code,
tests, design or task changed since. Use `--restart` to ignore the saved progress.

The developer runs on the Claude Agent SDK, so it can edit code only with `claude-code` or
`anthropic`. With `gemini` it has no tools and reports that it is blocked. Tests run on your
computer and may be written by a model. They get no API keys, but they are not sandboxed.

### Role Memory

After a loop, each agent may propose up to two lessons for its own notes in `.review/agents/`
(`qa.md`, `developer.md`, `manager.md`). Each lesson must cite something the engine recorded, such as
a test that failed after an edit. The manager then accepts or rejects it. A lesson that would change
the design is not saved; it is reported for a person to decide. The next loop puts the saved lessons
in that agent's prompt. Most loops teach nothing new, so expect no change most of the time.

These files are updated in your real project, so review and commit them like code. You can edit them
or add your own notes, which are never removed. Lessons are marked for checking when the code they
came from changes. A lesson that goes 20 analysis runs without use, no longer fits or is replaced
moves to `.review/agents/archive/`, which agents never read. QA is asked only about its own
passing tests and never sees code. This adds up to four AI calls per loop; `--no-memory` turns it
off, and `--offline` never saves lessons.

## VS Code Extension

The extension runs the engine on your computer and needs this repository's engine installed
(`cd engine && uv sync --extra dev`), or `revsurf` on your PATH.

```bash
cd extension
npm install && npm run compile
```

Then open `extension/` in VS Code, press F5, and open a project that has a `.review/` folder in the
new window. **Review: Analyse workspace** asks which AI to use the first time:

- `claude-code` uses the Claude Code login on that computer.
- `gemini` and `anthropic` use your own API key, kept in VS Code's secure storage. Run
  **Review: Set API key** or **Review: Delete API key** to change it.
- `offline` uses no AI, so its summaries are placeholders.

Change it later with **Review: Choose AI provider**. To review an item, use **Accept**, **Contest** or **Comment** in the graph tab
(**Review: Open graph**) or right-click it in the outline. None of these call an AI. The **?** button,
or **Review: How it works**, explains what everything means.

## Summary Files

`analyse` also writes a `SUMMARY.md` in each code folder, describing the folder, its files and their
functions. It never replaces a `SUMMARY.md` you wrote yourself. Use `--no-markdown` to turn this
off; `--offline` and `--no-ai` runs do not write them.

## Review Locally

```bash
cd engine
uv run --extra dev revsurf serve ../demos/demo-repo   # then open http://localhost:8000
```

Accept, contest or comment on any item. Feedback is saved in the reviewed repository, in
`.review/acceptance.json` (current state) and `.review/feedback.json` (history), so it can be
committed. The published site shows feedback but cannot save it.
