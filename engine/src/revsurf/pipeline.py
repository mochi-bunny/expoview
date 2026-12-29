"""High-level library orchestration called by the thin CLI."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from revsurf.agents.design import DesignSession, DesignWorkflow
from revsurf.agents.learning import MEMORY_ROLES, learn_from_loop
from revsurf.agents.llm import make_llm_client
from revsurf.agents.loop import LoopResult, run_delegation_loop
from revsurf.agents.memory import (
    mark_used,
    parse_role_memory,
    refresh,
    render_archive_md,
    render_role_memory_md,
)
from revsurf.agents.prompts.builder import DesignDoc, Policy, TaskSpec
from revsurf.agents.prompts.sanitize import CleanCode, files_for_ai
from revsurf.agents.roles.blind_summary import run_blind_summary
from revsurf.agents.roles.drift_check import DriftVerdict, run_drift_check
from revsurf.checks.layer_map import (
    LayerView,
    approve_layers,
    resolve_layers,
    update_layer_proposals,
)
from revsurf.checks.reuse import check_near_duplicates
from revsurf.checks.structure import check_structure
from revsurf.checks.tests import discover_and_run_tests
from revsurf.config import DEFAULT_MODELS, EngineConfig
from revsurf.graph.build import CodeGraph, build_graph
from revsurf.graph.metrics.compute import compute_all_metrics, detect_cycles
from revsurf.hashing import canonical_json, sha256_prefixed
from revsurf.model.types import (
    AcceptanceRecord,
    AgentRunRecord,
    FeedbackEntry,
    FeedbackKind,
    Node,
    RunRecord,
    SummaryRecord,
)
from revsurf.parse.walker import ParseResult, parse_repository
from revsurf.state.review_state import compute_review_states, summarize_coverage
from revsurf.store.db import ReviewDatabase
from revsurf.store.repo_files import (
    OughtEntry,
    append_feedback,
    load_acceptance,
    load_harness_profile,
    load_memory_archive,
    load_ought_entries,
    load_policy,
    load_role_memory,
    load_structure_map,
    load_test_commands,
    save_acceptance,
    save_memory_archive,
    save_role_memory,
)


@dataclass(frozen=True)
class AnalysisSummary:
    run_id: str
    commit_sha: str
    node_count: int
    edge_count: int
    state_counts: dict[str, int]
    cycles_count: int
    layer_violations_count: int
    duplicates_count: int
    skipped_files: tuple[str, ...] = ()


def _git_commit_sha(repo_root: Path) -> str:
    env_sha = os.environ.get("GITHUB_SHA", "").strip()
    if env_sha:
        return env_sha[:7]
    if (repo_root / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "rev-parse", "--short=7", "HEAD"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return "working"


def _actions_run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if server and repo and run_id:
        return f"{server}/{repo}/actions/runs/{run_id}"
    return ""


def _covers(only: str, path: str) -> bool:
    return not only or path == only or path.startswith(f"{only}/")


def _limit_to(parsed: ParseResult, only: str) -> ParseResult:
    """Keep the nodes in the folder or file `only`, plus the packages around them."""
    if not only:
        return parsed
    by_id = {n.node_id: n for n in parsed.nodes}
    keep = {n.node_id for n in parsed.nodes if _covers(only, n.path)}
    for nid in list(keep):
        parent = by_id[nid].parent_id
        while parent in by_id and parent not in keep:
            keep.add(parent)
            parent = by_id[parent].parent_id
    return replace(
        parsed,
        nodes=[n for n in parsed.nodes if n.node_id in keep],
        edges=[e for e in parsed.edges if e.src_id in keep and e.dst_id in keep],
    )


def _parse(config: EngineConfig) -> ParseResult:
    return parse_repository(config.repo_root, excluded_dirs=config.excluded_dirs, skip_broken=True)


def _analysed_part(config: EngineConfig) -> str:
    """The part of the project the latest analysis covered."""
    path = config.scope_path
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def _container_files(node: Node, graph: CodeGraph) -> list[CleanCode]:
    """Return the cleaned files a class, module or package summary covers."""
    if node.kind == "function":
        return []
    covered = [node]
    if node.kind == "module":
        covered += [
            n
            for nid, n in sorted(graph.nodes.items())
            if n.kind == "module" and nid.startswith(f"{node.node_id}.")
        ]
    return files_for_ai(covered)


def _only_wraps_a_folder(node: Node, graph: CodeGraph) -> bool:
    """True for folders like src/main/java, whose summary would repeat the folder inside."""
    if not node.is_folder:
        return False
    inside = [n for n in graph.nodes.values() if n.parent_id == node.node_id]
    return len(inside) == 1 and inside[0].is_folder


def _ought_summaries(entries: dict[str, OughtEntry]) -> dict[str, SummaryRecord]:
    return {
        nid: SummaryRecord(
            node_id=nid,
            content_hash="",
            kind="ought",
            text=e.text,
            model="human",
            prompt_version="ought",
            design_version=e.design_version,
            ratified_by=e.ratified_by,
        )
        for nid, e in entries.items()
    }


def analyse_repository(
    config: EngineConfig,
    run_ai_summaries: bool = True,
    run_tests: bool = True,
    progress: Callable[[str], None] = lambda _: None,
) -> AnalysisSummary:
    """Run full AST parse, metrics, tests, structure/reuse checks, blind summaries, and state.

    `progress` is told what is happening, one short line at a time.
    """
    # Built first so a missing key or login fails before anything is written.
    llm = make_llm_client(config.provider, config.offline) if run_ai_summaries else None
    started_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    commit_sha = _git_commit_sha(config.repo_root)
    run_id = f"r_{started_at.replace('-', '').replace(':', '').replace('T', '_').rstrip('Z')}"

    # The whole project is read, so links to code outside the chosen part are still checked. Only
    # that part is summarized and shown.
    project = _parse(config)
    whole = build_graph(project.nodes, project.edges)
    parsed = _limit_to(project, config.only)
    if not parsed.nodes:
        raise NothingToAnalyseError(
            f"No code was found in {config.only or config.repo_root.name}. Tests, downloaded "
            "packages, and data or markup files such as JSON and HTML are not analysed."
        )
    graph = build_graph(parsed.nodes, parsed.edges)
    files_read = sum(n.kind == "module" and not n.is_folder for n in parsed.nodes)
    progress(f"Read the code: {files_read} files, {len(parsed.nodes)} items")

    ought_entries = load_ought_entries(config.ought_dir)
    acceptance = load_acceptance(config.acceptance_path)
    structure_map = load_structure_map(config.structure_path)
    # Save the layer guesses as "proposed" entries for a person to approve. Approved ones stay.
    if update_layer_proposals(
        config.repo_root, config.structure_path, whole.nodes.values(), whole.edges, structure_map
    ):
        structure_map = load_structure_map(config.structure_path)
    harness = load_harness_profile(config.harness_path)

    design_version = next(
        (e.design_version for e in ought_entries.values() if e.design_version),
        config.design_version,
    )

    commands = load_test_commands(config.review_dir / "tests.yaml")
    if run_tests:
        progress("Running the project's tests")
    test_result = discover_and_run_tests(config.repo_root, commands) if run_tests else None
    coverage_items = test_result.coverage_items if test_result else []
    if test_result:
        failed = sum(not c.passed for c in coverage_items)
        progress(f"  {len(coverage_items) - failed} passed, {failed} failed")
    progress("Checking structure, layers, cycles and duplicates")

    cycles = [c for c in detect_cycles(whole) if c.src in graph.nodes or c.dst in graph.nodes]
    layer_violations, layer_reasons = check_structure(config.repo_root, whole, structure_map)
    layer_violations = [v for v in layer_violations if v.src in graph.nodes]
    duplicates, dup_reasons = check_near_duplicates(
        whole, threshold=config.duplicate_similarity_threshold
    )

    duplicates = [d for d in duplicates if d.src in graph.nodes or d.dst in graph.nodes]

    coverage_scores: dict[str, float] = {}
    for nid, node in graph.nodes.items():
        if node.kind == "function":
            cov = summarize_coverage(coverage_items, nid)
            if cov.acceptance_total > 0:
                coverage_scores[nid] = cov.acceptance_passing / cov.acceptance_total
            elif cov.developer_total > 0:
                coverage_scores[nid] = 0.5 * (cov.developer_passing / cov.developer_total)
            else:
                coverage_scores[nid] = 0.0

    metrics = compute_all_metrics(
        run_id=run_id,
        graph=graph,
        repo_root=config.repo_root,
        coverage_scores=coverage_scores,
    )

    is_summaries: dict[str, SummaryRecord] = {}
    ought_summaries = _ought_summaries(ought_entries)

    agent_runs = []
    with ReviewDatabase(config.index_db_path) as db:
        db.save_run(
            RunRecord(
                run_id=run_id,
                commit_sha=commit_sha,
                design_version=design_version,
                harness_version=harness.version,
                started_at=started_at,
                status="running",
                actions_run_url=_actions_run_url(),
            )
        )
        db.replace_nodes_and_edges(parsed.nodes, parsed.edges)
        config.scope_path.write_text(config.only, encoding="utf-8")
        db.replace_acceptance(acceptance)
        db.replace_coverage(coverage_items)
        db.save_metrics(metrics)

        db.save_edge_overlays(
            run_id,
            "cycles",
            [(c.src, c.dst, {"cycle_id": c.cycle_id}) for c in cycles],
        )
        db.save_edge_overlays(
            run_id,
            "layers",
            [
                (v.src, v.dst, {"clause_id": v.clause_id, "detail": v.detail})
                for v in layer_violations
            ],
        )
        db.save_edge_overlays(
            run_id,
            "duplicates",
            [(d.src, d.dst, {"similarity": d.similarity}) for d in duplicates],
        )

        if llm is not None:
            expected_model = llm.model_label(DEFAULT_MODELS["blind_summary"])
            style_mem = load_role_memory(config.agents_dir, "blind_summary")
            pending: list[tuple[Node, str, list[CleanCode]]] = []
            for nid in sorted(graph.nodes):
                node = graph.nodes[nid]
                files = _container_files(node, graph)
                if node.kind != "function" and not files:
                    continue  # nothing to describe, e.g. an empty package
                if _only_wraps_a_folder(node, graph):
                    continue
                if not _covers(config.only, node.path):
                    continue  # a package around the chosen part, which was not read in full
                version = config.prompt_version_is
                if files:
                    # A package's own hash does not cover its modules, so the code it was
                    # summarized from is part of the version.
                    covered = canonical_json([(f.path, f.text) for f in files])
                    digest = sha256_prefixed(covered).removeprefix("sha256:")
                    version = f"{config.prompt_version_container}-{digest[:12]}"
                cached = db.get_cached_summary(nid, node.content_hash, "is")
                if (
                    cached is not None
                    and cached.model == expected_model
                    and cached.prompt_version == version
                ):
                    is_summaries[nid] = cached
                else:
                    pending.append((node, version, files))

            def summarize(
                job: tuple[Node, str, list[CleanCode]],
            ) -> tuple[SummaryRecord, AgentRunRecord]:
                node, version, files = job
                return run_blind_summary(
                    run_id=run_id,
                    node=node,
                    llm=llm,
                    style_memory=style_mem,
                    prompt_version=version,
                    files=files,
                )

            workers = 1 if config.offline else config.summary_workers
            reused = len(is_summaries)
            if pending:
                progress(
                    f"Blind summary agent: {len(pending)} to write"
                    + (f", {reused} unchanged and reused" if reused else "")
                )
            elif reused:
                progress(f"Blind summary agent: nothing changed, {reused} summaries reused")
            report = _counter(progress, "  summaries", len(pending))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for summary, ar in pool.map(summarize, pending):
                    is_summaries[summary.node_id] = summary
                    agent_runs.append(ar)
                    # Saved one by one, so stopping or an error does not lose paid-for summaries.
                    db.save_summaries([summary])
                    report()

            # The design enters only here, after every summary is written. A verdict is reused
            # until the summary, the design, the prompt or the model changes.
            drift_model = llm.model_label(DEFAULT_MODELS["drift_check"])
            verdicts: dict[str, tuple[bool, str]] = {}
            unchecked: list[tuple[str, str]] = []
            for nid, summary in is_summaries.items():
                if nid not in ought_entries:
                    continue
                key = sha256_prefixed(
                    canonical_json(
                        [
                            summary.text,
                            ought_entries[nid].text,
                            config.prompt_version_drift,
                            drift_model,
                        ]
                    )
                )
                known = db.get_drift_check(nid, key)
                if known is None:
                    unchecked.append((nid, key))
                else:
                    verdicts[nid] = known

            def compare(job: tuple[str, str]) -> tuple[DriftVerdict, AgentRunRecord]:
                nid, _ = job
                return run_drift_check(
                    run_id=run_id,
                    node_id=nid,
                    is_text=is_summaries[nid].text,
                    ought_text=ought_entries[nid].text,
                    llm=llm,
                )

            if unchecked:
                progress(f"Drift check agent: comparing {len(unchecked)} summaries with designs")
            report = _counter(progress, "  compared", len(unchecked))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for (nid, key), (verdict, ar) in zip(
                    unchecked, pool.map(compare, unchecked), strict=True
                ):
                    report()
                    verdicts[nid] = (verdict.diverges, verdict.detail)
                    db.save_drift_check(nid, key, verdict.diverges, verdict.detail)
                    agent_runs.append(ar)

            updated: list[SummaryRecord] = []
            for nid, summary in is_summaries.items():
                diverges, detail = verdicts.get(nid, (None, ""))
                current = replace(summary, diverges=diverges, divergence_detail=detail)
                if current != summary:
                    updated.append(current)
                is_summaries[nid] = current
            if updated:
                db.save_summaries(updated)
            for ar in agent_runs:
                db.save_agent_run(ar)

        progress("Working out review states and saving the results")
        states = compute_review_states(
            run_id=run_id,
            graph=graph,
            is_summaries=is_summaries,
            ought_summaries=ought_summaries,
            acceptance=acceptance,
            coverage=coverage_items,
            layer_violation_nodes=layer_reasons,
            duplicate_nodes=dup_reasons,
        )
        db.save_review_states(states)
        db.save_run(
            RunRecord(
                run_id=run_id,
                commit_sha=commit_sha,
                design_version=design_version,
                harness_version=harness.version,
                started_at=started_at,
                status="completed",
                actions_run_url=_actions_run_url(),
            )
        )

    counts: dict[str, int] = {}
    for st in states:
        counts[st.state] = counts.get(st.state, 0) + 1

    return AnalysisSummary(
        run_id=run_id,
        commit_sha=commit_sha,
        node_count=len(parsed.nodes),
        edge_count=len(parsed.edges),
        state_counts=dict(sorted(counts.items())),
        cycles_count=len(cycles),
        layer_violations_count=len(layer_violations),
        duplicates_count=len(duplicates),
        skipped_files=tuple(f for f in project.skipped if _covers(config.only, f)),
    )


class UnsupportedLanguageError(RuntimeError):
    """The requested step does not work for this language yet."""


class NothingToAnalyseError(ValueError):
    """The project, or the chosen part of it, has no Python code."""


class ReviewConflictError(RuntimeError):
    """The code changed since the reviewer looked at it, so the review cannot be recorded."""


def record_feedback(
    config: EngineConfig,
    node_id: str,
    kind: FeedbackKind,
    text: str = "",
    reviewer: str = "human",
    expected_hash: str | None = None,
) -> FeedbackEntry:
    """Save a human's accept, contest or comment on node_id at its current content hash.

    Accepting clears a contest; contesting withdraws acceptance. Comments change no state.
    `expected_hash` is the version the reviewer saw: a mismatch is refused.
    """
    text = text.strip()
    if kind != "accept" and not text:
        raise ValueError("A contest needs a reason." if kind == "contest" else "Comment is empty.")
    parsed = _parse(config)
    target = next((n for n in parsed.nodes if n.node_id == node_id), None)
    if target is None:
        raise KeyError(f"Node not found: {node_id}")
    if expected_hash is not None and expected_hash != target.content_hash:
        raise ReviewConflictError("This code changed after it was analysed. Run analyse again.")

    entry = FeedbackEntry(
        node_id=node_id,
        kind=kind,
        author=reviewer,
        created_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        content_hash=target.content_hash,
        text=text,
    )
    if kind != "comment":
        records = load_acceptance(config.acceptance_path)
        contested = kind == "contest"
        records[node_id] = AcceptanceRecord(
            node_id=node_id,
            accepted_hash="" if contested else target.content_hash,
            reviewer=reviewer,
            accepted_at=entry.created_at,
            contested=contested,
            contested_reason=text if contested else "",
        )
        save_acceptance(config.acceptance_path, records)
    append_feedback(config.feedback_path, entry)
    return entry


def accept_node(
    config: EngineConfig,
    node_id: str,
    reviewer: str = "human",
) -> AcceptanceRecord:
    """Record human acceptance for node_id keyed to its current content hash."""
    record_feedback(config, node_id, "accept", reviewer=reviewer)
    return load_acceptance(config.acceptance_path)[node_id]


def ensure_analysis_is_current(config: EngineConfig) -> None:
    """Raise ReviewConflictError if any code changed since the latest analysis."""
    parsed = _limit_to(_parse(config), _analysed_part(config))
    with ReviewDatabase(config.index_db_path) as db:
        analysed = {n.node_id: n.content_hash for n in db.get_graph("root")[0]}
    if analysed != {n.node_id: n.content_hash for n in parsed.nodes}:
        raise ReviewConflictError("The code changed since the last analysis. Run analyse again.")


def _counter(progress: Callable[[str], None], label: str, total: int) -> Callable[[], None]:
    """Report "label: done of total" about ten times over a long job, and always at the end."""
    done = 0
    step = max(1, total // 10)

    def tick() -> None:
        nonlocal done
        done += 1
        if done == total or done % step == 0:
            progress(f"{label}: {done} of {total}")

    return tick


@dataclass(frozen=True)
class LayerMapResult:
    view: LayerView
    approved_now: list[str]
    proposals_changed: bool
    states_refreshed: bool


def update_layer_map(
    config: EngineConfig,
    approve: list[str] | None = None,
    approve_all: bool = False,
    approver: str = "human",
) -> LayerMapResult:
    """Refresh the proposed layers in structure.yaml, approve some, and report. No AI calls."""
    project = _parse(config)
    whole = build_graph(project.nodes, project.edges)
    structure = load_structure_map(config.structure_path)
    changed = update_layer_proposals(
        config.repo_root, config.structure_path, whole.nodes.values(), whole.edges, structure
    )
    approved: list[str] = []
    if approve or approve_all:
        structure = load_structure_map(config.structure_path)
        approved = approve_layers(
            config.structure_path, structure, None if approve_all else approve, approver
        )
    structure = load_structure_map(config.structure_path)
    view = resolve_layers(config.repo_root, whole.nodes.values(), whole.edges, structure)
    # Approving can turn a layer-rule break into a finding, so update the states if they exist.
    refreshed = False
    if approved and config.index_db_path.exists():
        try:
            ensure_analysis_is_current(config)
        except ReviewConflictError:
            pass
        else:
            refresh_review_states(config)
            refreshed = True
    return LayerMapResult(view, approved, changed, refreshed)


def refresh_review_states(config: EngineConfig) -> None:
    """Recompute states for the latest run after feedback, with no tests and no model calls."""
    project = _parse(config)
    whole = build_graph(project.nodes, project.edges)
    parsed = _limit_to(project, _analysed_part(config))
    graph = build_graph(parsed.nodes, parsed.edges)
    acceptance = load_acceptance(config.acceptance_path)
    _, layer_reasons = check_structure(
        config.repo_root, whole, load_structure_map(config.structure_path)
    )
    _, dup_reasons = check_near_duplicates(whole, threshold=config.duplicate_similarity_threshold)
    ought_summaries = _ought_summaries(load_ought_entries(config.ought_dir))
    with ReviewDatabase(config.index_db_path) as db:
        run = db.get_latest_run()
        if run is None:
            return
        cached = {
            nid: db.get_cached_summary(nid, n.content_hash, "is") for nid, n in graph.nodes.items()
        }
        db.replace_acceptance(acceptance)
        db.save_review_states(
            compute_review_states(
                run_id=run.run_id,
                graph=graph,
                is_summaries={nid: s for nid, s in cached.items() if s is not None},
                ought_summaries=ought_summaries,
                acceptance=acceptance,
                coverage=db.get_coverage(),
                layer_violation_nodes=layer_reasons,
                duplicate_nodes=dup_reasons,
            )
        )


def run_task_loop(
    config: EngineConfig,
    node_id: str,
    objective: str,
    thread_id: str | None = None,
    progress: Callable[[str], None] = lambda _: None,
    learn: bool = True,
    restart: bool = False,
) -> LoopResult:
    """Run one slice of the QA -> developer -> manager verify loop and persist traces."""
    parsed = parse_repository(config.repo_root, excluded_dirs=config.excluded_dirs)
    graph = build_graph(parsed.nodes, parsed.edges)
    target = graph.nodes.get(node_id)
    if target is not None and target.lang != "python":
        raise UnsupportedLanguageError(
            f"The agent loop can only change Python code, and {node_id} is {target.lang}."
        )
    ought_entries = load_ought_entries(config.ought_dir)
    structure_map = load_structure_map(config.structure_path)

    with ReviewDatabase(config.index_db_path) as db:
        run = db.get_latest_run()
        run_id = run.run_id if run else "r_loop"

        ought = ought_entries.get(node_id)
        design = DesignDoc(
            version=ought.design_version if ought else config.design_version,
            text=ought.text if ought else f"Design specification for {node_id}",
        )
        policy = Policy(
            version="p1",
            text=(
                "Acceptance tests are read-only. Never violate structure.yaml layer rules.\n"
                + load_policy(config.policy_path)
            ).strip(),
        )
        task = TaskSpec(objective=objective, node_id=node_id)

        utility_lines = [
            f"- {n.node_id}: {n.signature}"
            for n in sorted(graph.nodes.values(), key=lambda x: x.node_id)
            if n.kind == "function"
        ]

        hashes = {n.node_id: n.content_hash for n in graph.nodes.values()}
        run_ids = db.get_run_ids()
        memories = {
            role: refresh(
                parse_role_memory(
                    role,
                    load_role_memory(config.agents_dir, role),
                    load_memory_archive(config.agents_dir, role),
                ),
                hashes,
                run_ids,
            )
            for role in MEMORY_ROLES
        }

        llm = make_llm_client(config.provider, config.offline)
        result = run_delegation_loop(
            run_id=run_id,
            thread_id=thread_id or f"thread_{node_id}",
            repo_root=config.repo_root,
            loop_db_path=config.loop_db_path,
            graph=graph,
            structure_map=structure_map,
            design=design,
            policy=policy,
            task=task,
            llm=llm,
            qa_memory=memories["qa"].for_prompt(),
            dev_memory=memories["developer"].for_prompt(),
            manager_memory=memories["manager"].for_prompt(),
            utility_index_text="\n".join(utility_lines),
            max_retries=config.max_developer_retries,
            excluded_dirs=config.excluded_dirs,
            progress=progress,
            restart=restart,
        )
        for ar in result.agent_runs:
            db.save_agent_run(ar)

        # Memory changes only after the loop, so no agent's prompt changes mid-task. Fake offline
        # replies teach nothing.
        if learn and not config.offline:
            learned = learn_from_loop(
                result=result,
                memories={r: mark_used(m, node_id, run_id) for r, m in memories.items()},
                design=design,
                policy=policy,
                node_id=node_id,
                llm=llm,
                progress=progress,
            )
            for ar in learned.agent_runs:
                db.save_agent_run(ar)
            for role, memory in learned.memories.items():
                if memory.archived:  # written first, so a crash can never lose a lesson
                    old = load_memory_archive(config.agents_dir, role)
                    text = render_archive_md(memory, old, run_id)
                    save_memory_archive(config.agents_dir, role, text)
                    for entry, why in memory.archived:
                        progress(f"  {role}: archived “{entry.title}” ({why})")
                save_role_memory(config.agents_dir, role, render_role_memory_md(memory))
            result.lessons = [asdict(d) for d in learned.decisions]
        return result


def run_design_workflow(
    config: EngineConfig,
    name: str,
    idea: str,
    reviewer: str,
    ask: Callable[[str], str | None],
    say: Callable[[str], None],
    progress: Callable[[str], None] = lambda _: None,
    repo_arg: str = ".",
) -> DesignSession:
    """Run or continue a product design conversation. It never changes source code."""
    parsed = parse_repository(config.repo_root, excluded_dirs=config.excluded_dirs)
    llm = make_llm_client(config.provider, config.offline)
    with ReviewDatabase(config.index_db_path) as db:
        run = db.get_latest_run()
        workflow = DesignWorkflow(
            repo_root=config.repo_root,
            repo_arg=repo_arg,
            provider=config.provider,
            design_dir=config.design_dir,
            ought_dir=config.ought_dir,
            name=name,
            graph=build_graph(parsed.nodes, parsed.edges),
            structure=load_structure_map(config.structure_path),
            policy=load_policy(config.policy_path),
            run_id=run.run_id if run else "r_design",
            reviewer=reviewer,
            llm=llm,
            ask=ask,
            say=say,
            progress=progress,
        )
        try:
            return workflow.run(idea)
        finally:
            for record in workflow.agent_runs:
                db.save_agent_run(record)
