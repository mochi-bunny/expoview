"""analyse says what it is doing, so a long run is not mistaken for a hang."""

from __future__ import annotations

import contextlib
from pathlib import Path

from revsurf.agents import llm
from revsurf.config import EngineConfig
from revsurf.pipeline import analyse_repository


def test_analyse_reports_each_stage_and_agent(tmp_path: Path) -> None:
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop/__init__.py").write_text("")
    (tmp_path / "shop/cart.py").write_text("def total(xs):\n    return sum(xs)\n")
    lines: list[str] = []
    config = EngineConfig(repo_root=tmp_path, offline=True)
    analyse_repository(config, run_tests=False, progress=lines.append)
    assert lines[0] == "Read the code: 2 files, 3 items"  # the package and cart.py
    assert any(line.startswith("Blind summary agent:") for line in lines)
    assert lines[-1].startswith("Working out review states")
    # A second run reuses the summaries and says so.
    lines.clear()
    analyse_repository(config, run_tests=False, progress=lines.append)
    assert any("reused" in line for line in lines)


def test_retries_report_their_wait(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    class Busy:
        status_code = 429

        def json(self) -> dict[str, object]:
            return {"error": {"message": "slow down"}}

    class Client:
        def post(self, *a: object, **k: object) -> Busy:
            return Busy()

    waits: list[str] = []
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    llm.report_waits(waits.append)
    try:
        with contextlib.suppress(llm.LLMError):
            llm._post_with_retries("Gemini", Client(), "u", {}, {})
    finally:
        llm.report_waits(None)
    assert len(waits) == llm._MAX_ATTEMPTS - 1
    assert "rate limit" in waits[0] and "Gemini" in waits[0]
