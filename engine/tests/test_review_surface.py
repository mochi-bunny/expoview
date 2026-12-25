"""Offline end-to-end verification tests covering all 7 milestones of The Review Surface."""

from __future__ import annotations

import inspect
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine" / "src"))

from revsurf.agents.guards import PathGuard  # noqa: E402
from revsurf.agents.llm import (  # noqa: E402
    BuiltPrompt,
    ClaudeCodeLLMClient,
    GeminiLLMClient,
    FakeLLMClient,
    LLMError,
    LLMResponse,
    make_llm_client,
)
from revsurf.agents.memory import (  # noqa: E402
    MemoryCandidate,
    accept_and_merge_entries,
    render_role_memory_md,
)
from revsurf.agents.prompts.builder import (  # noqa: E402
    DesignDoc,
    Policy,
    TaskSpec,
    blind_container_prompt,
    blind_summary_prompt,
    qa_prompt,
)
from revsurf.agents.roles.blind_summary import detect_divergence  # noqa: E402
from revsurf.config import (  # noqa: E402
    DEFAULT_MODELS,
    GEMINI_PRICING_PER_MTOK,
    EngineConfig,
)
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
        self.assertNotIn("task", qa_params)
        self.assertNotIn("objective", qa_params)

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

    def test_missing_key_is_an_error_not_a_silent_fake(self) -> None:
        for provider, name in (("anthropic", "ANTHROPIC_API_KEY"), ("gemini", "GEMINI_API_KEY")):
            with mock.patch.dict("os.environ", {name: ""}), self.assertRaises(LLMError):
                make_llm_client(provider)

    def test_claude_code_call_is_isolated(self) -> None:
        done = mock.Mock(returncode=0, stdout='{"result": "Adds one.", "usage": {}}', stderr="")
        seen: dict[str, object] = {}

        def fake_run(cmd: list[str], **kwargs: object) -> mock.Mock:
            seen.update(kwargs, cmd=cmd, files=list(Path(str(kwargs["cwd"])).iterdir()))
            return done

        client = ClaudeCodeLLMClient(executable="claude")
        with (
            mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "x"}),
            mock.patch("revsurf.agents.llm.subprocess.run", fake_run),
        ):
            resp = client.complete(blind_summary_prompt("def a(x): return x + 1"))
        cmd = seen["cmd"]
        assert isinstance(cmd, list)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        for flag in ("--safe-mode", "--restricted", "--strict-mcp-config"):
            self.assertIn(flag, cmd)
        self.assertEqual(seen["files"], [])
        self.assertNotIn("ANTHROPIC_API_KEY", seen["env"])  # type: ignore[arg-type]
        self.assertTrue(resp.model.startswith("claude-code:"))

    def _gemini(self, *replies: tuple[int, dict[str, object]]) -> tuple[GeminiLLMClient, mock.Mock]:
        client = GeminiLLMClient(api_key="secret-key")
        post = mock.Mock(
            side_effect=[
                mock.Mock(status_code=code, json=mock.Mock(return_value=body))
                for code, body in replies
            ]
        )
        client._client = mock.Mock(post=post)
        return client, post

    def test_gemini_sends_only_the_prompt_and_reads_the_answer(self) -> None:
        reply = {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": "hidden", "thought": True}, {"text": "Adds one."}]
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 1000,
                "cachedContentTokenCount": 400,
                "candidatesTokenCount": 10,
                "thoughtsTokenCount": 90,
            },
        }
        client, post = self._gemini((200, reply))
        prompt = blind_summary_prompt("def a(x): return x + 1")
        resp = client.complete(prompt)
        self.assertEqual(resp.text, "Adds one.")
        self.assertEqual(resp.model, client.model_label(prompt.model))
        self.assertEqual((resp.input_tokens, resp.cache_read_tokens), (600, 400))
        self.assertAlmostEqual(resp.cost, (600 * 0.30 + 400 * 0.03 + 100 * 2.50) / 1e6, places=6)
        self.assertNotIn("secret-key", post.call_args.args[0])
        body = post.call_args.kwargs["json"]
        self.assertEqual(set(body), {"systemInstruction", "contents", "generationConfig"})
        self.assertEqual(body["contents"][0]["parts"], [{"text": prompt.task_text}])

    def test_gemini_retries_rate_limits_and_rejects_incomplete_answers(self) -> None:
        prompt = blind_summary_prompt("def a(): return 1")
        ok = {"candidates": [{"content": {"parts": [{"text": "A."}]}, "finishReason": "STOP"}]}
        limited = {"error": {"message": "slow down", "details": [{"retryDelay": "17s"}]}}
        client, _ = self._gemini((429, limited), (200, ok))
        with mock.patch("revsurf.agents.llm.time.sleep") as sleep:
            self.assertEqual(client.complete(prompt).text, "A.")
        sleep.assert_called_once_with(18.0)

        cut = {"candidates": [{"content": {"parts": [{"text": "A"}]}, "finishReason": "MAX_TOKENS"}]}
        blocked = {"promptFeedback": {"blockReason": "SAFETY"}}
        for code, body in ((200, cut), (200, blocked), (400, {"error": {"message": "bad key"}})):
            client, post = self._gemini((code, body))
            with self.assertRaises(LLMError) as caught:
                client.complete(prompt)
            self.assertNotIn("secret-key", str(caught.exception))
            self.assertEqual(post.call_count, 1)

    def test_gemini_covers_every_role(self) -> None:
        client = GeminiLLMClient(api_key="k")
        for model in DEFAULT_MODELS.values():
            self.assertIn(client.model_label(model), GEMINI_PRICING_PER_MTOK)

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

    def test_divergence_ignores_word_endings_in_pseudocode(self) -> None:
        is_txt = (
            "Computes a fee as amount times rate, capped at 500 and rounded.\n\n"
            "IF amount < 0\n  RAISE ValueError\nRETURN round_currency(raw_fee)"
        )
        ought_txt = (
            "Computes transaction fees using Decimal arithmetic, caps fees at 500.00, "
            "and rounds to 2 decimal places using HALF_UP rounding."
        )
        self.assertEqual(detect_divergence(is_txt, ought_txt), (False, ""))
        self.assertTrue(detect_divergence("Sends a welcome email to each new user.", ought_txt)[0])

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

    def test_hidden_material_never_reaches_blind_agents(self) -> None:
        """Plant a unique phrase in each hidden source and inspect every prompt actually sent."""
        nid = "billing.retry:with_backoff"
        prompts: list[BuiltPrompt] = []
        real_complete = FakeLLMClient.complete

        def spy(client: FakeLLMClient, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
            prompts.append(prompt)
            return real_complete(client, prompt, max_tokens)

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(
                DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__")
            )

            def plant(rel: str, old: str, new: str) -> None:
                text = (repo / rel).read_text(encoding="utf-8")
                self.assertIn(old, text)
                (repo / rel).write_text(text.replace(old, new, 1), encoding="utf-8")

            plant("billing/retry.py", '"""Retry a callable.', '"""CANARY_DOCSTRING')
            plant("billing/retry.py", "# noqa: BLE001", "# CANARY_COMMENT")
            plant("billing/retry.py", "last_error", "canary_code = 1\n    last_error")
            plant(".review/ought/billing.md", "Retries 3×", "CANARY_DESIGN Retries 3×")
            dev_test = "tests/developer/test_billing_developer.py"
            plant(dev_test, "def test_", "CANARY_DEVTEST = 1\n\n\ndef test_")

            cfg = EngineConfig(repo_root=repo, offline=True)
            with mock.patch.object(FakeLLMClient, "complete", spy):
                analyse_repository(cfg)
                run_task_loop(cfg, node_id=nid, objective="CANARY_OBJECTIVE")

        def sent_to(role: str) -> str:
            return "\n".join(
                "\n".join([*(b.text for b in p.system_blocks), p.task_text])
                for p in prompts
                if p.role == role
            )

        summary, qa = sent_to("blind_summary"), sent_to("qa")
        # Positive controls: each agent does get its own source of truth.
        self.assertIn("canary_code", summary)
        self.assertIn("CANARY_DESIGN", qa)
        for hidden in ("DESIGN", "DOCSTRING", "COMMENT", "DEVTEST", "OBJECTIVE"):
            self.assertNotIn(f"CANARY_{hidden}", summary)
        self.assertNotIn("canary_code", qa)
        for hidden in ("DOCSTRING", "COMMENT", "DEVTEST", "OBJECTIVE"):
            self.assertNotIn(f"CANARY_{hidden}", qa)

    def test_containers_get_summaries_and_graphs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(
                DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__")
            )
            (repo / "billing" / "account.py").write_text(
                "class Account:\n    def close(self) -> None:\n        return None\n",
                encoding="utf-8",
            )
            cfg = EngineConfig(repo_root=repo, offline=True)
            out = Path(tmp) / "data"

            def summaries() -> dict[str, dict[str, str]]:
                analyse_repository(cfg, run_tests=False)
                export_static_site_data(cfg, out)
                index = json.loads((out / "nodes" / "index.json").read_text())
                return {
                    nid: json.loads((out / rel).read_text())["is"] for nid, rel in index.items()
                }

            first = summaries()
            self.assertEqual([nid for nid, summary in first.items() if summary is None], [])

            # Each container has a graph that flags its direct neighbours as external.
            graph = json.loads((out / "graph" / "billing.retry.json").read_text())
            external = {n["id"]: n["external"] for n in graph["nodes"]}
            self.assertFalse(external["billing.retry:with_backoff"])
            self.assertTrue(external["ledger.reconcile:reconcile"])
            self.assertTrue((out / "graph" / "billing.account__Account.json").exists())

            # Changing a module refreshes it and its package, and nothing unrelated.
            fees = repo / "billing" / "fees.py"
            fees.write_text(fees.read_text() + "\n\nEXTRA = 1\n", encoding="utf-8")
            second = summaries()
            version = "prompt_version"
            changed = {nid for nid in first if first[nid][version] != second[nid][version]}
            self.assertEqual(changed, {"billing", "billing.fees"})

    def test_very_large_containers_are_reduced_to_an_outline(self) -> None:
        source = "def f(x):\n    return SECRET_BODY + x\n"
        small = blind_container_prompt("module", "m", [("m.py", source)])
        large = blind_container_prompt("module", "m", [("m.py", source + "Y = 1\n" * 20_000)])
        self.assertIn("SECRET_BODY", small.task_text)
        self.assertNotIn("SECRET_BODY", large.task_text)
        self.assertIn("def f(x):", large.task_text)

    def test_feedback_is_saved_and_updates_states(self) -> None:
        from fastapi.testclient import TestClient

        from revsurf.export.server import create_app

        nid = "billing.fees:compute_fee"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(
                DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__")
            )
            cfg = EngineConfig(repo_root=repo, offline=True)
            run_id = analyse_repository(cfg).run_id
            app = create_app(repo, reviewer="Ana")
            web = TestClient(
                app, base_url="http://localhost", headers={"x-review-surface": "1"}
            )
            seen = web.get(f"/nodes/{nid}").json()["content_hash"]

            def states() -> dict[str, str]:
                graph = web.get("/data/graph/root.json").json()
                return {n["id"]: n["state"] for n in graph["nodes"]}

            before = states()
            self.assertEqual(before[nid], "created")
            with mock.patch.object(
                FakeLLMClient, "complete", side_effect=AssertionError("unexpected model call")
            ):
                accepted = web.post(f"/nodes/{nid}/accept", json={"hash": seen}).json()
                self.assertEqual(accepted["state"], "accepted")
                note = web.post(f"/nodes/{nid}/comments", json={"hash": seen, "text": "Why 500?"})
                self.assertEqual(note.json()["state"], "accepted")
                contested = web.post(
                    f"/nodes/{nid}/contest", json={"hash": seen, "reason": "Cap is wrong"}
                ).json()
            self.assertEqual(contested["state"], "contested")
            self.assertEqual(
                [(f["kind"], f["author"], f["text"]) for f in contested["feedback"]],
                [("accept", "Ana", ""), ("comment", "Ana", "Why 500?"),
                 ("contest", "Ana", "Cap is wrong")],
            )
            # Contesting changes this item only, and keeps the run and its AI call log.
            after = states()
            self.assertEqual({k for k in before if before[k] != after[k]}, {nid})
            self.assertEqual(web.get("/runs/latest").json()["run_id"], run_id)
            self.assertTrue(web.get(f"/runs/{run_id}/agents").json())
            # A later analysis reads the same files and agrees.
            analyse_repository(cfg)
            self.assertEqual(states(), after)

            # Refused: no reason, another site, a spoofed host, and outdated code.
            url = f"/nodes/{nid}/contest"
            self.assertEqual(web.post(url, json={"hash": seen, "reason": " "}).status_code, 422)
            outsider = TestClient(app, base_url="http://localhost")
            refused = outsider.post(url, json={"hash": seen, "reason": "x"})
            self.assertEqual(refused.status_code, 403)
            spoofed = web.get("/runs/latest", headers={"host": "evil.test"})
            self.assertEqual(spoofed.status_code, 403)
            fees = repo / "billing" / "fees.py"
            fees.write_text(fees.read_text() + "\nEXTRA = 1\n", encoding="utf-8")
            late = web.post(f"/nodes/{nid}/accept", json={"hash": seen})
            self.assertEqual(late.status_code, 409)
            self.assertEqual(len(json.loads(cfg.feedback_path.read_text())), 3)

    def test_design_edit_rechecks_drift_without_new_model_calls(self) -> None:
        nid = "billing.retry:with_backoff"
        original = "Retries 3× with exponential backoff and re-raises on final failure."
        matching = (
            "Retries up to 5 times with a fixed 2-second delay, "
            "then swallows the final exception and returns None."
        )
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(
                DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__")
            )
            cfg = EngineConfig(repo_root=repo, offline=True)
            ought = repo / ".review" / "ought" / "billing.md"
            source = ought.read_text(encoding="utf-8")
            self.assertIn(original, source)

            def drifts() -> bool:
                run_id = analyse_repository(cfg, run_tests=False).run_id
                with ReviewDatabase(cfg.index_db_path) as db:
                    reasons = db.get_review_states(run_id)[nid].reasons
                return "diverges" in {r.kind for r in reasons}

            self.assertTrue(drifts())
            with mock.patch.object(
                FakeLLMClient, "complete", side_effect=AssertionError("unexpected model call")
            ):
                ought.write_text(source.replace(original, matching), encoding="utf-8")
                self.assertFalse(drifts())
                ought.write_text(source, encoding="utf-8")
                self.assertTrue(drifts())

    def test_loop_runs_and_resumes_from_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = EngineConfig(repo_root=DEMO_REPO, offline=True)
            loop_db = Path(tmp) / "loop.db"
            # Run once
            from revsurf.agents.llm import FakeLLMClient as _Fake
            from revsurf.agents.loop import run_delegation_loop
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
