"""Offline end-to-end verification tests covering all 7 milestones of The Review Surface."""

from __future__ import annotations

import inspect
import itertools
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine" / "src"))

from revsurf.agents.guards import PathGuard  # noqa: E402
from revsurf.agents.learning import MEMORY_ROLES  # noqa: E402
from revsurf.agents.llm import (  # noqa: E402
    BuiltPrompt,
    ClaudeCodeLLMClient,
    FakeLLMClient,
    GeminiLLMClient,
    LLMError,
    LLMResponse,
    make_llm_client,
)
from revsurf.agents.loop import LoopResult  # noqa: E402
from revsurf.agents.memory import (  # noqa: E402
    Evidence,
    MemoryCandidate,
    RoleMemory,
    check_candidate,
    enforce_cap,
    mark_used,
    merge_entries,
    parse_role_memory,
    refresh,
    render_archive_md,
    render_role_memory_md,
)
from revsurf.agents.prompts.builder import (  # noqa: E402
    blind_container_prompt,
    blind_summary_prompt,
    drift_check_prompt,
    qa_prompt,
)
from revsurf.agents.roles.drift_check import parse_verdict, run_drift_check  # noqa: E402
from revsurf.agents.workspace import copy_project  # noqa: E402
from revsurf.config import (  # noqa: E402
    DEFAULT_MODELS,
    GEMINI_PRICING_PER_MTOK,
    EngineConfig,
)
from revsurf.export.static import export_static_site_data  # noqa: E402
from revsurf.parse import parse_repository  # noqa: E402
from revsurf.pipeline import analyse_repository, run_task_loop  # noqa: E402
from revsurf.store.db import ReviewDatabase  # noqa: E402

DEMO_REPO = ROOT / "demos" / "demo-repo"


class TestReviewSurface(unittest.TestCase):
    def test_blinding_enforced_by_types(self) -> None:
        blind_params = set(inspect.signature(blind_summary_prompt).parameters)
        self.assertNotIn("design", blind_params)
        self.assertNotIn("design_doc", blind_params)
        self.assertNotIn("structure_map", blind_params)
        self.assertNotIn("ought", blind_params)

        self.assertEqual(
            set(inspect.signature(drift_check_prompt).parameters),
            {"is_text", "ought_text", "model"},
        )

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

        content = {"parts": [{"text": "A"}]}
        cut = {"candidates": [{"content": content, "finishReason": "MAX_TOKENS"}]}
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

    def test_writes_a_summary_file_per_folder_and_keeps_handwritten_ones(self) -> None:
        from revsurf.export.markdown import MARKER, write_folder_summaries

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "SUMMARY.md"))
            (repo / "ledger" / "SUMMARY.md").write_text("My own notes", encoding="utf-8")
            cfg = EngineConfig(repo_root=repo, offline=True)
            analyse_repository(cfg)
            written, skipped = write_folder_summaries(cfg)
            self.assertEqual([p.parent.name for p in written], ["billing"])
            self.assertEqual([p.parent.name for p in skipped], ["ledger"])
            self.assertEqual((repo / "ledger" / "SUMMARY.md").read_text(), "My own notes")
            text = written[0].read_text(encoding="utf-8")
            self.assertTrue(text.startswith(MARKER))
            for expected in (
                "## retry.py", "### `with_backoff`", "Differs from the approved design"
            ):
                self.assertIn(expected, text)
            self.assertEqual(text.count("### `compute_fee`"), 1)
            write_folder_summaries(cfg)  # a second run may replace its own file, unchanged
            self.assertEqual(written[0].read_text(encoding="utf-8"), text)

    def test_path_guard_blocks_acceptance_test_writes(self) -> None:
        guard = PathGuard(repo_root=DEMO_REPO, writable_prefixes=("billing",))
        ok_billing, _ = guard.can_write("billing/retry.py")
        ok_acc, reason_acc = guard.can_write("tests/acceptance/test_billing_acceptance.py")
        ok_escape, _ = guard.can_write("../secrets.env")
        self.assertTrue(ok_billing)
        self.assertFalse(ok_acc)
        self.assertIn("P-READONLY", reason_acc)
        self.assertFalse(ok_escape)

    def test_drift_check_lists_each_difference(self) -> None:
        checks = [
            {"design": "21 days", "code": "14 days; fixed", "verdict": "differs"},
            {"design": "free on time", "code": "0 when on time", "verdict": "match"},
            {"design": "rounded", "code": "calls tidy()", "verdict": "unclear"},
            {"design": "at most 10", "code": "no maximum", "verdict": "differs"},
        ]
        verdict = parse_verdict("```json\n" + json.dumps({"checks": checks}) + "\n```")
        self.assertTrue(verdict.diverges)
        self.assertEqual(
            verdict.detail.split("; "),
            ["Design: 21 days → Code: 14 days, fixed", "Design: at most 10 → Code: no maximum"],
        )
        self.assertFalse(parse_verdict(json.dumps({"checks": checks[1:3]})).diverges)

    def test_unreadable_drift_answer_is_an_error_not_a_match(self) -> None:
        good = '{"checks": [{"design": "a", "code": "b", "verdict": "match"}]}'
        bad = ("looks fine", "{}", '{"checks": []}', '{"checks": [{"verdict": "ok"}]}', '{"checks"')
        reply = FakeLLMClient().complete(blind_summary_prompt("def a(): return 1"))
        for text in bad:
            with self.assertRaises(ValueError):
                parse_verdict(text)
            llm = mock.Mock()
            llm.complete.side_effect = [replace(reply, text=text), replace(reply, text=good)]
            self.assertFalse(run_drift_check("r", "n", "is", "ought", llm)[0].diverges)
            llm.complete.side_effect = [replace(reply, text=text)] * 2
            with self.assertRaises(LLMError):
                run_drift_check("r", "n", "is", "ought", llm)

    def test_unreadable_manager_reply_fails(self) -> None:
        from revsurf.agents.roles.manager import _parse_verdict

        fenced = '```json\n{"verdict": "pass", "clause_id": "P-1", "reason": "ok"}\n```'
        self.assertEqual(_parse_verdict(fenced).verdict, "pass")
        for text in ("Looks good to me", "", "{}", "[]", '{"verdict": "approved"}'):
            self.assertEqual(_parse_verdict(text).verdict, "fail")

    def test_agent_log_holds_only_real_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(
                DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__")
            )
            cfg = EngineConfig(repo_root=repo, offline=True)
            run_id = analyse_repository(cfg).run_id
            with ReviewDatabase(cfg.index_db_path) as db:
                analysed = {a.agent_run_id for a in db.get_agent_runs(run_id)}
            # The CLI runs `loop` in a new process, where the counter starts again.
            with (
                mock.patch("revsurf.agents.tracing._COUNTER", itertools.count(1)),
                mock.patch("revsurf.agents.tracing._PROCESS_START_MS", 9_999_999_999_999),
            ):
                run_task_loop(cfg, node_id="billing.retry:with_backoff", objective="Fix it")
            with ReviewDatabase(cfg.index_db_path) as db:
                runs = db.get_agent_runs(run_id)
            self.assertLessEqual(analysed, {a.agent_run_id for a in runs})
            developers = [a for a in runs if a.role == "developer"]
            self.assertTrue(developers)
            for ar in developers:
                self.assertEqual(ar.tool_calls, ())  # it has no tools
            self.assertTrue(all(ar.output for ar in runs))

    def test_path_guard_cannot_be_bypassed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            for folder in ("billing", "tests/acceptance", "tests/developer"):
                (root / folder).mkdir(parents=True)
            (root / "billing" / "link").symlink_to(root / "tests" / "acceptance")
            (root / "billing" / "out").symlink_to(tmp)
            guard = PathGuard(repo_root=root, writable_prefixes=("billing", "tests"))
            for path in ("billing/fees.py", "./billing/new/a.py", "tests/developer/test_a.py"):
                self.assertTrue(guard.can_write(path)[0], path)
            for path in (
                "billing/../tests/acceptance/test_a.py", "tests/acceptance/test_a.py",
                "tests/Acceptance/test_a.py", "billing/link/test_a.py", "billing/out/a.py",
                "/etc/hosts", "../a.py", "", ".review/ought/billing.md", "ledger/post.py",
            ):
                self.assertFalse(guard.can_write(path)[0], path)
            for path in ("../a.py", "/etc/hosts", "billing/out/a.py"):
                self.assertFalse(guard.can_read(path), path)

    def test_code_that_cannot_be_imported_fails_its_tests(self) -> None:
        from revsurf.checks.tests import discover_and_run_tests

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests" / "developer").mkdir(parents=True)
            (root / "m.py").write_text("def f(:\n")
            (root / "tests" / "developer" / "test_m.py").write_text(
                "from m import f\n\n\n# revsurf: node=m:f\ndef test_f():\n    f()\n"
            )
            result = discover_and_run_tests(root)
            self.assertFalse(result.ok)
            self.assertIn("SyntaxError", result.failures["test_m::test_f"])
            (root / "m.py").write_text(
                "import os\ndef f():\n    assert 'GEMINI_API_KEY' not in os.environ\n"
            )
            with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "secret"}):
                self.assertTrue(discover_and_run_tests(root).ok)

    def test_developer_agent_has_only_guarded_tools(self) -> None:
        from revsurf.agents.agent_sdk import build_options

        named = mock.Mock()
        named.name = "read_file"
        with mock.patch("claude_agent_sdk.create_sdk_mcp_server"):
            options = build_options(blind_summary_prompt("x = 1"), [named], "/tmp", use_login=True)
        self.assertEqual(options.tools, [])  # no shell or built-in file tools
        self.assertEqual(options.allowed_tools, ["mcp__project__read_file"])
        self.assertEqual(options.setting_sources, [])
        self.assertEqual(options.env["ANTHROPIC_API_KEY"], "")

    def test_loop_fixes_a_copy_and_leaves_the_project_alone(self) -> None:
        class Scripted(ClaudeCodeLLMClient):
            """Uses the Agent SDK path, with every model reply scripted."""

            def __init__(self) -> None:
                self.fake = FakeLLMClient()

            def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
                return self.fake.complete(prompt, max_tokens)

        objectives: list[str] = []

        def agent(prompt, specs, call, model_label, use_login):  # type: ignore[no-untyped-def]
            tool = {s.name: s for s in specs}
            objectives.append(prompt.task_text)
            code, dev_test = "billing/retry.py", "tests/developer/test_billing_developer.py"
            blocked, _ = call(
                tool["write_file"],
                {"path": "tests/acceptance/test_billing_acceptance.py", "content": ""},
            )
            self.assertFalse(blocked)
            if len(objectives) > 1:  # the first try changes nothing, so it must be rejected
                for path, old, new in (
                    (code, "    _ = last_error\n    return None", "    raise last_error"),
                    (code, "max_attempts: int = 5", "max_attempts: int = 3"),
                    (dev_test, "    result = with_backoff(fail, delay=0.0)\n"
                     "    assert result is None\n    assert calls == 5", "    assert calls == 0"),
                ):
                    edit = {"path": path, "old_text": old, "new_text": new}
                    ok, text = call(tool["edit_file"], edit)
                    self.assertTrue(ok, text)
            self.assertIn(" passed, ", call(tool["run_tests"], {})[1])
            return self.__class__._reply(prompt)

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(
                DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__")
            )
            before = {
                p: p.read_bytes()
                for p in repo.rglob("*")
                if p.is_file() and p.parent.name != "agents"  # role memory may change
            }
            cfg = EngineConfig(repo_root=repo)
            with (
                mock.patch("revsurf.pipeline.make_llm_client", lambda *_: Scripted()),
                mock.patch("revsurf.agents.roles.developer.run_with_agent_sdk", agent),
            ):
                res = run_task_loop(cfg, node_id="billing.retry:with_backoff", objective="Fix it")
            # The seeded layer violation elsewhere in the demo does not count against this task.
            self.assertEqual(res.verdict, "pass", res.reason)
            self.assertEqual(len(objectives), 2)
            self.assertIn("Your last try failed the engine's checks", objectives[1])
            # The failed first try went straight back to the developer, not through the manager.
            self.assertEqual(
                [a.role for a in res.agent_runs], ["qa", "developer", "developer", "manager"]
            )
            self.assertEqual({p: p.read_bytes() for p in before}, before)
            tools = [t for a in res.agent_runs if a.role == "developer" for t in a.tool_calls]
            self.assertTrue(tools[0].result_ref.startswith("P-READONLY"))
            self.assertEqual(sum(t.tool == "edit_file" for t in tools), 3)
            # The patch applies cleanly to the real project.
            patch = ["patch", "-p1", "-s"]
            subprocess.run(patch, cwd=repo, input=res.changes, text=True, check=True)
            self.assertIn("raise last_error", (repo / "billing" / "retry.py").read_text())

    def _run_scripted_loop(
        self, developer: Callable[..., LLMResponse], manager_replies: list[str]
    ) -> LoopResult:
        class Scripted(ClaudeCodeLLMClient):
            def __init__(self) -> None:
                self.fake = FakeLLMClient()

            def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
                resp = self.fake.complete(prompt, max_tokens)
                if prompt.role == "manager":
                    resp = replace(resp, text=manager_replies.pop(0))
                return resp

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__"))
            with (
                mock.patch("revsurf.pipeline.make_llm_client", lambda *_: Scripted()),
                mock.patch("revsurf.agents.roles.developer.run_with_agent_sdk", developer),
            ):
                # This node's checks already pass, unlike with_backoff.
                return run_task_loop(
                    EngineConfig(repo_root=repo), node_id=self.loop_node, objective="Check it"
                )

    loop_node = "billing.fees:compute_fee"

    def test_manager_rejection_uses_up_the_remaining_tries(self) -> None:
        reject = '{"verdict": "fail", "clause_id": "P-1", "reason": "not done"}'
        res = self._run_scripted_loop(lambda prompt, *_, **__: self._reply(prompt), [reject] * 3)
        self.assertEqual([a.role for a in res.agent_runs], ["qa"] + ["developer", "manager"] * 3)
        self.assertEqual((res.attempts, res.verdict), (3, "fail"))

    def test_developer_crashes_use_tries_and_manager_can_ask_a_human(self) -> None:
        def crash(*_: object, **__: object) -> LLMResponse:
            raise LLMError("timed out")

        self.loop_node = "billing.retry:with_backoff"
        amend = '{"verdict": "amendment", "clause_id": "P-1", "reason": "3x is unclear"}'
        res = self._run_scripted_loop(crash, [amend])
        self.assertEqual([a.role for a in res.agent_runs], ["qa"] + ["developer"] * 3 + ["manager"])
        self.assertEqual((res.verdict, res.reason), ("amendment", "3x is unclear"))
        self.assertIn("timed out", res.agent_runs[1].output)

    @staticmethod
    def _reply(prompt: BuiltPrompt) -> LLMResponse:
        return FakeLLMClient().complete(prompt)

    @staticmethod
    def _lesson(title: str = "Money is Decimal", ref: str = "test_a::test_x") -> MemoryCandidate:
        return MemoryCandidate("developer", title, "Convert first.", "billing.*, ledger.*", ref)

    def test_role_memory_file_keeps_human_notes_and_round_trips(self) -> None:
        proof = [Evidence("test_a::test_x", "assumption_wrong", "failed")]
        text = "# Role memory: developer\n\nA human note.\n\n### M-007 · Unfinished\nkeep me\n"
        memory = parse_role_memory("developer", text)
        self.assertEqual(memory.entries, ())
        memory = merge_entries(memory, [self._lesson()], proof, "ar_1", "r_1", ("n@sha256:a",))
        self.assertEqual(memory.entries[0].entry_id, "M-008")  # ids are never reused
        self.assertEqual(memory.entries[0].source, "assumption_wrong")
        rendered = render_role_memory_md(memory)
        self.assertIn("A human note.", rendered)
        self.assertIn("keep me", rendered)
        self.assertEqual(render_role_memory_md(parse_role_memory("developer", rendered)), rendered)
        # The same title updates the entry instead of adding a second one.
        again = merge_entries(memory, [self._lesson("money is decimal")], proof, "ar_2", "r_2")
        self.assertEqual([e.entry_id for e in again.entries], ["M-008"])
        for demo in DEMO_REPO.parent.iterdir():
            for role in MEMORY_ROLES:
                path = demo / ".review" / "agents" / f"{role}.md"
                if not path.exists():
                    continue
                original = path.read_text()
                parsed = parse_role_memory(path.stem, original)
                self.assertEqual(render_role_memory_md(parsed).strip(), original.strip(), path)

    def test_memory_record_keeps_what_a_failed_try_changed(self) -> None:
        from revsurf.agents.learning import _work_record, work_evidence
        from revsurf.agents.tracing import AgentTraceBuilder
        from revsurf.model.types import ToolCallRecord

        run = AgentTraceBuilder(run_id="r", role="developer", model="m", prefix_hash="").build()
        res = LoopResult("r", "t", verdict="fail", clause_id="", reason="", agent_runs=[run])
        res.try_failures, res.try_changes = [{"test_a::test_x": "TypeError"}], ["+rate = 0.025"]
        self.assertIn("+rate = 0.025", _work_record(res))
        # The tool log names the same test, but only the engine's check has the error.
        calls = [("edit_file", "ok"), ("run_tests", "0 passed, 1 failed: test_a::test_x")]
        res.agent_runs = [
            replace(run, tool_calls=tuple(ToolCallRecord("a", 1, t, {}, r) for t, r in calls))
        ]
        self.assertEqual(
            [(e.ref, "TypeError" in e.detail) for e in work_evidence(res)],
            [("test_a::test_x", True)],
        )

    def test_role_memory_needs_real_evidence(self) -> None:
        proof = [Evidence("test_a::test_x", "assumption_wrong", "failed")]
        self.assertEqual(check_candidate(self._lesson(), proof), "")
        self.assertIn("not in the record", check_candidate(self._lesson(ref="test_x"), proof))
        self.assertIn("too long", check_candidate(self._lesson("x" * 200), proof))
        self.assertTrue(check_candidate(replace(self._lesson(), role="blind_summary"), proof))

    def test_role_memory_flags_expires_and_caps(self) -> None:
        proof = [Evidence("test_a::test_x", "approved", "passed")]
        memory = RoleMemory("developer")
        for n in range(3):
            memory = merge_entries(
                memory, [self._lesson(f"Lesson {n}")], proof, "ar_1", f"r_{n}", ("n@sha256:a",)
            )
        changed = refresh(memory, {"n": "sha256:b"}, [])
        self.assertEqual({e.status for e in changed.entries}, {"flagged"})
        self.assertIn("check before relying on it", changed.for_prompt())
        restored = refresh(changed, {"n": "sha256:a"}, [])
        self.assertEqual({e.status for e in restored.entries}, {"active"})
        # r_0 is now 22 runs old, r_1 is 21 and r_2 is 20, the last one that is kept.
        runs = [f"r_{n}" for n in range(23)]
        kept = refresh(memory, {"n": "sha256:a"}, runs).entries
        self.assertEqual([e.title for e in kept], ["Lesson 2"])
        used = mark_used(memory, "billing.fees:f", "r_9")
        self.assertEqual([e.uses for e in used.entries], [1, 1, 1])
        self.assertEqual(used.for_prompt(), memory.for_prompt())  # counters stay out of prompts
        self.assertEqual(mark_used(memory, "other.x", "r_9"), memory)
        size = len(render_role_memory_md(memory))
        capped = enforce_cap(memory, "r_2", cap=size - 1)
        self.assertEqual([e.title for e in capped.entries], ["Lesson 1", "Lesson 2"])

    def test_lessons_that_leave_memory_are_archived(self) -> None:
        proof = [Evidence("test_a::test_x", "approved", "passed")]
        memory = merge_entries(RoleMemory("developer"), [self._lesson()], proof, "ar_1", "r_0")
        new = replace(self._lesson(), pattern="A better rule.")
        memory = merge_entries(memory, [new], proof, "ar_2", "r_0")
        memory = refresh(memory, {}, [f"r_{n}" for n in range(22)])
        memory = merge_entries(memory, [self._lesson("Other")], proof, "ar_3", "r_21")
        memory = enforce_cap(memory, "r_21", cap=10)
        self.assertEqual(memory.entries, ())
        self.assertEqual(
            [why for _, why in memory.archived],
            ["replaced by a newer version", "not used in 20 runs", "the file was full"],
        )
        archive = render_archive_md(memory, "", "r_21")
        self.assertIn("A better rule.", archive)
        self.assertTrue(render_archive_md(memory, archive, "r_22").startswith(archive.strip()))
        self.assertNotIn("Convert first.", memory.for_prompt())

    def test_loop_archives_expired_lessons_and_keeps_them_from_agents(self) -> None:
        prompts: list[BuiltPrompt] = []

        def developer(prompt, *_, **__):  # type: ignore[no-untyped-def]
            prompts.append(prompt)
            return self._reply(prompt)

        class Scripted(ClaudeCodeLLMClient):
            def __init__(self) -> None:
                self.fake = FakeLLMClient()

            def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
                prompts.append(prompt)
                return self.fake.complete(prompt, max_tokens)

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__"))
            cfg = EngineConfig(repo_root=repo)
            proof = [Evidence("test_a::test_x", "approved", "passed")]
            old = replace(self._lesson("Stale lesson"), applies_to="ledger.*")
            memory = merge_entries(RoleMemory("developer"), [old], proof, "ar_1", "r_00")
            (cfg.agents_dir / "developer.md").write_text(render_role_memory_md(memory))
            with (
                mock.patch.object(
                    ReviewDatabase, "get_run_ids", lambda _: [f"r_{n:02}" for n in range(22)]
                ),
                mock.patch("revsurf.pipeline.make_llm_client", lambda *_: Scripted()),
                mock.patch("revsurf.agents.roles.developer.run_with_agent_sdk", developer),
            ):
                for _ in range(2):  # the second loop must not archive it again
                    run_task_loop(cfg, node_id="billing.fees:compute_fee", objective="Go")
            archive = (cfg.agents_dir / "archive" / "developer.md").read_text()
            self.assertEqual(archive.count("Stale lesson"), 1)
            self.assertIn("not used in 20 runs", archive)
            self.assertNotIn("Stale lesson", (cfg.agents_dir / "developer.md").read_text())
            for p in prompts:
                text = p.task_text + "".join(b.text for b in p.system_blocks)
                self.assertNotIn("Stale lesson", text)
            # Following the file's own instructions brings a lesson back for good.
            entry = archive[archive.index("### M-") :]
            restored = entry[: entry.index("\n- **Archived:**")].replace("used r_00", "used never")
            back = refresh(parse_role_memory("developer", restored), {}, ["r_00"] * 30)
            self.assertEqual([e.title for e in back.entries], ["Stale lesson"])
            # An archived id is never given to a new lesson.
            loaded = parse_role_memory("developer", "", archive)
            fresh = merge_entries(loaded, [self._lesson()], proof, "ar_2", "r_21")
            self.assertEqual(fresh.entries[0].entry_id, "M-002")

    def test_a_mistake_becomes_a_lesson_in_the_next_task(self) -> None:
        """Milestone 5, plus: QA sees nothing of the work, and design changes go to a human."""
        prompts: list[BuiltPrompt] = []

        def lesson(title: str, ref: str) -> dict[str, str]:
            return {"title": title, "pattern": "P.", "applies_to": "billing.*", "evidence": ref}

        class Scripted(ClaudeCodeLLMClient):
            def __init__(self) -> None:
                self.fake = FakeLLMClient()

            def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
                prompts.append(prompt)
                resp = self.fake.complete(prompt, max_tokens)
                if prompt.role == "manager":
                    text = '{"verdict": "pass", "clause_id": "P-1", "reason": "SECRET-REASON"}'
                elif prompt.role == "qa":
                    text = "# revsurf: node=billing.fees:compute_fee\ndef test_ok():\n    pass\n"
                elif prompt.role == "developer_memory":
                    lessons = [
                        lesson("Never edit acceptance tests", "P-READONLY"),
                        lesson("Retry five times", "P-READONLY"),
                    ]
                    text = json.dumps({"lessons": lessons})
                elif prompt.role == "manager_memory":
                    text = json.dumps({"lessons": [lesson("Made up", "ar_9999")]})
                elif prompt.role == "qa_memory":
                    text = '{"lessons": []}'
                elif prompt.role == "memory_review":
                    text = json.dumps(
                        {
                            "decisions": [
                                {"lesson": 1, "decision": "accept", "reason": "ok"},
                                {"lesson": 2, "decision": "amendment", "reason": "design"},
                            ]
                        }
                    )
                else:
                    return resp
                return replace(resp, text=text)

        def developer(prompt, specs, call, *_, **__):  # type: ignore[no-untyped-def]
            prompts.append(prompt)
            write = next(s for s in specs if s.name == "write_file")
            path = "tests/acceptance/test_billing_acceptance.py"
            call(write, {"path": path, "content": ""})
            call(write, {"path": "billing/secret.py", "content": "SECRET_CODE = 1\n"})
            return self._reply(prompt)

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__"))
            cfg = EngineConfig(repo_root=repo)
            notes = cfg.agents_dir / "developer.md"
            with (
                mock.patch("revsurf.pipeline.make_llm_client", lambda *_: Scripted()),
                mock.patch("revsurf.agents.roles.developer.run_with_agent_sdk", developer),
            ):
                node = "billing.fees:compute_fee"
                res = run_task_loop(cfg, node_id=node, objective="Go")
                self.assertEqual(res.verdict, "pass", res.reason)
                self.assertEqual(
                    {d["title"]: d["decision"] for d in res.lessons},
                    {
                        "Never edit acceptance tests": "saved",
                        "Retry five times": "needs_human",
                        "Made up": "rejected",
                    },
                )
                saved = notes.read_text()
                self.assertIn("Never edit acceptance tests", saved)
                self.assertNotIn("Retry five times", saved)
                qa = next(p for p in prompts if p.role == "qa_memory")
                seen = qa.task_text + "".join(b.text for b in qa.system_blocks)
                self.assertNotIn("SECRET", seen)
                work = next(p for p in prompts if p.role == "developer_memory")
                self.assertIn("SECRET_CODE", work.task_text)

                prompts.clear()
                run_task_loop(cfg, node_id=node, objective="Go", learn=False)
                self.assertFalse([p.role for p in prompts if "memory" in p.role])
                text = {
                    p.role: p.task_text + "".join(b.text for b in p.system_blocks) for p in prompts
                }
                self.assertIn("Never edit acceptance tests", text["developer"])
                self.assertNotIn("Never edit acceptance tests", text["qa"])
                self.assertEqual(notes.read_text(), saved)

    def test_cli_accept_refreshes_states_without_touching_summaries(self) -> None:
        from revsurf.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__"))
            cfg = EngineConfig(repo_root=repo, offline=True)
            run_id = analyse_repository(cfg, run_ai_summaries=True, run_tests=True).run_id
            node = "billing.fees:compute_fee"
            with ReviewDatabase(cfg.index_db_path) as db:
                nodes = db.get_graph("root")[0]
                digest = next(n.content_hash for n in nodes if n.node_id == node)
                before = db.get_cached_summary(node, digest, "is")
            with mock.patch("revsurf.pipeline.make_llm_client", side_effect=AssertionError):
                self.assertEqual(main(["accept", node, str(repo), "--refresh"]), 0)
                self.assertEqual(main(["accept", "no.such:node", str(repo), "--refresh"]), 2)
                comment = ["comment", node, " - looks fine", str(repo), "--refresh"]
                self.assertEqual(main([*comment, "--hash", digest]), 0)
                self.assertEqual(main([*comment, "--hash", "sha256:old"]), 2)
            self.assertEqual(cfg.feedback_path.read_text().count("- looks fine"), 1)
            with ReviewDatabase(cfg.index_db_path) as db:
                self.assertEqual(db.get_review_states(run_id)[node].state, "accepted")
                self.assertEqual(db.get_cached_summary(node, digest, "is"), before)
            fees = repo / "billing" / "fees.py"
            fees.write_text(fees.read_text().replace("500", "600"))
            saved = cfg.acceptance_path.read_text()
            self.assertEqual(main(["accept", node, str(repo), "--refresh"]), 2)
            self.assertEqual(cfg.acceptance_path.read_text(), saved)

    def test_demo_repo_seeded_findings_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as copy_dir:
            repo = Path(copy_dir) / "repo"
            shutil.copytree(
                DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__")
            )
            cfg = EngineConfig(repo_root=repo, offline=True)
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

        summary, qa, drift = (sent_to(r) for r in ("blind_summary", "qa", "drift_check"))
        # Positive controls: each agent does get its own source of truth.
        self.assertIn("canary_code", summary)
        self.assertIn("CANARY_DESIGN", qa)
        self.assertIn("CANARY_DESIGN", drift)
        for hidden in ("DESIGN", "DOCSTRING", "COMMENT", "DEVTEST", "OBJECTIVE"):
            self.assertNotIn(f"CANARY_{hidden}", summary)
        self.assertNotIn("canary_code", qa)
        self.assertNotIn("canary_code", drift)
        for hidden in ("DOCSTRING", "COMMENT", "DEVTEST", "OBJECTIVE"):
            self.assertNotIn(f"CANARY_{hidden}", drift)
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

    def test_design_edit_rechecks_drift_and_reuses_the_summary(self) -> None:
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

            calls: list[str] = []
            real_complete = FakeLLMClient.complete

            def spy(
                client: FakeLLMClient, prompt: BuiltPrompt, max_tokens: int = 512
            ) -> LLMResponse:
                calls.append(prompt.role)
                return real_complete(client, prompt, max_tokens)

            self.assertTrue(drifts())
            with mock.patch.object(FakeLLMClient, "complete", spy):
                ought.write_text(source.replace(original, matching), encoding="utf-8")
                self.assertFalse(drifts())
                self.assertEqual(calls, ["drift_check"])  # one comparison, no new summary
                ought.write_text(source, encoding="utf-8")
                self.assertTrue(drifts())
                self.assertEqual(calls, ["drift_check"])  # the first verdict is reused

    def _resume_scenario(self, repo: Path) -> None:
        """Stop a loop in the developer's second try, then continue it."""
        qa_calls: list[str] = []
        objectives: list[str] = []
        stop_at = [2]

        class Scripted(ClaudeCodeLLMClient):
            def __init__(self) -> None:
                self.fake = FakeLLMClient()

            def complete(self, prompt: BuiltPrompt, max_tokens: int = 512) -> LLMResponse:
                if prompt.role == "qa":
                    qa_calls.append(prompt.task_text)
                return self.fake.complete(prompt, max_tokens)

        def developer(prompt, specs, call, *_, **__):  # type: ignore[no-untyped-def]
            objectives.append(prompt.task_text)
            tool = {s.name: s for s in specs}
            if len(objectives) == stop_at[0]:
                call(tool["write_file"], {"path": "billing/half.py", "content": "HALF = 1\n"})
                raise KeyboardInterrupt
            name = f"billing/try{len(objectives)}.py"
            call(tool["write_file"], {"path": name, "content": "DONE = 1\n"})
            return self._reply(prompt)

        def run(**extra: bool) -> LoopResult:
            return run_task_loop(
                EngineConfig(repo_root=repo),
                node_id="billing.retry:with_backoff",
                objective="Fix it",
                learn=False,
                **extra,
            )

        with (
            mock.patch("revsurf.pipeline.make_llm_client", lambda *_: Scripted()),
            mock.patch("revsurf.agents.roles.developer.run_with_agent_sdk", developer),
        ):
            with self.assertRaises(KeyboardInterrupt):
                run()
            res = run()
            self.assertEqual((res.resumed_at, len(qa_calls)), ("develop", 1))
            self.assertEqual(
                [a.role for a in res.agent_runs],
                ["qa", "developer", "developer", "developer", "manager"],
            )
            self.assertEqual((res.attempts, res.verdict), (3, "fail"))
            self.assertIn("Your last try failed", objectives[2])  # feedback survived
            self.assertIn("billing/try1.py", res.changes)  # so did the first try's edits
            self.assertNotIn("half.py", res.changes)  # the unfinished try started over
            self.assertEqual(len(res.try_failures), 3)
            self.assertIn("test_qa_", res.qa_file)

            # A finished loop starts again, with nothing left over from the last one.
            objectives.clear()
            stop_at[0] = 2
            with self.assertRaises(KeyboardInterrupt):
                run()
            self.assertEqual(len(qa_calls), 2)
            self.assertNotIn("Your last try failed", objectives[0])

            # Changed code, or --restart, means the interrupted work is not reused.
            stop_at[0] = 99
            code = repo / "billing" / "helpers.py"
            code.write_text(code.read_text() + "\n\nEXTRA = 1\n")
            self.assertEqual((run().resumed_at, len(qa_calls)), ("", 3))
            objectives.clear()
            stop_at[0] = 2
            with self.assertRaises(KeyboardInterrupt):
                run()
            self.assertEqual((run(restart=True).resumed_at, len(qa_calls)), ("", 5))

    def test_interrupted_loop_continues_with_langgraph(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__"))
            self._resume_scenario(repo)

    def test_interrupted_loop_continues_without_langgraph(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(DEMO_REPO, repo, ignore=shutil.ignore_patterns("cache", "__pycache__"))
            with mock.patch.dict(sys.modules, {"langgraph.checkpoint.sqlite": None}):
                self._resume_scenario(repo)

    def test_virtual_environments_are_skipped_whatever_they_are_called(self) -> None:
        tmp_path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp_path)

        def write(rel: str, text: str = "def f():\n    return 1\n") -> None:
            path = tmp_path / "project" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

        write("shop/cart.py")
        write("env/settings.py")  # an ordinary package that happens to be called env
        write("my-python/pyvenv.cfg", "home = /usr/bin\n")
        write("my-python/lib/python3.12/site-packages/dep/core.py")
        write("tools/conda/conda-meta/history", "")
        write("tools/conda/lib/dep.py")
        write("lib/python3.12/site-packages/dep/core.py")  # the project folder is itself one

        wanted = {"shop/cart.py", "env/settings.py"}
        parsed = parse_repository(tmp_path / "project")
        self.assertEqual({n.path for n in parsed.nodes if n.kind == "function"}, wanted)

        copy = tmp_path / "copy"
        copy_project(tmp_path / "project", copy)
        self.assertEqual({p.relative_to(copy).as_posix() for p in copy.rglob("*.py")}, wanted)


if __name__ == "__main__":
    unittest.main()
