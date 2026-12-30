"""The Review Surface engine.

This module is the engine's embedding API: the names re-exported here are what a host
(a desktop app, a web backend, the CLI) may rely on. Anything not listed in `__all__` is
engine-internal and may change without notice.

The names load lazily, so `import revsurf` stays cheap and never pulls in the parser,
the database or an AI SDK. Hosts should import from here, not from submodules:

    from revsurf import EngineConfig, analyse_repository
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

__version__ = "0.1.0"

# name -> (module, attribute), resolved on first use by __getattr__ below.
_EXPORTS: dict[str, tuple[str, str]] = {
    # Configuration and provider choices.
    "EngineConfig": ("revsurf.config", "EngineConfig"),
    "PROVIDERS": ("revsurf.config", "PROVIDERS"),
    "PROVIDER_HELP": ("revsurf.config", "PROVIDER_HELP"),
    # Analysis, review recording and the design/loop workflows (the service layer).
    "analyse_repository": ("revsurf.pipeline", "analyse_repository"),
    "ensure_analysis_is_current": ("revsurf.pipeline", "ensure_analysis_is_current"),
    "record_feedback": ("revsurf.pipeline", "record_feedback"),
    "refresh_review_states": ("revsurf.pipeline", "refresh_review_states"),
    "update_layer_map": ("revsurf.pipeline", "update_layer_map"),
    "run_task_loop": ("revsurf.pipeline", "run_task_loop"),
    "run_design_workflow": ("revsurf.pipeline", "run_design_workflow"),
    # Errors a host may want to catch.
    "NothingToAnalyseError": ("revsurf.pipeline", "NothingToAnalyseError"),
    "ReviewConflictError": ("revsurf.pipeline", "ReviewConflictError"),
    "UnsupportedLanguageError": ("revsurf.pipeline", "UnsupportedLanguageError"),
    # Exported results and the file-name rule of the export data contract.
    "export_static_site_data": ("revsurf.export.static", "export_static_site_data"),
    "safe_filename": ("revsurf.export.static", "safe_filename"),
    # The results database, for hosts that read it directly.
    "ReviewDatabase": ("revsurf.store.db", "ReviewDatabase"),
    # The local review server. Needs the server extra: pip install 'revsurf[server]'.
    "create_app": ("revsurf.export.server", "create_app"),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    try:
        module_name, attribute = _EXPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    return getattr(import_module(module_name), attribute)


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
