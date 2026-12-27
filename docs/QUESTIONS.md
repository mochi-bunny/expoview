# Open Questions & Implementation Notes

1. **Zero-dependency local smoke mode vs `uv` runtime**
   - The engine declares the full locked stack (`typer`, `pydantic`, `networkx`, `radon`, `anthropic`, `claude-agent-sdk`, `langgraph`, `langgraph-checkpoint-sqlite`, `import-linter`) in `engine/pyproject.toml`.
   - When optional runtime packages are absent in a fresh local Python environment, thin stdlib adapters in `export/shapes.py`, `agents/loop.py`, and `store/repo_files.py` keep the CLI, tests, and static exporter runnable offline with zero network calls. Confirm whether CI should strictly fail if `langgraph` or `pydantic` are missing.

2. **Bundled Cytoscape.js / ELK vs built-in SVG layered renderer**
   - To keep `viewer/` 100% zero-CDN and offline-ready without needing `npm install`, `viewer/viewer.js` currently implements a deterministic layered SVG layout with fixed node positions and zero re-layout on overlay toggles. If desired for larger repos (100+ nodes), bundle `cytoscape` + `cytoscape-elk` locally via esbuild into `viewer/vendor/`.

3. **Real Anthropic API verification**
   - All demos/demo-repo runs and tests execute with `--offline` using `FakeLLMClient` (preserving realistic `prefix_hash` and `cache_creation_input_tokens` / `cache_read_input_tokens` accounting). Live verification against Anthropic models requires setting `ANTHROPIC_API_KEY`.

4. **Transitive invalidation tuning**
   - `state/staleness.py` propagates staleness to transitive callers via `calls` and `imports`. On larger repos, decide whether to cap propagation depth or distinguish *re-affirm* from *re-ratify* in the UI.
