"""The contracts a host (VS Code extension, desktop app, web backend) relies on.

These tests pin the engine's outward-facing behaviour so hosts do not break silently:
the `paths` command, the stderr error grammar, `--version`, the viewer resolution order
and the lazy embedding API in `revsurf/__init__.py`. If one of these tests fails for a
feature change, the change is a breaking one: version the contract or update hosts.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine" / "src"))

from revsurf.cli import main as cli_main  # noqa: E402
from revsurf.export.server import resolve_viewer_dir  # noqa: E402

# Every path a host may ask for. A removed or renamed key is a breaking change.
PATH_KEYS = (
    "repo_root",
    "review_dir",
    "cache_dir",
    "scope",
    "index_db",
    "loop_db",
    "export_dir",
    "serve_data_dir",
    "ought_dir",
    "policy",
    "design_dir",
    "agents_dir",
    "acceptance",
    "feedback",
    "structure",
    "harness",
    "viewer_dir",
)


class TestPathsCommand:
    def test_json_output_has_the_documented_keys(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cli_main(["paths", str(tmp_path), "--json"]) == 0
        paths = json.loads(capsys.readouterr().out)
        assert tuple(k for k in paths if k != "viewer_dir") == PATH_KEYS[:-1]
        for value in paths.values():
            assert Path(value).is_absolute()

    def test_plain_output_lists_the_same_paths(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cli_main(["paths", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        for key in PATH_KEYS:
            assert f"{key}: " in out

    def test_viewer_dir_is_reported_even_when_missing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("REVSURF_VIEWER_DIR", raising=False)
        assert cli_main(["paths", str(tmp_path), "--json"]) == 0
        assert "viewer_dir" in json.loads(capsys.readouterr().out)


class TestErrorGrammar:
    def test_known_failures_are_one_error_line_and_exit_two(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # A host parses stderr for "error: " lines; there must be exactly one, on one line.
        assert cli_main(["accept", "no.such:node", str(tmp_path)]) == 2
        err = capsys.readouterr().err
        error_lines = [line for line in err.splitlines() if line.startswith("error: ")]
        assert len(error_lines) == 1
        assert error_lines[0].startswith("error: ")

    def test_unknown_command_exits_two_without_traceback(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(SystemExit) as exc:
            cli_main(["no-such-command"])
        assert exc.value.code == 2


class TestVersionFlag:
    def test_version_prints_the_engine_version(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as exc:
            cli_main(["--version"])
        assert exc.value.code == 0
        assert capsys.readouterr().out.startswith("revsurf ")


class TestViewerResolution:
    def test_explicit_config_beats_the_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_dir, config_dir = tmp_path / "from-env", tmp_path / "from-config"
        for folder in (env_dir, config_dir):
            folder.mkdir()
            (folder / "index.html").write_text("<html></html>", encoding="utf-8")
        monkeypatch.setenv("REVSURF_VIEWER_DIR", str(env_dir))
        from revsurf.config import EngineConfig

        config = EngineConfig(repo_root=tmp_path, viewer_dir=config_dir)
        assert resolve_viewer_dir(config) == config_dir

    def test_environment_variable_is_honoured(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_dir = tmp_path / "viewer"
        env_dir.mkdir()
        (env_dir / "index.html").write_text("<html></html>", encoding="utf-8")
        monkeypatch.setenv("REVSURF_VIEWER_DIR", str(env_dir))
        from revsurf.config import EngineConfig

        assert resolve_viewer_dir(EngineConfig(repo_root=tmp_path)) == env_dir

    def test_none_when_no_copy_exists(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("REVSURF_VIEWER_DIR", raising=False)
        # Pretend the module lives somewhere with no viewer anywhere above it.
        far_away = tmp_path / "a" / "b" / "c" / "d"
        far_away.mkdir(parents=True)
        from revsurf.config import EngineConfig

        with mock.patch("revsurf.export.server.__file__", str(far_away / "server.py")):
            assert resolve_viewer_dir(EngineConfig(repo_root=tmp_path)) is None


class TestEmbeddingApi:
    def test_import_revsurf_stays_light(self) -> None:
        # The embedding API loads lazily: importing the package must not pull in the
        # parser, the store or any AI SDK. Browser and desktop builds depend on this.
        code = (
            "import sys, revsurf; heavy = [m for m in sys.modules if m.startswith("
            "('revsurf.pipeline', 'revsurf.store', 'revsurf.parse', 'anthropic', "
            "'langgraph', 'claude_agent'))]; assert not heavy, heavy"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=str(ROOT / "engine" / "src"),
            check=False,
        )
        assert result.returncode == 0, result.stderr

    def test_exported_names_resolve(self) -> None:
        import revsurf

        for name in revsurf.__all__:
            assert getattr(revsurf, name) is not None

    def test_dir_lists_the_api(self) -> None:
        import revsurf

        listing = dir(revsurf)
        assert "analyse_repository" in listing
        assert "EngineConfig" in listing
