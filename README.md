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
- `demo-repo/` — Billing & ledger sample repository with seeded drift, cycle, layer violation, near-duplicate utility, and unverified node (`demo-repo/SEEDED.md`).
- `.github/workflows/` — `ci.yml` (lint + tests) and `review.yml` (analyse `demo-repo/`, export JSON, deploy Pages).
- `docs/` — Design note, architecture, prompt caching guide, and open questions.

## Run Locally

```bash
# Analyse demo-repo offline (recorded-response fake for reproducible CI/local runs)
PYTHONPATH=engine/src python3 -m revsurf.cli analyse demo-repo --offline

# Export static JSON matching the API shapes in engine/src/revsurf/export/shapes.py
PYTHONPATH=engine/src/ python3 -m revsurf.cli export demo-repo --out site/data

# Copy viewer into site/viewer (handled automatically by CI and optional --viewer flag)
PYTHONPATH=engine/src python3 -m revsurf.cli check demo-repo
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
uv run --extra dev revsurf analyse ../demo-repo --provider gemini
```

Gemini models and prices are set in `engine/src/revsurf/config.py`. On Gemini's free tier, Google
may use what you send to improve its products, so use a paid key for private code. Summaries are
regenerated when the provider changes.

## Review Locally

```bash
cd engine
uv run --extra dev revsurf serve ../demo-repo   # then open http://localhost:8000
```

Accept, contest or comment on any item. Feedback is saved in the reviewed repository, in
`.review/acceptance.json` (current state) and `.review/feedback.json` (history), so it can be
committed. The published site shows feedback but cannot save it.
