"""Local review server: the viewer, the exported JSON, and the endpoints that save feedback.

Binds to localhost only. Writes need a custom header, which browsers do not let other sites send
without permission, and the Host check stops DNS rebinding.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from revsurf.config import EngineConfig
from revsurf.export.static import export_static_site_data, safe_filename
from revsurf.model.types import FeedbackKind
from revsurf.pipeline import (
    ReviewConflictError,
    ensure_analysis_is_current,
    record_feedback,
    refresh_review_states,
    update_layer_map,
)
from revsurf.store.db import ReviewDatabase
from revsurf.store.repo_files import git_user_name

WRITE_HEADER = "x-review-surface"
LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def resolve_viewer_dir(config: EngineConfig) -> Path | None:
    """Where the viewer's static files are, so the engine can run outside this repository.

    Order: an explicit `EngineConfig.viewer_dir`, then REVSURF_VIEWER_DIR, then a copy packaged
    inside the engine, then this repository's checkout. None when no copy has an index.html.
    """
    candidates = [
        *(c for c in (config.viewer_dir, os.environ.get("REVSURF_VIEWER_DIR")) if c),
        Path(__file__).resolve().parent / "viewer",  # bundled inside the installed package
        Path(__file__).resolve().parents[4] / "viewer",  # this repository's checkout
    ]
    for candidate in map(Path, candidates):
        if (candidate / "index.html").is_file():
            return candidate
    return None


class AcceptBody(BaseModel):
    hash: str


class LayerApproveBody(BaseModel):
    path: str  # a layer map entry, or "*" for every proposal


class ContestBody(BaseModel):
    hash: str
    reason: str = Field(min_length=1, max_length=2000)


class CommentBody(BaseModel):
    hash: str
    text: str = Field(min_length=1, max_length=2000)


def create_app(
    repo_root: Path, reviewer: str | None = None, viewer_dir: Path | None = None
) -> FastAPI:
    """Create the app that serves the viewer and saves feedback into .review/.

    The viewer is optional: without it the API and the exported data still work, which suits
    a desktop app that shows the viewer itself.
    """
    config = EngineConfig(repo_root=repo_root, viewer_dir=viewer_dir)
    data_dir = config.cache_dir / "api_export"
    author = reviewer or git_user_name(repo_root)
    lock = Lock()
    app = FastAPI(title="The Review Surface API", version="0.1.0")
    export_static_site_data(config, data_dir)
    resolved_viewer_dir = resolve_viewer_dir(config)

    def sync_latest_run() -> None:
        """Re-export if `analyse` ran while the server was up."""
        with ReviewDatabase(config.index_db_path) as db:
            run = db.get_latest_run()
        exported = json.loads((data_dir / "runs" / "latest.json").read_text(encoding="utf-8"))
        if run is not None and run.run_id != exported["run_id"]:
            export_static_site_data(config, data_dir)

    def read(rel: str) -> Any:
        target = data_dir / rel
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"Not found: {rel}")
        return json.loads(target.read_text(encoding="utf-8"))

    def save(node_id: str, kind: FeedbackKind, seen_hash: str, text: str = "") -> Any:
        with lock:
            try:
                ensure_analysis_is_current(config)
                record_feedback(config, node_id, kind, text, author, expected_hash=seen_hash)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail="Item not found") from exc
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except ReviewConflictError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            refresh_review_states(config)
            export_static_site_data(config, data_dir)
        return read(f"nodes/{safe_filename(node_id)}.json")

    @app.middleware("http")
    async def local_only(request: Request, call_next: Any) -> Any:
        if request.url.hostname not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Local use only"}, status_code=403)
        if request.method not in ("GET", "HEAD") and WRITE_HEADER not in request.headers:
            return JSONResponse({"detail": f"Missing {WRITE_HEADER} header"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/", include_in_schema=False)
    def home() -> Any:
        if resolved_viewer_dir is None:
            return JSONResponse(
                {"detail": "Viewer not found. Set REVSURF_VIEWER_DIR or pass viewer_dir."}, 404
            )
        return RedirectResponse("/viewer/index.html")

    @app.get("/data/session.json")
    def session() -> dict[str, Any]:
        return {"writable": True, "reviewer": author}

    @app.get("/data/runs/latest.json")
    @app.get("/runs/latest")
    def runs_latest() -> Any:
        with lock:
            sync_latest_run()
        return read("runs/latest.json")

    @app.get("/tree")
    def get_tree(root: str = "root") -> Any:
        return read(f"tree/{safe_filename(root)}.json")

    @app.get("/nodes/{node_id}")
    def get_node(node_id: str) -> Any:
        return read(f"nodes/{safe_filename(node_id)}.json")

    @app.get("/graph")
    def get_graph(scope: str = "root") -> Any:
        return read(f"graph/{safe_filename(scope)}.json")

    @app.get("/overlays")
    def get_overlays() -> Any:
        return read("overlays/index.json")

    @app.get("/overlays/{name}")
    def get_overlay(name: str, scope: str = "root") -> Any:
        return read(f"overlays/{safe_filename(name)}/{safe_filename(scope)}.json")

    @app.get("/runs/{run_id}/agents")
    def get_run_agents(run_id: str) -> Any:
        return read(f"runs/{safe_filename(run_id)}/agents.json")

    @app.post("/nodes/{node_id}/accept")
    def accept(node_id: str, body: AcceptBody) -> Any:
        return save(node_id, "accept", body.hash)

    @app.post("/nodes/{node_id}/contest")
    def contest(node_id: str, body: ContestBody) -> Any:
        return save(node_id, "contest", body.hash, body.reason)

    @app.post("/nodes/{node_id}/comments")
    def comment(node_id: str, body: CommentBody) -> Any:
        return save(node_id, "comment", body.hash, body.text)

    @app.post("/layers/approve")
    def approve_layer(body: LayerApproveBody) -> Any:
        with lock:
            try:
                every = body.path == "*"
                result = update_layer_map(
                    config,
                    approve=None if every else [body.path],
                    approve_all=every,
                    approver=author,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
            export_static_site_data(config, data_dir)
        return {"approved": result.approved_now}

    if resolved_viewer_dir is not None:
        app.mount("/viewer", StaticFiles(directory=resolved_viewer_dir), name="viewer")
    app.mount("/data", StaticFiles(directory=data_dir), name="data")
    return app
