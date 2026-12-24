"""Optional local FastAPI server exposing the exact same shapes as export/static.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from revsurf.config import EngineConfig
from revsurf.export.static import _safe_filename, export_static_site_data


def create_app(repo_root: Path) -> Any:
    """Create a FastAPI app serving the exported Review Surface JSON."""
    from fastapi import FastAPI, HTTPException  # type: ignore[import-untyped]

    config = EngineConfig(repo_root=repo_root)
    data_dir = config.cache_dir / "api_export"
    app = FastAPI(title="The Review Surface API", version="0.1.0")

    def _read(rel: str) -> Any:
        target = data_dir / rel
        if not target.exists():
            export_static_site_data(config, data_dir)
        if not target.exists():
            raise HTTPException(status_code=404, detail=f"Not found: {rel}")
        return json.loads(target.read_text(encoding="utf-8"))

    @app.get("/runs/latest")
    def runs_latest() -> Any:
        return _read("runs/latest.json")

    @app.get("/tree")
    def get_tree(root: str = "root") -> Any:
        return _read(f"tree/{_safe_filename(root)}.json")

    @app.get("/nodes/{node_id}")
    def get_node(node_id: str) -> Any:
        return _read(f"nodes/{_safe_filename(node_id)}.json")

    @app.get("/graph")
    def get_graph(scope: str = "root") -> Any:
        return _read(f"graph/{_safe_filename(scope)}.json")

    @app.get("/overlays")
    def get_overlays() -> Any:
        return _read("overlays/index.json")

    @app.get("/overlays/{name}")
    def get_overlay(name: str, scope: str = "root") -> Any:
        return _read(f"overlays/{name}/{_safe_filename(scope)}.json")

    @app.get("/runs/{run_id}/agents")
    def get_run_agents(run_id: str) -> Any:
        return _read(f"runs/{run_id}/agents.json")

    return app
