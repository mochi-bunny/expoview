"""Thin CLI wrapper over the revsurf library: analyse, export, accept, check, loop, serve."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from revsurf.agents.design import slug
from revsurf.agents.llm import LLMError, report_waits
from revsurf.config import PROVIDER_HELP, PROVIDERS, EngineConfig
from revsurf.export.markdown import write_folder_summaries
from revsurf.export.static import export_static_site_data
from revsurf.pipeline import (
    NothingToAnalyseError,
    ReviewConflictError,
    UnsupportedLanguageError,
    analyse_repository,
    ensure_analysis_is_current,
    record_feedback,
    refresh_review_states,
    run_design_workflow,
    run_task_loop,
    update_layer_map,
)
from revsurf.store.db import ReviewDatabase
from revsurf.store.repo_files import git_user_name
from revsurf.syntax import LanguagePackMissingError


def revsurf_version() -> str:
    """The engine version, read lazily so the module import stays light."""
    from revsurf import __version__

    return __version__


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="revsurf",
        description="The Review Surface CLI — thin wrapper over the revsurf engine library.",
    )
    parser.add_argument(
        "--version", action="version", version=f"revsurf {revsurf_version()}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyse = sub.add_parser("analyse", help="Analyse a repository into .review/cache/index.db")
    p_analyse.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_analyse.add_argument(
        "--only", default="", metavar="PATH", help="Analyse just this folder or file in the project"
    )
    p_analyse.add_argument("--offline", action="store_true", help="Use recorded-response fake LLM")
    p_analyse.add_argument(
        "--provider",
        choices=PROVIDERS,
        default="anthropic",
        help=PROVIDER_HELP,
    )
    p_analyse.add_argument("--no-ai", action="store_true", help="Skip blind summary generation")
    p_analyse.add_argument("--no-tests", action="store_true", help="Skip running test suites")

    p_analyse.add_argument(
        "--no-markdown", action="store_true", help="Do not write a SUMMARY.md in each code folder"
    )

    p_export = sub.add_parser("export", help="Export SQLite index to static JSON files")
    p_export.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_export.add_argument("--out", type=Path, default=Path("site/data"))

    p_accept = sub.add_parser("accept", help="Accept a node at its current content hash")
    p_accept.add_argument("node_id", type=str)
    p_accept.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_accept.add_argument("--reviewer", type=str, default="human")

    feedback_parsers = [p_accept]
    for name, word in (("contest", "reason"), ("comment", "text")):
        p_feedback = sub.add_parser(name, help=f"{name.capitalize()} on a node (saved in .review/)")
        p_feedback.add_argument("node_id", type=str)
        p_feedback.add_argument("text", metavar=word, type=str)
        p_feedback.add_argument("repo", type=Path, default=Path("."), nargs="?")
        p_feedback.add_argument("--reviewer", type=str, default="human")
        feedback_parsers.append(p_feedback)
    for p_feedback in feedback_parsers:
        p_feedback.add_argument(
            "--refresh",
            action="store_true",
            help="Update the saved results too, without AI calls. Refused if the code changed "
            "since the last analysis",
        )
        p_feedback.add_argument(
            "--hash", type=str, default=None, help="Refuse if the item is not this exact version"
        )

    p_layers = sub.add_parser(
        "layers",
        help="Save layer guesses in structure.yaml as proposed, approve them, and list the map",
    )
    p_layers.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_layers.add_argument(
        "--approve", action="append", default=[], metavar="PATH", help="Approve this entry"
    )
    p_layers.add_argument("--approve-all", action="store_true", help="Approve every proposal")
    p_layers.add_argument("--reviewer", type=str, default=None, help="Default: your git user.name")
    p_layers.add_argument("--json", action="store_true", help="Print the map as JSON")

    p_check = sub.add_parser("check", help="Exit non-zero on needs_correction findings")
    p_check.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_check.add_argument("--fail-on-unverified", action="store_true")

    p_loop = sub.add_parser("loop", help="Run one QA -> developer -> manager verify slice")
    p_loop.add_argument("node_id", type=str)
    p_loop.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_loop.add_argument("--objective", type=str, default="Implement ratified design contract")
    p_loop.add_argument("--thread-id", type=str, default=None)
    p_loop.add_argument("--offline", action="store_true")
    p_loop.add_argument(
        "--provider",
        choices=PROVIDERS,
        default="anthropic",
        help=PROVIDER_HELP,
    )

    p_loop.add_argument(
        "--no-memory",
        action="store_true",
        help="Do not ask the agents for lessons or update .review/agents/",
    )
    p_loop.add_argument(
        "--restart",
        action="store_true",
        help="Start from the beginning instead of continuing an interrupted loop",
    )

    p_design = sub.add_parser(
        "design", help="Plan features with the designer and researcher agents, before any code"
    )
    p_design.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_design.add_argument("--idea", default="", help="What you want to build")
    p_design.add_argument(
        "--name", default="", help="Name of the design. Use the same name to continue it"
    )
    p_design.add_argument("--provider", choices=PROVIDERS, default="anthropic", help=PROVIDER_HELP)

    p_serve = sub.add_parser("serve", help="Open the viewer locally and save feedback")
    p_serve.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--reviewer", type=str, default=None, help="Default: your git user.name")
    p_serve.add_argument(
        "--viewer",
        type=Path,
        default=None,
        help="Folder with the viewer's static files, when it is not installed with the engine",
    )

    p_paths = sub.add_parser(
        "paths",
        help="Print the engine's resolved paths, for tools that drive the engine",
    )
    p_paths.add_argument("repo", type=Path, default=Path("."), nargs="?")
    p_paths.add_argument("--json", action="store_true", help="Print the paths as JSON")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    # Every command that calls an AI says when it waits out a rate limit, on stderr.
    report_waits(lambda line: print(line, file=sys.stderr, flush=True))
    try:
        return _run(args)
    except (LLMError, UnsupportedLanguageError, LanguagePackMissingError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        if args.command == "loop":
            print(_LOOP_SAVED, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(f"\nStopped. {_LOOP_SAVED if args.command == 'loop' else ''}", file=sys.stderr)
        return 130


_LOOP_SAVED = "Finished steps are saved. Run the same command again to continue."


class OutsideProjectError(ValueError):
    """The path to analyse is not inside the project."""


def _part_of(root: Path, only: str) -> str:
    """`only` relative to the project, or an empty string for all of it."""
    if not only:
        return ""
    path = (root / only).resolve()
    if not path.is_relative_to(root):
        raise OutsideProjectError(f"{only} is outside the project folder {root}.")
    if not path.exists():
        raise OutsideProjectError(f"{only} does not exist in {root}.")
    return "" if path == root else path.relative_to(root).as_posix()


def _design(args: argparse.Namespace) -> int:
    root = args.repo.resolve()
    if not root.is_dir():
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 2

    def ask(question: str) -> str | None:
        try:
            return input(question)
        except EOFError:
            return None

    idea = args.idea.strip()
    if not idea and not args.name:
        idea = (ask("What would you like to build? ") or "").strip()
        if not idea:
            return 0
    session = run_design_workflow(
        EngineConfig(repo_root=root, provider=args.provider),
        name=slug(args.name or idea),
        idea=idea,
        reviewer=git_user_name(root),
        ask=ask,
        say=lambda text: print(text, flush=True),
        progress=lambda text: print(text, file=sys.stderr, flush=True),
        repo_arg=str(args.repo),
    )
    if session.messages and session.stage != "planned":
        print(f"To continue: revsurf design {args.repo} --name {session.name}")
    return 0


def _layer_report(cfg: EngineConfig, result: Any, as_json: bool) -> str:
    """The layer map as a short table, or as JSON."""
    from revsurf.store.repo_files import load_structure_map

    entries = load_structure_map(cfg.structure_path).layers
    view = result.view
    files_per_entry: dict[str, int] = {}
    for key in view.entry.values():
        files_per_entry[key] = files_per_entry.get(key, 0) + 1
    rows = [
        {
            "path": k,
            "layer": e.layer,
            "status": "approved" if e.status == "ratified" else "proposed",
            "clause_id": e.clause_id,
            "confidence": e.confidence,
            "evidence": e.evidence,
            "approved_by": e.approved_by,
            "files": files_per_entry.get(k, 0),
        }
        for k, e in sorted(entries.items())
    ]
    breaks = [
        {
            "src": b.src,
            "dst": b.dst,
            "rule": b.clause_id,
            "reason": b.reason,
            "counts": "finding" if approved else "waits for approval",
        }
        for b, approved in view.breaks
    ]
    if as_json:
        payload = {"entries": rows, "unmapped": view.unmapped, "rule_breaks": breaks}
        return json.dumps(payload, indent=2)
    out = []
    if result.approved_now:
        out.append(f"Approved: {', '.join(result.approved_now)}")
    if result.proposals_changed:
        out.append(f"Updated the proposals in {cfg.structure_path.relative_to(cfg.repo_root)}")
    width = max((len(k) for k in entries), default=4)
    for r in rows:
        mark = "approved" if r["status"] == "approved" else f"proposed ({r['confidence']})"
        out.append(f"  {r['clause_id']:<6} {r['path']:<{width}}  {r['layer']:<16} {mark}")
        if r["status"] == "proposed":
            out.append(f"  {'':<6} {'':<{width}}  why: {r['evidence']}")
    waiting = sum(r["status"] == "proposed" for r in rows)
    out.append(f"{len(rows)} entries, {waiting} waiting for approval")
    if view.unmapped:
        out.append("Not in the map: " + ", ".join(view.unmapped))
    for b in breaks:
        out.append(f"  {b['rule']}: {b['src']} -> {b['dst']}. {b['reason']} ({b['counts']})")
    if result.states_refreshed:
        out.append("Review states updated.")
    return "\n".join(out)


def _run(args: argparse.Namespace) -> int:

    if args.command == "analyse":
        root = args.repo.resolve()
        try:
            cfg = EngineConfig(
                repo_root=root,
                offline=args.offline,
                provider=args.provider,
                only=_part_of(root, args.only),
            )
            summary = analyse_repository(
                cfg,
                run_ai_summaries=not args.no_ai,
                run_tests=not args.no_tests,
                progress=lambda line: print(line, file=sys.stderr, flush=True),
            )
        except (NothingToAnalyseError, OutsideProjectError, LanguagePackMissingError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        written: list[Path] = []
        # Offline text is a placeholder, so it must not replace real summaries.
        if not (args.no_markdown or args.no_ai or args.offline):
            written, skipped = write_folder_summaries(cfg)
            for path in skipped:
                print(f"warning: kept {path}, which this tool did not write", file=sys.stderr)
        print(
            json.dumps(
                {
                    "run_id": summary.run_id,
                    "commit_sha": summary.commit_sha,
                    "nodes": summary.node_count,
                    "edges": summary.edge_count,
                    "states": summary.state_counts,
                    "cycles": summary.cycles_count,
                    "layer_violations": summary.layer_violations_count,
                    "duplicates": summary.duplicates_count,
                    "skipped_files": list(summary.skipped_files),
                    "summary_files": [str(p.relative_to(cfg.repo_root)) for p in written],
                },
                indent=2,
            )
        )
        return 0

    if args.command == "export":
        cfg = EngineConfig(repo_root=args.repo.resolve())
        out = export_static_site_data(cfg, args.out.resolve())
        print(f"Exported static data to {out}")
        return 0

    if args.command in ("accept", "contest", "comment"):
        cfg = EngineConfig(repo_root=args.repo.resolve())
        text = "" if args.command == "accept" else args.text
        try:
            if args.refresh:
                ensure_analysis_is_current(cfg)
            entry = record_feedback(
                cfg, args.node_id, args.command, text, args.reviewer, expected_hash=args.hash
            )
        except (ReviewConflictError, KeyError, ValueError) as exc:
            print(f"error: {exc.args[0]}", file=sys.stderr)
            return 2
        if args.refresh:
            refresh_review_states(cfg)
        print(f"Saved {entry.kind} on {entry.node_id} @ {entry.content_hash}")
        return 0

    if args.command == "layers":
        root = args.repo.resolve()
        cfg = EngineConfig(repo_root=root)
        try:
            result = update_layer_map(
                cfg,
                approve=args.approve or None,
                approve_all=args.approve_all,
                approver=args.reviewer or git_user_name(root),
            )
        except KeyError as exc:
            print(f"error: {exc.args[0]}", file=sys.stderr)
            return 2
        print(_layer_report(cfg, result, as_json=args.json))
        return 0

    if args.command == "check":
        cfg = EngineConfig(repo_root=args.repo.resolve())
        with ReviewDatabase(cfg.index_db_path) as db:
            run = db.get_latest_run()
            if run is None:
                print("No analysis run found.", file=sys.stderr)
                return 2
            states = db.get_review_states(run.run_id)
        needs = [nid for nid, s in sorted(states.items()) if s.state == "needs_correction"]
        unver = [nid for nid, s in sorted(states.items()) if s.state == "unverified"]
        print(f"Run {run.run_id}: {len(needs)} needs_correction, {len(unver)} unverified")
        if needs:
            return 1
        if args.fail_on_unverified and unver:
            return 1
        return 0

    if args.command == "loop":
        cfg = EngineConfig(
            repo_root=args.repo.resolve(), offline=args.offline, provider=args.provider
        )
        res = run_task_loop(
            cfg,
            node_id=args.node_id,
            objective=args.objective,
            thread_id=args.thread_id,
            progress=lambda line: print(line, file=sys.stderr, flush=True),
            learn=not args.no_memory,
            restart=args.restart,
        )
        patch_path = cfg.cache_dir / "loop-changes.patch"
        patch_path.write_text(res.changes, encoding="utf-8")
        print(
            json.dumps(
                {
                    "run_id": res.run_id,
                    "thread_id": res.thread_id,
                    "verdict": res.verdict,
                    "clause_id": res.clause_id,
                    "reason": res.reason,
                    "developer_tries": res.attempts,
                    "resumed_at": res.resumed_at or None,
                    "completed_steps": res.completed_steps,
                    "used_langgraph": res.used_langgraph,
                    "agent_runs": len(res.agent_runs),
                    "changed_files": re.findall(r"^\+\+\+ b/(.+)$", res.changes, re.MULTILINE),
                    "lessons": res.lessons,
                    "patch": str(patch_path) if res.changes else None,
                },
                indent=2,
            )
        )
        return 0

    if args.command == "design":
        return _design(args)

    if args.command == "serve":
        import uvicorn

        from revsurf.export.server import create_app

        app = create_app(args.repo.resolve(), reviewer=args.reviewer, viewer_dir=args.viewer)
        print(f"Review Surface: http://localhost:{args.port}/")
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
        return 0

    if args.command == "paths":
        cfg = EngineConfig(repo_root=args.repo.resolve())
        from revsurf.export.server import resolve_viewer_dir

        paths = cfg.path_map()
        # Empty when no viewer copy ships with the engine; hosts then serve their own.
        paths["viewer_dir"] = str(resolve_viewer_dir(cfg) or "")
        if args.json:
            print(json.dumps(paths, indent=2))
        else:
            for name, value in paths.items():
                print(f"{name}: {value}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
