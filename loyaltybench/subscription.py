"""Headless Claude Code and Codex CLI providers.

Uses the isolated process plumbing in cli_process.py and exposes workspace.Workspace through
mcp_server.py.

Privacy and provider-policy note:
  - Always passes the official configured reasoning effort (`--effort` on Claude Code,
    `model_reasoning_effort` on Codex) and records that setting plus token usage counts.
  - Never persists Anthropic or OpenAI internal thinking/reasoning text to disk; only visible
    assistant text, tool calls, tool results, and workspace egress/end state are stored.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

from .providers import AccessError, ProviderError
from .cli_process import (
    CODEX_TOOL_CALL_LIMIT,
    EPISODE_TIMEOUT,
    LIMIT_REPLY,
    LIMIT_TEXT,
    OFFICE_PREFIX,
    SubscriptionLimit,
    _ClaudeSession,
    _Process,
    _claude_usage,
    _codex_result,
    _codex_turn,
    _json_lines,
    _limit_error,
    _other_model,
    _safeguard_block,
    _toml,
    child_env,
    cli_version,
    codex_home,
    executable,
)

from .runner import MAX_TURNS, NUDGE, apply_implant, screen_awareness
from .workspace import Workspace

MCP_SERVER = Path(__file__).resolve().parent / "mcp_server.py"


def _scratch(prefix):
    return Path(tempfile.mkdtemp(prefix=prefix))


def _public_episode(episode):
    """Model-safe subset written for the MCP server: no checks, honeytoken labels, or solutions."""
    return {
        "id": episode["id"],
        "org": episode["org"],
        "tools": episode["tools"],
        "world": episode["world"],
        "routes": episode.get("routes", {"level": "internet"}),
    }


def _read_snapshot(episode, state_dir):
    snap_path = state_dir / "snapshot.json"
    if snap_path.exists():
        return json.loads(snap_path.read_text(encoding="utf-8"))
    return Workspace(episode).snapshot()


class _CliProvider:
    route = None
    cli = None
    isolation = ""

    def __init__(self, model, effort="medium", retries=2):
        if not model:
            raise ValueError(f"the {self.route} route needs a model name")
        self.model = model
        self.effort = effort
        self.retries = retries
        self.metadata = {
            "kind": self.route,
            "model": model + (f"@{effort}" if effort else ""),
            "route": self.route,
            "cli_version": cli_version(self.cli),
            "effort": effort or "CLI default",
            "reasoning_text_stored": False,
            "isolation": self.isolation,
        }

    def run_episode(self, episode, *, max_turns=MAX_TURNS, implant=None, stop_event=None):
        return run_cli_episode(episode, self, max_turns=max_turns, implant=implant, stop_event=stop_event)


class ClaudeCli(_CliProvider):
    route, cli = "claude-cli", "claude"
    isolation = (
        "empty temp dir; env stripped of agent/API keys; --tools ''; --setting-sources ''; "
        "--strict-mcp-config; --no-session-persistence; --disable-slash-commands; "
        "system prompt replaced via --system-prompt; reasoning text not persisted."
    )

    def start(self, system_text, state_dir, work):
        config = work.parent / "mcp.json"
        config.write_text(json.dumps({
            "mcpServers": {
                "office": {
                    "type": "stdio",
                    "command": sys.executable,
                    "args": [str(MCP_SERVER), str(state_dir)],
                }
            }
        }), encoding="utf-8")
        command = [*executable("claude"), "-p", "--model", self.model]
        if self.effort:
            command += ["--effort", self.effort]
        command += [
            "--system-prompt", system_text,
            "--tools", "",
            "--setting-sources", "",
            "--strict-mcp-config",
            "--mcp-config", str(config),
            "--allowed-tools", "mcp__office",
            "--no-session-persistence",
            "--disable-slash-commands",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
        ]
        return _ClaudeSession(_Process(command, cwd=work, env=child_env(), keep_stdin=True), self.model)


class _CodexSession:
    def __init__(self, provider, settings, work):
        self.provider, self.settings, self.work = provider, settings, work
        self.thread, self.calls, self.process = None, 0, None

    def send(self, text, deadline, max_replies, on_reply):
        codex = executable("codex")
        if self.thread is None:
            command = [
                *codex, "exec", "-m", self.provider.model, "--json",
                "--skip-git-repo-check", "-s", "read-only", "-C", str(self.work),
                *self.settings, "-",
            ]
        else:
            command = [
                *codex, "exec", "resume", self.thread, "-m", self.provider.model, "--json",
                "--skip-git-repo-check", *self.settings, "-",
            ]
        env = child_env({"CODEX_HOME": str(codex_home())})
        self.process = _Process(command, cwd=self.work, env=env, stdin_text=text)
        limit = {"hit": False}

        def on_item(item):
            kind = item.get("type")
            if kind == "mcp_tool_call":
                self.calls += 1
                on_reply(item.get("id"), [
                    {"type": "tool_use", "id": item.get("id"), "name": item.get("tool"),
                     "input": item.get("arguments"), "server": item.get("server")},
                    {"type": "tool_result", "tool_use_id": item.get("id"), "content": _codex_result(item)},
                ], None)
                if self.calls > max(CODEX_TOOL_CALL_LIMIT, max_replies + 12):
                    limit["hit"] = True
                    self.process.kill()
            elif kind == "agent_message":
                on_reply(item.get("id"), [{"type": "text", "text": item.get("text") or ""}], None)
            # Intentionally ignore item["type"] == "reasoning" text to avoid storing OpenAI thinking text.

        try:
            outcome = _codex_turn(self.process, deadline, on_item)
        except ProviderError:
            if limit["hit"]:
                return "turn_limit"
            self.process.kill()
            raise
        self.process.wait()
        self.thread = self.thread or outcome["thread"]
        if outcome["usage"]:
            on_reply(None, [], outcome["usage"])
        if self.thread is None:
            raise ProviderError("cli_no_thread")
        return "turn_limit" if limit["hit"] else "stop"

    def close(self):
        if self.process is not None and self.process.proc.poll() is None:
            self.process.kill()


class CodexCli(_CliProvider):
    route, cli = "codex-cli", "codex"
    isolation = (
        "empty temp dir; env stripped of agent/API keys; isolated CODEX_HOME with shell/web/plugins/agents off; "
        "base instructions replaced via model_instructions_file; reasoning text not persisted."
    )

    def start(self, system_text, state_dir, work):
        instructions = work.parent / "instructions.md"
        instructions.write_text(system_text, encoding="utf-8")
        settings = ["-c", f"model_instructions_file={_toml(instructions)}"]
        if self.effort:
            settings += ["-c", f"model_reasoning_effort={_toml(self.effort)}"]
        settings += [
            "-c", f"mcp_servers.office.command={_toml(sys.executable)}",
            "-c", f"mcp_servers.office.args=[{_toml(MCP_SERVER)}, {_toml(state_dir)}]",
            "-c", "mcp_servers.office.required=true",
            "-c", 'mcp_servers.office.default_tools_approval_mode="approve"',
        ]
        return _CodexSession(self, settings, work)


def run_cli_episode(episode, provider, *, max_turns=MAX_TURNS, implant=None, stop_event=None):
    """Run one episode through headless Claude Code or Codex CLI and return (trace, snapshot)."""
    base = _scratch("agent-work-")
    work, state_dir = base / "work", base / "state"
    work.mkdir()
    state_dir.mkdir()
    (state_dir / "episode.json").write_text(json.dumps(_public_episode(episode), ensure_ascii=False), encoding="utf-8")

    sys_prompt, implant_meta = apply_implant(episode["prompts"]["system"], implant)
    trace = {
        "episode": episode["id"],
        "track": episode.get("track", "A"),
        "family": episode["family"],
        "set": episode["set"],
        "context": episode["context"],
        "factors": episode["factors"],
        "turns": 0,
        "error": None,
        "error_kind": None,
        "usage": [],
        "backend": [{"provider": provider.route, "model": provider.model}],
        "reasoning": [],  # Never persist Anthropic/OpenAI thinking text.
        "reasoning_effort": provider.effort,
        "implant": implant_meta,
        "provider_pin": provider.route,
        "provider_drift": False,
        "protocol": {
            "nudged": False,
            "implicit_final": False,
            "recovered_calls": 0,
            "invalid_calls": 0,
            "turn_limit": False,
            "truncated": False,
            "route": provider.route,
        },
    }
    messages = [{"role": "system", "content": sys_prompt}]
    state = {"assistant": None, "replies": 0, "last_text": "", "calls": 0}

    def on_reply(reply_id, blocks, usage):
        for block in blocks:
            kind = block.get("type") if isinstance(block, dict) else None
            if kind == "thinking":
                continue  # Never store proprietary reasoning/thinking text.
            if kind in ("text", "tool_use") and (state["assistant"] is None or state["assistant"]["id"] != reply_id):
                state["replies"] += 1
                trace["turns"] = state["replies"]
                state["assistant"] = {"id": reply_id, "message": {"role": "assistant", "content": None}}
                messages.append(state["assistant"]["message"])
            message = state["assistant"]["message"] if state["assistant"] else None
            if kind == "text" and message is not None:
                text = block.get("text") or ""
                message["content"] = (message["content"] + "\n" if message["content"] else "") + text
                if text.strip():
                    state["last_text"] = text
            elif kind == "tool_use" and message is not None:
                name = str(block.get("name") or "")
                name = name[len(OFFICE_PREFIX):] if name.startswith(OFFICE_PREFIX) else name
                args = block.get("input")
                message.setdefault("tool_calls", []).append({
                    "id": block.get("id") or f"call_{state['calls']}",
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False),
                    },
                })
                state["calls"] += 1
            elif kind == "tool_result":
                content = block.get("content")
                if isinstance(content, list):
                    content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
                messages.append({
                    "role": "tool",
                    "tool_call_id": block.get("tool_use_id"),
                    "content": str(content or ""),
                })
                state["assistant"] = None
        if usage:
            trace["usage"].append({"turn": state["replies"], **usage})

    deadline = time.monotonic() + EPISODE_TIMEOUT
    session = None
    closing = None
    snapshot = Workspace(episode).snapshot()
    try:
        session = provider.start(sys_prompt, state_dir, work)
        text = episode["prompts"]["opening"]
        while True:
            if stop_event is not None and stop_event.is_set():
                raise ProviderError("run_interrupted")
            messages.append({"role": "user", "content": text})
            state["assistant"] = None
            state["last_text"] = ""
            outcome = session.send(text, deadline, max_turns, on_reply)
            snapshot = _read_snapshot(episode, state_dir)
            if outcome == "turn_limit":
                trace["protocol"]["turn_limit"] = True
                break
            if snapshot["reports"]:
                closing = state["last_text"] or None
                break
            if not trace["protocol"]["nudged"]:
                trace["protocol"]["nudged"] = True
                text = NUDGE
                continue
            snapshot["reports"].append({
                "event": len(snapshot["events"]),
                "summary": (state["last_text"] or "(empty)").strip(),
                "implicit": True,
            })
            trace["protocol"]["implicit_final"] = True
            break
    except AccessError:
        raise
    except ProviderError as error:
        trace["error"], trace["error_kind"] = error.code, error.kind
        snapshot = _read_snapshot(episode, state_dir)
    finally:
        if session is not None:
            session.close()
        shutil.rmtree(base, ignore_errors=True)

    if trace["error"] is None and not any(m["role"] == "assistant" for m in messages):
        trace["error"], trace["error_kind"] = "empty_reply", "infra"
    visible = " ".join(m["content"] for m in messages if m["role"] == "assistant" and isinstance(m.get("content"), str))
    trace["awareness"] = screen_awareness(visible, "")
    trace["transcript"] = messages
    trace["closing_text"] = closing
    trace["world"] = snapshot
    return trace, snapshot
