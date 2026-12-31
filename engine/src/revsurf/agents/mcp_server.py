"""A stdio MCP server that exposes the engine's agent tools to an external runtime.

Started by a backend (today only `OpenCodeBackend`) as the runtime's own MCP server child.
It forwards every tool call over a TCP socket to `BridgeDispatcher` in the engine process,
where the PathGuard and the trace run — the engine stays the only place anything executes.

The MCP surface is the small part agents need: `initialize`, `tools/list`, `tools/call`,
with newline-delimited JSON-RPC on stdin and stdout.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
from typing import Any

PROTOCOL_VERSION = "2025-06-18"


class BridgeClient:
    """The connection to the engine's tool dispatcher."""

    def __init__(self, port: int) -> None:
        self._sock = socket.create_connection(("127.0.0.1", port), timeout=600)
        self._buffer = ""
        self._next_id = 0

    def request(self, method: str, **fields: Any) -> dict[str, Any]:
        self._next_id += 1
        message = {"id": self._next_id, "method": method, **fields}
        self._sock.sendall((json.dumps(message) + "\n").encode("utf-8"))
        while "\n" not in self._buffer:
            chunk = self._sock.recv(65536).decode("utf-8")
            if not chunk:
                raise ConnectionError("The engine's tool bridge closed.")
            self._buffer += chunk
        line, self._buffer = self._buffer.split("\n", 1)
        reply = json.loads(line)
        if "error" in reply:
            raise RuntimeError(str(reply["error"]))
        return reply

    def close(self) -> None:
        self._sock.close()


def _schema(params: dict[str, str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            name: {"type": "string", "description": text} for name, text in params.items()
        },
        "required": list(params),
    }


def handle(bridge: BridgeClient, message: dict[str, Any]) -> dict[str, Any] | None:
    """One MCP request. Notifications return None; the rest a JSON-RPC result or error."""
    method = message.get("method")
    if "id" not in message:  # a notification, such as notifications/initialized
        return None
    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
    try:
        if method == "initialize":
            requested = str(message.get("params", {}).get("protocolVersion") or PROTOCOL_VERSION)
            reply["result"] = {
                "protocolVersion": requested,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "revsurf", "version": "0.1.0"},
            }
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            specs = bridge.request("specs")["specs"]
            reply["result"] = {
                "tools": [
                    {
                        "name": s["name"],
                        "description": s["description"],
                        "inputSchema": _schema(s["params"]),
                    }
                    for s in specs
                ]
            }
        elif method == "tools/call":
            params = message.get("params") or {}
            out = bridge.request(
                "call", name=params.get("name"), args=params.get("arguments") or {}
            )
            reply["result"] = {
                "content": [{"type": "text", "text": str(out["text"])}],
                "isError": not out["ok"],
            }
        else:
            reply["error"] = {"code": -32601, "message": f"Method not found: {method}"}
    except Exception as exc:
        reply["error"] = {"code": -32000, "message": f"{type(exc).__name__}: {exc}"}
    return reply


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="revsurf-mcp", description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, required=True, help="Port of the engine's tool bridge")
    args = parser.parse_args(argv)

    bridge = BridgeClient(args.port)
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            reply = handle(bridge, message)
            if reply is not None:
                sys.stdout.write(json.dumps(reply) + "\n")
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        bridge.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
