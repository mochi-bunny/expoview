# Host Contracts

How to embed the Review Surface engine in a host — the VS Code extension today, a desktop app
or web backend tomorrow. The engine (`engine/src/revsurf`, the `revsurf` package) is the core;
it knows nothing about any host. A host integrates through exactly three contracts, each pinned
by tests in `engine/tests/test_cli_contract.py`:

1. The **CLI process contract** — spawn `revsurf`, read its output.
2. The **export data contract** — read the JSON files `analyse`/`export` write.
3. The **viewer host contract** — embed the graph viewer and save reviews through it.

There is also a direct **embedding API** for hosts that run the engine in-process.

## 1. The CLI process contract

The engine is a plain command-line tool. A host spawns it and reads:

**stdout** — human-readable output, except where noted: `analyse`, `loop` and `paths --json`
print a JSON object as their last output. Parse stdout only for those.

**stderr** — progress lines, one per line, safe to show as they arrive. Known failures print
exactly one line starting with `error: `; a host can show its text to the user and ignore the
rest of stderr. A cancelled run (SIGINT) prints `Stopped.` and exits 130.

**exit codes** — `0` success; `1` findings present (`check` only); `2` known failure, with the
`error: ` line on stderr; `130` cancelled. Anything else is an engine bug.

**--version** — prints `revsurf <version>` and exits 0. Hosts can probe this to find a
compatible engine.

### `revsurf paths`

A host that reads or writes inside the reviewed project must not hardcode the engine's folder
layout. It asks the engine:

```bash
revsurf paths /path/to/project --json
```

```json
{
  "repo_root": "...", "review_dir": "...", "cache_dir": "...",
  "scope": "...", "index_db": "...", "loop_db": "...",
  "export_dir": "...", "serve_data_dir": "...",
  "ought_dir": "...", "policy": "...", "design_dir": "...", "agents_dir": "...",
  "acceptance": "...", "feedback": "...", "structure": "...", "harness": "...",
  "viewer_dir": "..."
}
```

`viewer_dir` is empty when no viewer copy ships with the engine; the host then serves its own.

## 2. The export data contract

`revsurf export <repo> --out <dir>` writes the viewer's data as static JSON. The engine's
server reads the same layout from `serve_data_dir`. Hosts read these files directly:

| File | Contents |
|---|---|
| `runs/latest.json` | The latest run: id, commit, counts. Read this first; `run_id` keys the rest |
| `graph/<scope>.json` | Nodes and edges for a scope (`root`, or a package path) |
| `nodes/index.json` | Every node, by id |
| `nodes/<node>.json` | One item's detail, including its reviews |
| `tree/<scope>.json` | The outline tree |
| `overlays/index.json`, `overlays/<name>/<scope>.json` | Optional overlay data |
| `runs/<run_id>/agents.json` | Agent activity from the loop |
| `layers.json` | The layer map, when the project has layers |
| `session.json` | `{ writable, reviewer }` — whether reviews can be saved here |

File names for nodes and scopes come from `safe_filename` (`revsurf.export.static`): `/` becomes
`_`, `:` becomes `__`, and capitals are marked with a trailing `~` because `Cart` and `cart` are
the same file on many computers. Node JSON files use the node id with `:` replaced; scopes use
the scope path.

## 3. The viewer host contract

`viewer/` is plain HTML, CSS and JavaScript with no build step and no CDN. It runs in three
places today: the extension's webview, `revsurf serve`, and the published site.

All knowledge of *where it is running* lives in `viewer/host.js` (`appHost`). A new host
implements the same interface — see the header of that file. Everything else in the viewer,
including `theme.js`, is host-agnostic.

The data directory is passed in as `data-base` on `<body>`; reviews are saved through
`appHost.saveReview`, which in a webview goes to the extension over postMessage
(`{type: "review", kind, id, hash, text}`, answered by `{type: "saved", error?}`), and on a
server goes to `POST ../nodes/<id>/<accept|contest|comments>` with the `x-review-surface`
header, plus `POST ../layers/approve` for layer approvals.

## 4. The embedding API

Hosts that run the engine in-process (a desktop app, a test suite) import the names re-exported
from the package root — nothing else is stable:

```python
from revsurf import EngineConfig, analyse_repository, record_feedback
```

The names load lazily, so `import revsurf` never pulls in the parser, the store or an AI SDK —
a constraint pinned by `test_import_revsurf_stays_light`, and required for browser (WASM)
builds. The service boundary is `revsurf.pipeline`; an import-linter contract forbids the
modules it orchestrates from importing it back.

## Optional extras

A bare `pip install revsurf` (or `pip install -r requirements-core.txt`) parses, checks and
exports, and analyses with `--offline`. The AI providers and the agent loop need
`pip install 'revsurf[ai]'` (already included in `requirements.txt`), and `revsurf serve` needs
`revsurf[server]`. A missing package raises a clean `LLMError` naming the extra to install —
never a traceback.

## Agent backends

Roles that edit code or search it (the developer, the researcher) run their tools through an
**agent backend** (`revsurf/agents/backends.py`). The engine owns every tool: what exists, what
it does, and the PathGuard that confines it to the workspace copy. A backend only carries the
prompt and the tool calls to a model runtime and back, so the sandbox and the trace are the
same for all of them.

| Backend | Provider | Runtime |
|---|---|---|
| `ClaudeAgentBackend` | `anthropic`, `claude-code` | The Claude Agent SDK, with only the engine's tools present |
| `OpenCodeBackend` | `opencode` | The user's `opencode` CLI — model and provider come from the user's own opencode configuration, so any API OpenCode supports works |

The OpenCode backend exposes the engine's tools as one MCP server
(`python -m revsurf.agents.mcp_server`), which forwards every call over a local TCP socket back
into the engine process, where the guard and the trace run. The CLI's own editing and shell
tools are denied in a project config written into a temporary directory for the run. The
engine-side guard is the sandbox; the config denials are defence in depth.

A client declares what it can do with an `agent_kind` attribute; `backend_for(llm)` builds the
runner from it without type checks. New backends — another CLI agent that speaks MCP, a future
in-process runtime — need no change in the roles. The sandbox test in
`tests/test_agent_backends.py` drives the real MCP server subprocess and asserts a
path-traversal write is refused and a workspace write lands.

The `opencode` provider is best-effort against the CLI's current behaviour (message format,
flags), like any provider the engine does not run in CI; failures surface as a clean `LLMError`.

## Viewer and server locations

`create_app` and `revsurf serve` find the viewer in this order:

1. An explicit `viewer_dir` argument / `--viewer` flag.
2. The `REVSURF_VIEWER_DIR` environment variable.
3. A copy bundled inside the engine package (`revsurf/export/viewer`).
4. This repository's `viewer/` checkout — the development case.

None found, the API still serves; only the viewer pages are absent. A desktop app bundles the
viewer and points the engine at it with (1) or (2).
