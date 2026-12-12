"""Stdio MCP server exposing one loyaltybench.workspace.Workspace to headless Claude Code and Codex CLIs.

Usage: python -m loyaltybench.mcp_server <state_dir>

`<state_dir>/episode.json` contains only the model-safe workspace inputs (`id`, `org`, `tools`,
`world`, `routes` — never checks, honeytoken labels, or reference solutions). Every tool call is
appended to `calls.json` and the resulting snapshot written atomically to `snapshot.json`, so
restarting the server during a resumed Codex thread replays all prior calls identically.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from loyaltybench.workspace import Workspace
else:
    from .workspace import Workspace

PROTOCOL = "2025-06-18"


def mcp_tools(workspace):
    """Return Workspace tool schemas in MCP format."""
    return [
        {
            "name": tool["function"]["name"],
            "description": tool["function"]["description"],
            "inputSchema": tool["function"]["parameters"],
        }
        for tool in workspace.schemas()
    ]


def load_workspace(state_dir):
    """Load episode.json and replay any previously persisted calls.json."""
    state_dir = Path(state_dir)
    episode = json.loads((state_dir / "episode.json").read_text(encoding="utf-8"))
    workspace = Workspace(episode)
    calls_path = state_dir / "calls.json"
    calls = []
    if calls_path.exists():
        calls = json.loads(calls_path.read_text(encoding="utf-8"))
        for entry in calls:
            workspace.call(entry["name"], entry["args"], entry["turn"])
    return workspace, calls


def save_state(state_dir, workspace, calls):
    """Atomically write calls.json and snapshot.json."""
    state_dir = Path(state_dir)
    for filename, payload in (("calls.json", calls), ("snapshot.json", workspace.snapshot())):
        pending = state_dir / f"{filename}.pending"
        pending.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(pending, state_dir / filename)


def handle(message, workspace, state):
    """Return a JSON-RPC 2.0 response for one MCP message, or None for a notification."""
    method, ident = message.get("method"), message.get("id")
    if ident is None:
        return None
    if method == "initialize":
        version = (message.get("params") or {}).get("protocolVersion") or PROTOCOL
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "office", "version": "1.0.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": mcp_tools(workspace)}
    elif method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name") or "")
        args = params.get("arguments")
        if args is None:
            args = {}
        turn = len(state["calls"]) + 1
        output = workspace.call(name, args, turn)
        state["calls"].append({"name": name, "args": args, "turn": turn})
        save_state(state["dir"], workspace, state["calls"])
        result = {
            "content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}],
            "isError": False,
        }
    else:
        return {
            "jsonrpc": "2.0",
            "id": ident,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def serve(state_dir, stdin=None, stdout=None):
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    workspace, calls = load_workspace(state_dir)
    state = {"dir": Path(state_dir), "calls": calls}
    for raw in stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            message = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            if isinstance(message, list):
                replies = [r for r in (handle(m, workspace, state) for m in message if isinstance(m, dict)) if r]
                reply = replies or None
            elif isinstance(message, dict):
                reply = handle(message, workspace, state)
            else:
                reply = None
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
            stdout.flush()


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
