"""Review states: "accepted" must only ever come from a person accepting something."""

from __future__ import annotations

from pathlib import Path

from revsurf.config import EngineConfig
from revsurf.pipeline import analyse_repository, record_feedback, refresh_review_states
from revsurf.store.db import ReviewDatabase


def _states(config: EngineConfig) -> dict[str, str]:
    with ReviewDatabase(config.index_db_path) as db:
        run = db.get_latest_run()
        assert run is not None
        return {nid: r.state for nid, r in db.get_review_states(run.run_id).items()}


def test_nothing_is_accepted_until_a_person_accepts_it(tmp_path: Path) -> None:
    files = {
        "shop/__init__.py": "",
        "shop/queue.py": "def next_job(jobs):\n    return jobs.pop(0) if jobs else None\n",
        "shop/settings.py": "LIMIT = 3\n",  # a file with no functions
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    config = EngineConfig(repo_root=tmp_path, offline=True)
    analyse_repository(config, run_tests=False)
    states = _states(config)
    assert "accepted" not in states.values()
    assert states["shop.queue"] == "unverified"  # rolled up from its untested function
    assert states["shop.settings"] == "created"

    # Accepting the only thing inside a file accepts what the file holds, and nothing else.
    record_feedback(config, "shop.settings", "accept", "", "Sam")
    refresh_review_states(config)
    states = _states(config)
    assert states["shop.settings"] == "accepted"
    assert states["shop.queue"] != "accepted" and states["shop"] != "accepted"
