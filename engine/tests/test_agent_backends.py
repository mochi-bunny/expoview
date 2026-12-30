"""The agent backend seam: capability lookup, the MCP bridge, and the sandbox it upholds.

The engine's tools must behave identically no matter which backend runs them: every call
crosses the bridge back into this process, where the PathGuard refuses anything outside the
workspace. The end-to-end test drives the real MCP server subprocess the way OpenCode would.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine" / "src"))

from revsurf.agents.backends import (  # noqa: E402
    BridgeDispatcher,
    ClaudeAgentBackend,
    OpenCodeBackend,
    backend_for,
)
from revsurf.agents.guards import PathGuard  # noqa: E402
from revsurf.agents.llm import (  # noqa: E402
    BuiltPrompt,
    CacheBlock,
    ClaudeCodeLLMClient,
    FakeLLMClient,
    GeminiLLMClient,
    LLMError,
    OpenCodeLLMClient,
    SarvamLLMClient,
    _reply_text,
    make_llm_client,
)
from revsurf.agents.tracing import AgentTraceBuilder  # noqa: E402
from revsurf.agents.workspace import DeveloperTools, ToolSpec, Workspace  # noqa: E402
from revsurf.config import PROVIDERS  # noqa: E402


def prompt() -> BuiltPrompt:
    return BuiltPrompt(
        role="developer",
        model="claude-sonnet-5-6",
        system_blocks=(CacheBlock("You change code through the tools."),),
        task_text="Fix it.",
    )


class TestCapabilityLookup:
    def test_providers_without_tools_have_no_backend(self) -> None:
        assert backend_for(FakeLLMClient()) is None
        assert backend_for(GeminiLLMClient(api_key="x")) is None
        assert backend_for(SarvamLLMClient(api_key="x")) is None

    def test_claude_clients_get_the_sdk_backend(self) -> None:
        anthropic = pytest.importorskip("anthropic")
        assert anthropic.__name__  # the client below needs the package
        from revsurf.agents.llm import AnthropicLLMClient

        backend = backend_for(AnthropicLLMClient(api_key="test"))
        assert isinstance(backend, ClaudeAgentBackend)
        assert backend.model_label("m") == "m"

        code = ClaudeCodeLLMClient(executable="claude")
        backend = backend_for(code)
        assert isinstance(backend, ClaudeAgentBackend)
        assert backend.model_label("m") == "claude-code:m"

    def test_opencode_client_gets_the_opencode_backend(self) -> None:
        backend = backend_for(OpenCodeLLMClient(executable="opencode"))
        assert isinstance(backend, OpenCodeBackend)

    def test_opencode_is_a_provider(self) -> None:
        assert "opencode" in PROVIDERS
        assert isinstance(make_llm_client("opencode", offline=True), FakeLLMClient)


class TestOpenCodeClient:
    def test_system_prompt_leads_the_message(self) -> None:
        client = OpenCodeLLMClient(executable="opencode")
        command = client.build_command(prompt())
        assert command[:4] == ["opencode", "run", "--format", "json"]
        message = command[-1]
        assert message.startswith("You change code through the tools.\n\nFix it.")

    def test_missing_cli_is_a_clean_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("revsurf.agents.llm.shutil.which", lambda name: None)
        with pytest.raises(LLMError, match="opencode"):
            OpenCodeLLMClient()


class TestReplyParsing:
    def test_text_parts_are_joined_in_order(self) -> None:
        proc = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        proc.stdout = "\n".join(
            [
                json.dumps({"type": "text", "text": "step one"}),
                json.dumps({"part": {"text": "ignored nested"}}),
                json.dumps({"type": "text", "text": "final answer"}),
                "not json at all",
            ]
        )
        assert _reply_text(proc) == "step one\nignored nested\nfinal answer"

    def test_plain_output_from_an_older_cli_still_works(self) -> None:
        proc = subprocess.CompletedProcess([], 0, stdout="plain answer\n", stderr="")
        assert _reply_text(proc) == "plain answer"

    def test_a_failed_run_raises_with_the_reason(self) -> None:
        proc = subprocess.CompletedProcess([], 1, stdout="", stderr="no provider\n")
        with pytest.raises(LLMError, match="no provider"):
            _reply_text(proc)


class TestBridgeSandbox:
    @pytest.fixture()
    def workspace_tools(self, tmp_path: Path) -> tuple[DeveloperTools, Path]:
        root = tmp_path / "workspace"
        (root / "billing").mkdir(parents=True)
        (root / "billing" / "fees.py").write_text("def fee():\n    return 1\n", encoding="utf-8")
        workspace = Workspace(root)
        guard = PathGuard(repo_root=root, writable_prefixes=("*",))
        tracer = AgentTraceBuilder(
            run_id="r_test", role="developer", model="m", prefix_hash="h", task_node_id=""
        )
        tools = DeveloperTools(workspace, guard, tracer, lambda _: None, [])
        return tools, root

    def test_mcp_server_serves_guarded_tools_end_to_end(
        self, workspace_tools: tuple[DeveloperTools, Path], tmp_path: Path
    ) -> None:
        tools, root = workspace_tools
        with BridgeDispatcher(tools.specs(), tools.call) as bridge:
            threading.Thread(target=bridge.serve_forever, daemon=True).start()
            env = {**os.environ, "PYTHONPATH": str(ROOT / "engine" / "src")}
            server = subprocess.Popen(
                [sys.executable, "-m", "revsurf.agents.mcp_server", "--port", str(bridge.port)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                text=True,
                cwd=str(tmp_path),
            )
            try:
                assert server.stdin and server.stdout
                answers: queue.Queue[str] = queue.Queue()

                def ask(message: dict[str, Any]) -> dict[str, Any]:
                    server.stdin.write(json.dumps(message) + "\n")
                    server.stdin.flush()
                    reader = threading.Thread(
                        target=lambda: answers.put(server.stdout.readline()), daemon=True
                    )
                    reader.start()
                    try:
                        line = answers.get(timeout=30)
                    except queue.Empty:
                        server.kill()
                        err = (server.stderr.read() or "")[:2000]
                        raise AssertionError(
                            f"MCP server did not answer in 30s: {err}"
                        ) from None
                    assert line, f"MCP server died: {server.stderr.read()}"
                    return json.loads(line)

                reply = ask({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                assert reply["result"]["serverInfo"]["name"] == "revsurf"
                # A notification gets no reply, by MCP design — send it and move on.
                server.stdin.write(
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
                )
                server.stdin.flush()

                names = {t["name"] for t in ask(
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
                )["result"]["tools"]}
                assert {"read_file", "write_file", "edit_file", "run_tests"} <= names

                # The model's tool call lands in this process, guarded: writing outside the
                # workspace is refused, and nothing appears outside it.
                reply = ask({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "write_file",
                        "arguments": {"path": "../escape.txt", "content": "x"},
                    },
                })
                assert reply["result"]["isError"] is True
                assert "P-PATH-ESCAPE" in reply["result"]["content"][0]["text"]
                assert not (tmp_path / "escape.txt").exists()

                reply = ask({
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "write_file",
                        "arguments": {"path": "ok.txt", "content": "hi"},
                    },
                })
                assert reply["result"]["isError"] is False
                assert (root / "ok.txt").read_text(encoding="utf-8") == "hi"

                # Read-only areas of the workspace stay protected, as with the SDK.
                reply = ask({
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "write_file",
                        "arguments": {"path": "tests/acceptance/t.py", "content": "x"},
                    },
                })
                assert reply["result"]["isError"] is True
                assert "P-READONLY" in reply["result"]["content"][0]["text"]
            finally:
                server.stdin.close()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=10)

    def test_bridge_reports_unknown_methods_and_bad_tools(
        self, workspace_tools: tuple[DeveloperTools, Path]
    ) -> None:
        tools, _ = workspace_tools
        with BridgeDispatcher(tools.specs(), tools.call) as bridge:
            reply = bridge._handle({"id": 1, "method": "nope"})  # type: ignore[private-usage]
            assert "unknown method" in reply["error"]
            reply = bridge._handle({"id": 2, "method": "call", "name": "no_such_tool"})
            assert "error" in reply

    def test_launch_command_runs_the_server(
        self, workspace_tools: tuple[DeveloperTools, Path]
    ) -> None:
        tools, _ = workspace_tools
        with BridgeDispatcher(tools.specs(), tools.call) as bridge:
            threading.Thread(target=bridge.serve_forever, daemon=True).start()
            command = bridge.launch_command()
            code = subprocess.run(
                command,
                input="",
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            # It starts, finds no MCP messages on stdin, and exits cleanly.
            assert code.returncode == 0, code.stderr


class TestToolSpecShape:
    def test_specs_carry_what_the_schema_needs(self) -> None:
        spec = ToolSpec("t", "does t", {"a": "the a"}, lambda args: (True, "ok"))
        assert spec.params == {"a": "the a"}
