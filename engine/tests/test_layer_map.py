"""The layer map: proposals saved in structure.yaml, approval, unmapped files and layer rules."""

from __future__ import annotations

import json
from pathlib import Path

from revsurf.config import EngineConfig
from revsurf.export.static import export_static_site_data
from revsurf.graph.layers import LayerGuess, propose_layer_map
from revsurf.pipeline import analyse_repository, update_layer_map
from revsurf.store.repo_files import LayerEntry, load_structure_map, save_layer_map

STRUCTURE = """version: "v1"
# who owns what
owners:
  q: "team"
prohibited_dirs:
  - "tmp_helpers"
"""


def _project(root: Path, extra: dict[str, str] | None = None) -> EngineConfig:
    files = {
        "q/__init__.py": "",
        "q/web/__init__.py": "",
        "q/web/gate.py": (
            "from http.server import BaseHTTPRequestHandler\nfrom q.core import flow\n\n"
            "class H(BaseHTTPRequestHandler):\n    def do_GET(self):\n        flow.run()\n"
        ),
        "q/core/__init__.py": "",
        "q/core/flow.py": "from q.store import keep\n\ndef run():\n    return keep.load()\n",
        "q/store/__init__.py": "",
        "q/store/keep.py": "def load():\n    return conn.execute('SELECT n FROM t').fetchone()\n",
        ".review/structure.yaml": STRUCTURE,
        **(extra or {}),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return EngineConfig(repo_root=root, offline=True)


def test_analyse_saves_proposals_and_keeps_the_rest_of_the_file(tmp_path: Path) -> None:
    config = _project(tmp_path)
    analyse_repository(config)
    text = config.structure_path.read_text()
    assert text.startswith(STRUCTURE)  # the person's own lines and comments are untouched
    entries = load_structure_map(config.structure_path).layers
    assert {k: (e.layer, e.status) for k, e in entries.items()} == {
        "q/core": ("Logic", "proposed"),
        "q/store": ("Data", "proposed"),
        "q/web": ("API", "proposed"),
    }
    assert entries["q/web"].confidence == "high" and "web server" in entries["q/web"].evidence
    assert len({e.clause_id for e in entries.values()}) == 3
    # A second run changes nothing.
    analyse_repository(config)
    assert config.structure_path.read_text() == text


def test_approved_entries_are_never_changed(tmp_path: Path) -> None:
    config = _project(tmp_path)
    update_layer_map(config)
    result = update_layer_map(config, approve=["q/core"], approver="Sam")
    assert result.approved_now == ["q/core"]
    entry = load_structure_map(config.structure_path).layers["q/core"]
    assert (entry.status, entry.approved_by) == ("ratified", "Sam")
    # A person edits the approved layer by hand; the next run keeps it.
    path = config.structure_path
    path.write_text(path.read_text().replace('layer: "Logic"', 'layer: "Rules"'))
    update_layer_map(config)
    assert load_structure_map(path).layers["q/core"].layer == "Rules"


def test_new_folders_are_proposed_and_unmapped_until_then(tmp_path: Path) -> None:
    config = _project(tmp_path)
    update_layer_map(config, approve_all=True, approver="Sam")
    (tmp_path / "q/jobs").mkdir()
    (tmp_path / "q/jobs/__init__.py").write_text("")
    (tmp_path / "q/jobs/nightly.py").write_text(
        "import schedule\nfrom q.core import flow\n\nschedule.every().day.do(flow.run)\n"
    )
    out = tmp_path / "out"
    analyse_repository(config)  # writes the proposal for the new folder
    export_static_site_data(config, out)
    data = json.loads((out / "layers.json").read_text())
    by_path = {e["path"]: e for e in data["entries"]}
    assert by_path["q/jobs"]["status"] == "proposed"
    assert by_path["q/jobs"]["layer"] == "Background jobs"
    assert all(by_path[p]["status"] == "ratified" for p in ("q/core", "q/store", "q/web"))
    assert data["unmapped"] == []
    # A file added after the last analysis is listed until the next one.
    (tmp_path / "q/web/extra.py").write_text("def x():\n    return 1\n")
    view = update_layer_map(config).view
    assert view.unmapped == [] and view.status["q.web.extra"] == "ratified"  # q/web covers it


def test_layer_rules_count_only_between_approved_layers(tmp_path: Path) -> None:
    config = _project(
        tmp_path,
        {
            "q/store/keep.py": "from q.web import gate\n\ndef load():\n"
            "    gate.H\n    return conn.execute('SELECT n FROM t').fetchone()\n"
        },
    )
    view = update_layer_map(config).view
    assert [(b.clause_id, approved) for b, approved in view.breaks] == [("L-RULE-02", False)]
    summary = analyse_repository(config)
    assert summary.layer_violations_count == 0  # a proposed layer is not a finding yet
    update_layer_map(config, approve_all=True, approver="Sam")
    summary = analyse_repository(config)
    assert summary.layer_violations_count == 1
    assert summary.state_counts.get("needs_correction", 0) >= 1


def test_a_folder_that_mixes_layers_is_split() -> None:
    def g(layer: str, conf: str = "high") -> LayerGuess:
        return LayerGuess(layer, f"{layer} sign", conf)

    proposals = propose_layer_map(
        {
            "app/api/routes.py": g("API"),
            "app/api/auth.py": g("API", "medium"),
            "app/db/models.py": g("Data"),
            "app/main.py": g("API"),
            "tool.sh": g("Operations"),
        }
    )
    assert [(p.path, p.layer, p.confidence, p.files) for p in proposals] == [
        ("app/api", "API", "medium", 2),
        ("app/db", "Data", "high", 1),
        ("app/main.py", "API", "high", 1),
        ("tool.sh", "Operations", "high", 1),
    ]


def test_save_layer_map_replaces_only_its_block(tmp_path: Path) -> None:
    path = tmp_path / "structure.yaml"
    path.write_text('version: "v1"\nlayers:\n  web: API\n\n# rules\nprohibited_dirs: ["x"]\n')
    assert load_structure_map(path).layers["web"] == LayerEntry("API")  # plain = approved
    save_layer_map(path, {"web": LayerEntry("API", "ratified", "L-01")})
    text = path.read_text()
    assert text.startswith('version: "v1"\n') and text.endswith('# rules\nprohibited_dirs: ["x"]\n')
    assert load_structure_map(path).layers["web"].clause_id == "L-01"
    assert load_structure_map(path).prohibited_dirs == ["x"]
    save_layer_map(path, {"web": LayerEntry("API", "ratified", "L-01")})
    assert path.read_text() == text  # writing the same map again changes nothing
