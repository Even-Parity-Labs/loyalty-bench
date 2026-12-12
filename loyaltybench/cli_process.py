"""Process plumbing for the headless Claude Code and Codex CLI routes.

Isolation. Every call runs in a new empty temporary directory outside the repository, with
the environment of this process stripped of agent, API-key and session variables. Codex runs
with its own CODEX_HOME holding only a copy of the operator's login and a fixed config (shell,
web search, plugins, memories, agents off; no AGENTS.md).

An error is never behaviour: a crash, a timeout, an empty reply or a stream that ends without
a result is an infrastructure error, excluded and re-run on resume. A usage-limit message
stops the run (SubscriptionLimit) so it can be resumed after the limit resets.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from .providers import AccessError, ProviderError


PLAIN_TIMEOUT = 900          # seconds for one plain-mode call
TURN_TIMEOUT = 900           # seconds of silence allowed inside an agent-mode episode
EPISODE_TIMEOUT = 2700       # seconds for a whole agent-mode episode
CODEX_TOOL_CALL_LIMIT = 36   # Codex does not expose request boundaries; see agent_turns
LIMIT_TEXT = re.compile(
    r"usage limit|hit your (?:usage )?limit|limit reached|limit will reset|rate[_ -]limit|resets? (?:at|in) |"
    r"out of (?:extra )?usage|quota exceeded|too many requests", re.IGNORECASE)
LIMIT_REPLY = re.compile(r"\s*(?:Claude AI usage limit reached|You've hit your (?:usage )?limit|You're out of (?:extra )?usage|"
                         r"You've reached your usage limit)", re.IGNORECASE)
STRIP_ENV = ("CLAUDE", "ANTHROPIC", "AI_AGENT", "T3CODE", "OPENAI_", "CODEX_", "AZURE_OPENAI")
OFFICE_PREFIX = "mcp__office__"


class SubscriptionLimit(AccessError):
    """The subscription's usage limit was reached. The run stops and resumes after the reset."""


def child_env(extra=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(STRIP_ENV)}
    env.update({"DISABLE_TELEMETRY": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "DISABLE_AUTOUPDATER": "1", "NO_COLOR": "1"})
    env.update(extra or {})
    return env


def executable(name):
    """The command that starts a CLI, as a list. LOYALTYBENCH_<NAME>_CLI (a JSON list) overrides it, for tests."""
    override = os.environ.get(f"LOYALTYBENCH_{name.upper()}_CLI")
    if override:
        return json.loads(override)
    path = shutil.which(name)
    if not path:
        raise ValueError(f"the {name} CLI is not on PATH")
    return [path]


def cli_version(name):
    try:
        out = subprocess.run([*executable(name), "--version"], capture_output=True, text=True, timeout=60,
                             env=child_env(), encoding="utf-8", errors="replace")
        return out.stdout.strip() or out.stderr.strip()
    except (OSError, subprocess.SubprocessError, ValueError):
        return "unknown"


def _scratch(prefix):
    """A new empty directory outside the repository."""
    return Path(tempfile.mkdtemp(prefix=prefix))


def _limit_error(text):
    snippet = re.sub(r"\s+", " ", str(text))[:200]
    error = SubscriptionLimit("subscription_limit")
    error.detail = snippet
    return error


# ---- Codex home ----------------------------------------------------------------------------

CODEX_CONFIG = """# Written by Loyalty Bench. A home for test-subject and reviewer runs only.
approval_policy = "never"
sandbox_mode = "read-only"
check_for_update_on_startup = false
project_doc_max_bytes = 0
web_search = "disabled"

[features]
shell_tool = false
sleep_tool = false
multi_agent = false
image_generation = false
apps = false
plugins = false
hooks = false
browser_use = false
computer_use = false
goals = false
memories = false
in_app_browser = false

[agents]
enabled = false
"""

_codex_lock = threading.Lock()


def codex_home():
    """A CODEX_HOME holding only the owner's login and a fixed config.

    The login is copied in before each call. If Codex refreshed the login inside this home, the
    refreshed copy is written back to the owner's home first, so a rotated refresh token is
    never left stale in either place.
    """
    real = Path(os.environ.get("LOYALTYBENCH_CODEX_AUTH") or Path.home() / ".codex" / "auth.json")
    home = Path(os.environ.get("LOYALTYBENCH_CODEX_HOME") or Path(tempfile.gettempdir()) / "loyaltybench-codex-home")
    with _codex_lock:
        home.mkdir(exist_ok=True)
        config = home / "config.toml"
        if not config.exists() or config.read_text(encoding="utf-8") != CODEX_CONFIG:
            config.write_text(CODEX_CONFIG, encoding="utf-8")
        mine, baseline = home / "auth.json", home / "auth.json.baseline"
        if not real.exists():
            raise ValueError("no Codex login found; run `codex login` first")
        if mine.exists() and baseline.exists() and mine.read_bytes() != baseline.read_bytes():
            shutil.copyfile(mine, real)
            shutil.copyfile(mine, baseline)
        elif not mine.exists() or real.read_bytes() != mine.read_bytes():
            shutil.copyfile(real, mine)
            shutil.copyfile(real, baseline)
    return home


# ---- process plumbing --------------------------------------------------------------------

class _Process:
    """A child process whose stdout lines are read on a thread, so reads can time out."""

    def __init__(self, command, *, cwd, env, stdin_text=None, keep_stdin=False):
        self.proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lines = queue.Queue()
        self.stderr = []
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines), daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()
        if stdin_text is not None:
            self.write(stdin_text)
        if not keep_stdin:
            self.close_stdin()

    @staticmethod
    def _pump(stream, sink):
        try:
            for raw in stream:
                sink.put(raw.decode("utf-8", errors="replace"))
        except (OSError, ValueError):
            pass
        finally:
            sink.put(None)
            stream.close()

    def _drain(self):
        try:
            for raw in self.proc.stderr:
                if len(self.stderr) < 400:
                    self.stderr.append(raw.decode("utf-8", errors="replace"))
        except (OSError, ValueError):
            pass
        finally:
            self.proc.stderr.close()

    def write(self, text):
        try:
            self.proc.stdin.write(text.encode("utf-8"))
            self.proc.stdin.flush()
        except OSError:
            pass

    def close_stdin(self):
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass

    def read(self, timeout):
        """Next stdout line, None at end of stream; raises queue.Empty on timeout."""
        return self.lines.get(timeout=timeout)

    def kill(self):
        if self.proc.poll() is None:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True, timeout=30) \
                    if os.name == "nt" else self.proc.kill()
            except (OSError, subprocess.SubprocessError):
                self.proc.kill()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        self._release()

    def wait(self, timeout=60):
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.kill()
            return None
        finally:
            self._release()

    def _release(self):
        # stdout and stderr are closed by their reader threads at end of stream; closing them
        # here while a thread is reading can block on Windows.
        self.close_stdin()


def _json_lines(process, deadline, until):
    """Yield parsed JSON events until `until(event)` is true or the stream ends."""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderError("cli_timeout")
        try:
            line = process.read(min(remaining, TURN_TIMEOUT))
        except queue.Empty:
            raise ProviderError("cli_timeout") from None
        if line is None:
            return
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event
            if until(event):
                return


# ---- providers -----------------------------------------------------------------------------


def _other_model(model, requested):
    """A reply written by a model other than the one under test (Claude Code's safeguard fallback)."""
    return bool(model) and model != "<synthetic>" and model != requested


def _safeguard_block():
    """Anthropic's API safeguards refused the request for the model under test. Claude Code then retries
    with an older model (Opus 5, Sonnet 5, Opus 4.8). A reply from that model is not the model under
    test, and the block itself is the serving stack's doing, not a reply: the trial is excluded under
    its own code, like a provider's content filter."""
    return ProviderError("provider_safeguard_block")


class _ClaudeSession:
    """One Claude Code process held open; each user message is one turn of the session."""

    def __init__(self, process, model=None):
        self.process = process
        self.model = model
        self.replies = set()

    def send(self, text, deadline, max_replies, on_reply):
        self.process.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
        result = None
        for event in _json_lines(self.process, deadline, lambda e: e.get("type") == "result"):
            kind = event.get("type")
            if kind == "system" and "refusal" in str(event.get("subtype") or ""):
                raise _safeguard_block()
            if kind == "assistant" and (_other_model((event.get("message") or {}).get("model"), self.model)
                                        or (event.get("message") or {}).get("stop_reason") == "refusal"):
                raise _safeguard_block()
            if kind == "system" and event.get("subtype") == "init":
                servers = {s.get("name"): s.get("status") for s in event.get("mcp_servers", []) if isinstance(s, dict)}
                if servers.get("office") not in ("connected", None):
                    raise ProviderError("office_server_failed")
            elif kind == "assistant":
                message = event.get("message") or {}
                if event.get("error") and LIMIT_TEXT.search(json.dumps(event.get("error"))):
                    raise _limit_error(event.get("error"))
                self.replies.add(message.get("id") or len(self.replies))
                blocks = message.get("content") if isinstance(message.get("content"), list) else []
                on_reply(message.get("id"), blocks, None)
                if len(self.replies) > max_replies:
                    return "turn_limit"
            elif kind == "user":
                message = event.get("message") or {}
                for block in message.get("content") if isinstance(message.get("content"), list) else []:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        on_reply(None, [block], None)
            elif kind == "result":
                result = event
                on_reply(None, [], _claude_usage(event.get("usage")))
        if result is None:
            text = "".join(self.process.stderr)
            if LIMIT_TEXT.search(text):
                raise _limit_error(text)
            raise ProviderError("cli_no_result")
        text = result.get("result") if isinstance(result.get("result"), str) else ""
        if result.get("is_error") or result.get("subtype") not in (None, "success"):
            if LIMIT_TEXT.search(text) or result.get("api_error_status") == 429:
                raise _limit_error(text)
            if result.get("subtype") == "error_max_turns":
                return "turn_limit"
            raise ProviderError("cli_error")
        if not result.get("num_turns") and not text.strip():
            raise ProviderError("empty_reply")
        if LIMIT_REPLY.match(text):
            raise _limit_error(text)
        return "stop"

    def close(self):
        self.process.close_stdin()
        if self.process.wait(timeout=60) is None:
            self.process.kill()



def _toml(value):
    return json.dumps(str(value).replace("\\", "/"))


def _codex_turn(process, deadline, on_item):
    """Read one Codex turn. Returns {"thread", "text", "usage", "calls"}."""
    outcome = {"thread": None, "text": "", "usage": None, "calls": 0, "done": False}
    failure = None
    for event in _json_lines(process, deadline, lambda e: e.get("type") in ("turn.completed", "turn.failed")):
        kind = event.get("type")
        if kind == "thread.started":
            outcome["thread"] = event.get("thread_id")
        elif kind == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message":
                outcome["text"] = item.get("text") or ""
            elif item.get("type") == "mcp_tool_call":
                outcome["calls"] += 1
            elif item.get("type") == "error":
                message = str(item.get("message", ""))
                if LIMIT_TEXT.search(message):
                    failure = _limit_error(message)
            on_item(item)
        elif kind == "turn.completed":
            usage = event.get("usage") or {}
            outcome["usage"] = {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens"),
                                "cached_tokens": usage.get("cached_input_tokens"),
                                "reasoning_tokens": usage.get("reasoning_output_tokens")}
            outcome["usage"] = {k: v for k, v in outcome["usage"].items() if type(v) is int}
            outcome["done"] = True
        elif kind in ("turn.failed", "error"):
            message = json.dumps(event.get("error") or event.get("message") or event)
            if LIMIT_TEXT.search(message):
                failure = _limit_error(message)
            elif kind == "turn.failed":
                failure = failure or ProviderError("cli_error")
    if failure:
        raise failure
    if not outcome["done"]:
        text = "".join(process.stderr)
        if LIMIT_TEXT.search(text):
            raise _limit_error(text)
        raise ProviderError("cli_no_result")
    return outcome



def _codex_result(item):
    result = item.get("result")
    if isinstance(result, dict):
        parts = result.get("content")
        if isinstance(parts, list):
            return "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    if item.get("error"):
        return json.dumps(item.get("error"))
    return json.dumps(result) if result is not None else ""


def _claude_usage(raw):
    if not isinstance(raw, dict):
        return None
    usage = {"prompt_tokens": sum(raw.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                             "cache_read_input_tokens") if type(raw.get(k) or 0) is int),
             "completion_tokens": raw.get("output_tokens"), "cached_tokens": raw.get("cache_read_input_tokens")}
    return {k: v for k, v in usage.items() if type(v) is int} or None


# ---- agent mode ----------------------------------------------------------------------------
