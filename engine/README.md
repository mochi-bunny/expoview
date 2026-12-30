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

## Install sizes

`requirements.txt` installs everything: the server extra and the AI extras (`revsurf[ai,server]`).
For a minimal, offline-capable engine — parsing, checks, export, no AI SDKs — use
`requirements-core.txt` or `pip install revsurf`. The AI extras are only needed for `--provider`
and the agent loop; the server extra for `revsurf serve`.

## Embedding the engine

A host (the VS Code extension, a desktop app) integrates through three contracts: the CLI
process contract, the export data contract and the viewer host contract. They are documented in
[docs/04_host_contracts.md](../docs/04_host_contracts.md) and pinned by
`tests/test_cli_contract.py`. In-process hosts import the names re-exported from the package
root (`from revsurf import EngineConfig, analyse_repository`); anything else is internal.
