"""Agent backends: runners that give a prompt tool use.

The engine owns every tool (`ToolSpec`): what exists, what it does, and the PathGuard that
constrains it. A backend only shuttles the prompt and the tool calls to a model runtime and
back, so the sandbox and the trace are the same no matter which one runs.

Two backends today:

- `ClaudeAgentBackend` — the Claude Agent SDK, for the anthropic and claude-code providers.
- `OpenCodeBackend` — the user's `opencode` CLI, which brings its own provider and model
  (any API OpenCode supports). It reaches the engine's tools through a stdio MCP server
  (`python -m revsurf.agents.mcp_server`) that forwards every call back to this process,
  where the same guard and trace apply as with the SDK.

A client declares what it can do with an `agent_kind` attribute (`"claude"`, `"opencode"`);
`backend_for(llm)` builds the runner from it without type checks, so adding a backend needs no
change in the roles.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from revsurf.agents.agent_sdk import run_with_agent_sdk
from revsurf.agents.llm import BuiltPrompt, LLMError, LLMResponse, _reply_text
from revsurf.agents.workspace import ToolSpec

ToolCall = Callable[[ToolSpec, dict[str, Any]], tuple[bool, str]]


class AgentBackend(Protocol):
    """A runner that can act on a prompt through the engine's tools."""

    name: str

    def model_label(self, model: str) -> str: ...

    def run_agent(
        self, prompt: BuiltPrompt, specs: list[ToolSpec], call: ToolCall
    ) -> LLMResponse: ...


def backend_for(llm: Any) -> AgentBackend | None:
    """The tool runner for this client, or None when the provider cannot use tools.

    Clients declare what they are with an `agent_kind` attribute (llm.py must not import
    the runners, so the mapping lives here), not with types to sniff.
    """
    kind = getattr(llm, "agent_kind", None)
    if kind == "claude":
        return ClaudeAgentBackend(
            use_login=bool(getattr(llm, "uses_local_login", False)),
            label_for=llm.model_label,
        )
    if kind == "opencode":
        return OpenCodeBackend(executable=getattr(llm, "_executable", None))
    return None


class ClaudeAgentBackend:
    """The Claude Agent SDK with only the engine's tools present. See agent_sdk.py."""

    name = "claude-agent-sdk"

    def __init__(self, use_login: bool, label_for: Callable[[str], str]) -> None:
        self._use_login = use_login
        self._label_for = label_for

    def model_label(self, model: str) -> str:
        return self._label_for(model)

    def run_agent(
        self, prompt: BuiltPrompt, specs: list[ToolSpec], call: ToolCall
    ) -> LLMResponse:
        return run_with_agent_sdk(
            prompt,
            specs,
            call,
            model_label=self.model_label(prompt.model),
            use_login=self._use_login,
        )


class BridgeDispatcher:
    """Serves the engine's tools to an MCP server process over a local TCP socket.

    The MCP server is a child of the agent runtime (OpenCode), not of this process, so tool
    calls must cross back here to run through the engine's guard and trace. One JSON message
    per line: `{"id", "method": "specs"}` and `{"id", "method": "call", "name", "args"}` in;
    `{"id", ...}` out.
    """

    def __init__(self, specs: list[ToolSpec], call: ToolCall) -> None:
        self._specs = specs
        self._call = call
        self._socket: socket.socket | None = None

    def __enter__(self) -> BridgeDispatcher:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(1)
        return self

    def __exit__(self, *exc: object) -> None:
        if self._socket:
            self._socket.close()
            self._socket = None

    @property
    def port(self) -> int:
        assert self._socket is not None, "use inside `with`"
        return int(self._socket.getsockname()[1])

    def serve_forever(self) -> None:
        """Handle connections until the socket closes. Run in a daemon thread."""
        assert self._socket is not None, "use inside `with`"
        while True:
            try:
                conn, _ = self._socket.accept()
            except OSError:
                return  # closed
            with conn:
                try:
                    self._serve(conn)
                except (ConnectionError, OSError):
                    continue

    def _serve(self, conn: socket.socket) -> None:
        buffer = ""
        while True:
            while "\n" not in buffer:
                chunk = conn.recv(65536).decode("utf-8")
                if not chunk:
                    return
                buffer += chunk
            line, buffer = buffer.split("\n", 1)
            if not line.strip():
                continue
            conn.sendall((json.dumps(self._handle(json.loads(line))) + "\n").encode("utf-8"))

    def _handle(self, message: dict[str, Any]) -> dict[str, Any]:
        reply: dict[str, Any] = {"id": message.get("id")}
        try:
            if message.get("method") == "specs":
                reply["specs"] = [
                    {
                        "name": s.name,
                        "description": s.description,
                        "params": s.params,
                    }
                    for s in self._specs
                ]
            elif message.get("method") == "call":
                spec = next(s for s in self._specs if s.name == message["name"])
                ok, text = self._call(spec, dict(message.get("args") or {}))
                reply["ok"] = ok
                reply["text"] = text
            else:
                reply["error"] = f"unknown method: {message.get('method')!r}"
        except Exception as exc:  # reported to the MCP server, never raised into the agent
            reply["error"] = f"{type(exc).__name__}: {exc}"
        return reply

    def launch_command(self) -> list[str]:
        """The command the agent runtime runs as its MCP server."""
        src = str(Path(__file__).resolve().parents[1])  # the package root: .../revsurf
        code = (
            f"import sys; sys.path.insert(0, {src!r}); "
            "from revsurf.agents.mcp_server import main; sys.exit(main())"
        )
        return [sys.executable, "-c", code, "--port", str(self.port)]


class OpenCodeBackend:
    """Runs a prompt with tools through the user's `opencode` CLI.

    The user chooses the model and provider in their own opencode configuration, so any API
    OpenCode supports works here. The CLI's built-in tools are denied in the project config
    written for the run; the agent can only act through the engine's tools, which arrive as
    one MCP server and are executed — guarded and traced — in this process. The engine-side
    guard is the sandbox; the config denials are defence in depth.
    """

    name = "opencode"
    TIMEOUT_S = 600.0

    def __init__(self, executable: str | None = None, timeout_s: float = TIMEOUT_S) -> None:
        found = executable or shutil.which("opencode")
        if not found:
            raise LLMError(
                "The `opencode` command was not found. Install OpenCode (https://opencode.ai) "
                "and log in to a provider with `opencode auth login`."
            )
        self._executable = found
        self._timeout_s = timeout_s

    def model_label(self, model: str) -> str:
        return f"opencode:{model}"

    def run_agent(
        self, prompt: BuiltPrompt, specs: list[ToolSpec], call: ToolCall
    ) -> LLMResponse:
        with BridgeDispatcher(specs, call) as bridge, tempfile.TemporaryDirectory(
            prefix="opencode-agent-"
        ) as workdir:
            # The run's only project file: which MCP server to use, and what the CLI's own
            # tools may not do. Written here so the user's setup is never modified.
            config = Path(workdir) / "opencode.json"
            config.write_text(json.dumps(self._config(bridge), indent=2), encoding="utf-8")
            command = [
                self._executable,
                "run",
                "--format",
                "json",
                "--auto",
                _full_message(prompt),
            ]
            try:
                proc = subprocess.run(
                    command,
                    cwd=workdir,
                    env=os.environ.copy(),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=self._timeout_s,
                )
            except subprocess.TimeoutExpired as exc:
                raise LLMError(f"OpenCode timed out after {self._timeout_s:.0f}s") from exc
        text = _reply_text(proc)
        return LLMResponse(
            text=text,
            model=self.model_label(prompt.model),
            prefix_hash=prompt.prefix_hash,
            input_tokens=0,  # the CLI does not report them
            cache_creation_tokens=0,
            cache_read_tokens=0,
            cost=0.0,
        )

    def _config(self, bridge: BridgeDispatcher) -> dict[str, Any]:
        return {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {"servers": {"revsurf": {"type": "local", "command": bridge.launch_command()}}},
            "permissions": [
                {"action": action, "resource": "*", "effect": "deny"}
                for action in ("edit", "write", "patch", "shell", "webfetch")
            ],
        }


def _full_message(prompt: BuiltPrompt) -> str:
    """One message: the role's instructions, then the task. The CLI takes no system prompt."""
    system = "\n\n".join(b.text for b in prompt.system_blocks)
    return f"{system}\n\n{prompt.task_text}" if system else prompt.task_text
