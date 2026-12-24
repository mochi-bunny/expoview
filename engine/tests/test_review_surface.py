"""Offline end-to-end verification tests covering all 7 milestones of The Review Surface."""

from __future__ import annotations

import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine" / "src"))

from revsurf.agents.guards import PathGuard  # noqa: E402
from revsurf.agents.llm import FakeLLMClient  # noqa: E402
from revsurf.agents.memory import (  # noqa: E402
    MemoryCandidate,
    accept_and_merge_entries,
    render_role_memory_md,
)
from revsurf.agents.prompts.builder import (  # noqa: E402
    DesignDoc,
    Policy,
    TaskSpec,
    blind_summary_prompt,
    qa_prompt,
)
from revsurf.agents.roles.blind_summary import detect_divergence  # noqa: E402
from revsurf.config import EngineConfig  # noqa: E402
from revsurf.export.static import export_static_site_data  # noqa: E402
from revsurf.pipeline import analyse_repository, run_task_loop  # noqa: E402
from revsurf.store.db import ReviewDatabase  # noqa: E402

DEMO_REPO = ROOT / "demo-repo"


class TestReviewSurface(unittest.TestCase):
    def test_blinding_enforced_by_types(self) -> None:
        blind_params = set(inspect.signature(blind_summary_prompt).parameters)
        self.assertNotIn("design", blind_params)
        self.assertNotIn("design_doc", blind_params)
        self.assertNotIn("structure_map", blind_params)
        self.assertNotIn("ought", blind_params)

        qa_params = set(inspect.signature(qa_prompt).parameters)
        self.assertNotIn("source", qa_params)
        self.assertNotIn("node_source", qa_params)
        self.assertNotIn("code", qa_params)

    def test_prompt_cache_prefix_hit_on_second_spawn(self) -> None:
        llm = FakeLLMClient()
        p1 = blind_summary_prompt("def a(): return 1")
        p2 = blind_summary_prompt("def b(): return 2")
        self.assertEqual(p1.prefix_hash, p2.prefix_hash)

        r1 = llm.complete(p1)
        r2 = llm.complete(p2)
        self.assertGreater(r1.cache_creation_tokens, 0)
        self.assertEqual(r1.cache_read_tokens, 0)
        self.assertGreater(r2.cache_read_tokens, 0)
        self.assertEqual(r2.cache_creation_tokens, 0)

    def test_path_guard_blocks_acceptance_test_writes(self) -> None:
        guard = PathGuard(repo_root=DEMO_REPO, writable_prefixes=("billing",))
        ok_billing, _ = guard.can_write("billing/retry.py")
        ok_acc, reason_acc = guard.can_write("tests/acceptance/test_billing_acceptance.py")
        ok_escape, _ = guard.can_write("../secrets.env")
        self.assertTrue(ok_billing)
        self.assertFalse(ok_acc)
        self.assertIn("P-READONLY", reason_acc)
        self.assertFalse(ok_escape)

    def test_divergence_detector_catches_row_two(self) -> None:
        is_txt = "Retries up to 5 times with a fixed 2-second delay and swallows the final exception by returning None."
        ought_txt = "Retries 3× with exponential backoff and re-raises on final failure."
        diverges, detail = detect_divergence(is_txt, ought_txt)
        self.assertTrue(diverges)
        self.assertIn("error handling", detail)
        self.assertIn("backoff", detail)
        self.assertIn("retry count", detail)

    def test_role_memory_verification_and_design_conflict(self) -> None:
        from revsurf.model.types import AgentRunRecord, ToolCallRecord

        trace = AgentRunRecord(
            agent_run_id="ar_0099",
            run_id="r_test",
            role="developer",
            model="claude-sonnet-5-6",
            prefix_hash="sha256:abc",
            input_tokens=10,
            cache_creation_tokens=0,
            cache_read_tokens=5,
            cost=0.001,
            tool_calls=(
                ToolCallRecord(
                    agent_run_id="ar_0099",
                    seq=1,
                    tool="run_tests",
                    args={"test_id": "test_fee_rounding"},
                    result_ref="test_fee_rounding:failed",
                ),
            ),
        )
        valid = MemoryCandidate(
            role="developer",
            title="Money is Decimal, never float",
            pattern="Always use Decimal in billing and ledger modules.",
            applies_to="billing.*, ledger.*",
            source="assumption_wrong",
            evidence_ref="test_fee_rounding",
        )
        conflict = MemoryCandidate(
            role="developer",
            title="Skip re-raising on final retry",
            pattern="Swallow errors in retry loop.",
            applies_to="billing.retry.*",
            source="assumption_wrong",
            evidence_ref="test_fee_rounding",
            contradicts_design=True,
        )
        entries, decisions = accept_and_merge_entries([], [valid, conflict], trace, "r_test")
        self.assertEqual(len(entries), 1)
        self.assertEqual(decisions[0][1], "accepted")
        self.assertIn("escalated", decisions[1][1])
        rendered = render_role_memory_md("developer", entries)
        self.assertIn("M-001 · Money is Decimal, never float", rendered)

    def test_demo_repo_seeded_findings_and_export(self) -> None:
        cfg = EngineConfig(repo_root=DEMO_REPO, offline=True)
        summary = analyse_repository(cfg, run_ai_summaries=True, run_tests=True)
        self.assertGreaterEqual(summary.cycles_count, 2)
        self.assertEqual(summary.layer_violations_count, 1)
        self.assertEqual(summary.duplicates_count, 1)

        with ReviewDatabase(cfg.index_db_path) as db:
            states = db.get_review_states(summary.run_id)
            self.assertEqual(states["billing.retry:with_backoff"].state, "needs_correction")
            reasons_retry = {r.kind for r in states["billing.retry:with_backoff"].reasons}
            self.assertIn("diverges", reasons_retry)
            self.assertIn("acceptance_failing", reasons_retry)
            self.assertEqual(states["ledger.reconcile"].state, "needs_correction")
            reasons_rec = {r.kind for r in states["ledger.reconcile"].reasons}
            self.assertIn("layer_violation", reasons_rec)
            self.assertEqual(states["ledger.post:post_entry"].state, "unverified")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "data"
            export_static_site_data(cfg, out_dir)
            self.assertTrue((out_dir / "runs" / "latest.json").exists())
            self.assertTrue((out_dir / "graph" / "root.json").exists())
            self.assertTrue((out_dir / "overlays" / "index.json").exists())
            node_json = json.loads(
                (out_dir / "nodes" / "billing.retry__with_backoff.json").read_text()
            )
            self.assertEqual(node_json["state"], "needs_correction")
            self.assertIsNotNone(node_json["is"])
            self.assertIsNotNone(node_json["ought"])

    def test_loop_runs_and_resumes_from_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = EngineConfig(repo_root=DEMO_REPO, offline=True)
            loop_db = Path(tmp) / "loop.db"
            # Run once
            from revsurf.agents.loop import run_delegation_loop
            from revsurf.agents.llm import FakeLLMClient as _Fake
            from revsurf.graph.build import build_graph
            from revsurf.parse.walker import parse_repository
            from revsurf.store.repo_files import load_structure_map

            parsed = parse_repository(DEMO_REPO, excluded_dirs=cfg.excluded_dirs)
            graph = build_graph(parsed.nodes, parsed.edges)
            smap = load_structure_map(cfg.structure_path)
            r1 = run_delegation_loop(
                run_id="r_ckpt",
                thread_id="t_resume",
                repo_root=DEMO_REPO,
                loop_db_path=loop_db,
                graph=graph,
                structure_map=smap,
                design=DesignDoc("v7", "Retries 3x with exponential backoff."),
                policy=Policy("p1", "Acceptance tests are read-only."),
                task=TaskSpec("Verify retry", "billing.retry:with_backoff"),
                llm=_Fake(),
            )
            self.assertEqual(r1.completed_steps, ["qa", "develop", "verify"])
            self.assertEqual(len(r1.agent_runs), 3)

            # Resume same thread: skips already completed steps!
            r2 = run_delegation_loop(
                run_id="r_ckpt",
                thread_id="t_resume",
                repo_root=DEMO_REPO,
                loop_db_path=loop_db,
                graph=graph,
                structure_map=smap,
                design=DesignDoc("v7", "Retries 3x with exponential backoff."),
                policy=Policy("p1", "Acceptance tests are read-only."),
                task=TaskSpec("Verify retry", "billing.retry:with_backoff"),
                llm=_Fake(),
            )
            self.assertEqual(r2.completed_steps, ["qa", "develop", "verify"])
            self.assertEqual(len(r2.agent_runs), 0)


if __name__ == "__main__":
    unittest.main()
