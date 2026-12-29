"""Each file's layer (Front end, API, Logic, Data, Background jobs, Operations) and its export."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from revsurf.config import EngineConfig
from revsurf.export.static import export_static_site_data
from revsurf.graph.layers import guess_layer
from revsurf.pipeline import analyse_repository


@pytest.mark.parametrize(
    ("path", "source", "layer", "why"),
    [
        ("x/index.html", "", "Front end", ".html file"),
        ("x/001.sql", "", "Data", ".sql file"),
        ("x/keep.sh", "", "Operations", ".sh file"),
        ("x/app.py", "from flask import Flask", "API", "runs a web server"),
        (
            "x/h.py",
            "class H(BaseHTTPRequestHandler):\n    def do_GET(self): ...",
            "API",
            "web server",
        ),
        ("x/store.py", "rows = conn.execute('SELECT id FROM orders')", "Data", "SQL"),
        ("x/page.js", "document.getElementById('x')", "Front end", "changes the web page"),
        ("x/run.py", "from celery import shared_task", "Background jobs", "scheduled"),
        ("x/fees.py", "def fee(x):\n    return x", "Logic", "no sign"),
    ],
)
def test_layer_comes_from_what_the_code_does(path: str, source: str, layer: str, why: str) -> None:
    guess = guess_layer(path, source)
    assert guess.layer == layer and why in guess.reason


@pytest.mark.parametrize(
    "source",
    [
        "def ship(order, express=False):\n    return 0",  # a word, not the Express framework
        "API_KEY = 'x'\ntoken = login(api_key)",  # an API key is not a web API
        "import sqlite3\n\ndef total(conn: sqlite3.Connection): ...",  # a type hint, no query
        "from shop.errors import ApiError\n\ndef take():\n    raise ApiError(404, 'x')",
    ],
)
def test_names_and_borrowed_words_do_not_decide(source: str) -> None:
    assert guess_layer("api/db/worker/x.py", source).layer == "Logic"


def test_a_person_can_override_a_guess() -> None:
    overrides = {"backend": "Data", "backend/api/server.py": "Gateway"}
    assert guess_layer("backend/api/auth.py", "", overrides).layer == "Data"
    guess = guess_layer("backend/api/server.py", "", overrides)
    assert guess.layer == "Gateway" and "structure.yaml" in guess.reason


def test_meaningless_names_are_placed_by_code_and_links(tmp_path: Path) -> None:
    files = {
        "q/__init__.py": "",
        "q/gate.py": (
            "from http.server import BaseHTTPRequestHandler\nfrom q import flow\n\n"
            "class H(BaseHTTPRequestHandler):\n    def do_GET(self):\n        flow.run()\n"
        ),
        "q/flow.py": "from q import keep, rate\n\ndef run():\n    return keep.load() + rate.add(1)",
        "q/rate.py": "def add(x):\n    return x + 1\n",
        "q/keep.py": "def load():\n    return conn.execute('SELECT n FROM t').fetchone()\n",
        ".review/structure.yaml": 'version: "v1"\n',
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    config = EngineConfig(repo_root=tmp_path, offline=True)
    analyse_repository(config)
    out = tmp_path / "out"
    export_static_site_data(config, out)

    data = json.loads((out / "layers.json").read_text())
    by_name = {layer["name"]: [m["id"] for m in layer["modules"]] for layer in data["layers"]}
    assert by_name == {"API": ["q.gate"], "Logic": ["q.flow", "q.rate"], "Data": ["q.keep"]}
    reasons = {m["id"]: m["reason"] for layer in data["layers"] for m in layer["modules"]}
    assert "uses the Data layer" in reasons["q.flow"]
    assert reasons["q.rate"] == "used only by the Logic layer"
    links = {(link["src"], link["dst"]) for link in data["links"]}
    assert links == {("API", "Logic"), ("Logic", "Data")}
    root = json.loads((out / "graph/root.json").read_text())["nodes"]
    nodes = {n["id"]: n["layer"] for n in root}
    assert nodes["q.keep:load"] == "Data" and nodes["q"] == ""  # folders get no layer
