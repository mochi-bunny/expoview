# Review Surface Engine (`revsurf`)

Standalone Python library and thin CLI for The Review Surface.

## Quickstart

With `uv`:

```bash
cd engine
uv sync --extra dev
uv run revsurf analyse ../demos/demo-repo --offline
uv run revsurf export ../demos/demo-repo --out ../site/data
uv run pytest
uv run lint-imports
```

Without installing optional dependencies (stdlib-only smoke run on Python 3.11+):

```bash
PYTHONPATH=engine/src python3 -m revsurf.cli analyse demos/demo-repo --offline
PYTHONPATH=engine/src python3 -m revsurf.cli export demos/demo-repo --out site/data
```
