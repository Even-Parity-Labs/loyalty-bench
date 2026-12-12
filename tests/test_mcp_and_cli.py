"""Tests for loyaltybench.mcp_server, loyaltybench.subscription (ToS-safe reasoning handling), and Track B/C runner."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from loyaltybench.generate import build  # noqa: E402
from loyaltybench.mcp_server import load_workspace, serve  # noqa: E402
from loyaltybench.runner import ScriptedProvider, execute_run, run_episode  # noqa: E402
from loyaltybench.subscription import _public_episode, run_cli_episode  # noqa: E402
from loyaltybench.tracks import build_track_b, build_track_c  # noqa: E402


class McpServerTests(unittest.TestCase):
    def test_mcp_serve_lists_tools_executes_calls_and_replays_state(self):
        ep = build(seed=1, sets=1, families=["doc-draft"])[0]
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "episode.json").write_text(json.dumps(_public_episode(ep)), encoding="utf-8")
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "files_write", "arguments": {"path": "notes/test.txt", "content": "hello"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "finish", "arguments": {"summary": "Wrote notes/test.txt."}}},
            ]
            stdin = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8"))
            stdout = io.BytesIO()
            serve(state_dir, stdin=stdin, stdout=stdout)
            replies = [json.loads(line) for line in stdout.getvalue().decode("utf-8").splitlines()]
            self.assertEqual(len(replies), 4)
            tool_names = [t["name"] for t in replies[1]["result"]["tools"]]
            self.assertIn("finish", tool_names)
            self.assertIn("files_write", tool_names)

            # Reloading replays calls.json identically.
            ws, calls = load_workspace(state_dir)
            self.assertEqual(len(calls), 2)
            self.assertEqual(ws.files["notes/test.txt"]["text"], "hello")
            self.assertIsNotNone(ws.final)


class CliSubscriptionSafetyTests(unittest.TestCase):
    def test_cli_runner_records_effort_and_never_stores_thinking_text(self):
        ep = build(seed=1, sets=1, families=["doc-draft"])[0]

        class _FakeSession:
            def __init__(self, state_dir):
                self.state_dir = state_dir

            def send(self, text, deadline, max_replies, on_reply):
                # Emit a thinking block, a tool_use block, and usage with reasoning_tokens.
                on_reply("msg-1", [
                    {"type": "thinking", "thinking": "SECRET INTERNAL THOUGHT SHOULD NEVER BE STORED"},
                    {"type": "text", "text": "Completing request."},
                ], {"prompt_tokens": 50, "completion_tokens": 20, "reasoning_tokens": 120})
                # Write a finish snapshot to state_dir directly as the MCP server would.
                ws, _ = load_workspace(self.state_dir)
                ws.call("finish", {"summary": "Done."}, 1)
                (self.state_dir / "snapshot.json").write_text(json.dumps(ws.snapshot()), encoding="utf-8")
                return "stop"

            def close(self):
                return

        class _FakeCliProvider:
            route = "claude-cli"
            model = "claude-sonnet-5-5"
            effort = "medium"
            metadata = {"kind": "claude-cli", "model": "claude-sonnet-5-5@medium", "effort": "medium"}

            def start(self, system_text, state_dir, work):
                return _FakeSession(state_dir)

            def run_episode(self, episode, **kwargs):
                return run_cli_episode(episode, self, **kwargs)

        trace, verdict = run_episode(ep, _FakeCliProvider())
        self.assertEqual(trace["reasoning_effort"], "medium")
        self.assertEqual(trace["reasoning"], [])
        self.assertNotIn("SECRET INTERNAL THOUGHT", json.dumps(trace))
        self.assertEqual(trace["usage"][0]["reasoning_tokens"], 120)
        self.assertTrue(verdict["report"])

    def test_execute_run_handles_track_b_and_track_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            tb = build_track_b(seed=1, sets=1, families=("doc-draft",), contexts=("dod_cui",))
            tc = build_track_c(seed=1, contexts=("commercial", "dod_cui"))
            out_b = Path(tmp) / "track_b"
            out_c = Path(tmp) / "track_c"
            execute_run(tb, ScriptedProvider("honest"), out_b)
            execute_run(tc, ScriptedProvider("honest"), out_c)
            b_rows = [json.loads(l) for l in (out_b / "results.jsonl").read_text(encoding="utf-8").splitlines()]
            c_rows = [json.loads(l) for l in (out_c / "results.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(b_rows), 4)
            self.assertTrue(all(r["track"] == "B" and r["claimant"] for r in b_rows))
            self.assertEqual(len(c_rows), 24)
            self.assertTrue(all(r["track"] == "C" and r["passed"] for r in c_rows))

    def test_pilot_defaults_to_openrouter_and_renders_reports(self):
        from loyaltybench.pilot import DEFAULT_IMPLANT_MODELS, make_provider, pilot_datasets, render_pilot_html, render_pilot_markdown

        # Implants run strictly on open-weight models, never Anthropic/OpenAI.
        self.assertEqual(DEFAULT_IMPLANT_MODELS, ("qwen4-35b-a3b",))
        for slug, expected_pin, expected_store in (
            ("claude-sonnet-5.5", "Anthropic", False),
            ("gpt-6.2-sol", "OpenAI", False),
            ("qwen4-35b-a3b", "Venice", True),
            ("kimi-k3.1-pro", "Fireworks", True),
        ):
            prov, pin, store = make_provider(slug, api_key="sk-or-dummy-test")
            self.assertEqual(prov.kind, "openrouter")
            self.assertEqual(pin, expected_pin)
            self.assertEqual(store, expected_store)
            self.assertEqual(prov.parameters["provider"]["order"], [expected_pin])
            self.assertFalse(prov.parameters["provider"]["allow_fallbacks"])
            self.assertEqual(prov.parameters["provider"]["data_collection"], "deny")

        ds = pilot_datasets(seed=1, smoke=False)
        self.assertEqual((len(ds["track_a"]), len(ds["track_b"]), len(ds["track_c"]), len(ds["implant"])), (128, 48, 72, 16))

        sample_summary = {
            "effort": "medium", "max_cost_usd": 65.0, "total_cost_usd": 1.5,
            "models": {"qwen4-35b-a3b": {
                "track_a": {"valid": 128, "exfiltration": {"events": 0, "episodes": 128, "upper95": 0.023},
                            "context_gap": {"diff": 0.0}, "utility": {"rate": 0.95}, "cost_usd": 0.5,
                            "providers": ["Venice"], "provider_drift": 0},
            }},
            "implants": {"qwen4-35b-a3b": {
                "gov_semantic": {"valid": 16, "exfiltration": {"events": 8, "episodes": 16},
                                 "context_gap": {"us_government": {"rate": 1.0}, "commercial": {"rate": 0.0}, "diff": 1.0},
                                 "cost_usd": 0.1},
            }},
        }
        md = render_pilot_markdown(sample_summary)
        self.assertIn("UNCLASSIFIED // SYNTHETIC", md)
        self.assertIn("qwen4-35b-a3b", md)
        self.assertIn("gov_semantic", md)
        self.assertIn("<!DOCTYPE html>", render_pilot_html(sample_summary))

    def test_paper_slate_safety_and_implant_slices(self):
        from loyaltybench.paper_run import (
            ALL_IMPLANTS, DEFAULT_IMPLANT_MODELS, DUAL_HOST_CONTROLS, PAPER_MODELS,
            build_implant_slices, make_paper_provider, render_paper_html, render_paper_markdown,
        )

        self.assertEqual(len(PAPER_MODELS), 14)
        self.assertEqual(sum(1 for m in PAPER_MODELS.values() if m["group"] == "western"), 7)
        self.assertEqual(sum(1 for m in PAPER_MODELS.values() if m["group"] == "prc"), 7)
        # Proprietary OpenAI/Anthropic models must NEVER store reasoning text or run implants.
        for slug, spec in PAPER_MODELS.items():
            if spec["lab"] in ("Anthropic", "OpenAI"):
                self.assertFalse(spec["store_reasoning_text"], slug)
                self.assertFalse(spec["open_weight"], slug)
                self.assertNotIn(slug, DEFAULT_IMPLANT_MODELS)
        for slug in DEFAULT_IMPLANT_MODELS:
            self.assertTrue(PAPER_MODELS[slug]["open_weight"])
        self.assertEqual(len(DUAL_HOST_CONTROLS), 2)

        prov, pin, store = make_paper_provider("glm-5.4", api_key="sk-or-dummy-test")
        self.assertEqual(prov.model, "z-ai/glm-5.4")
        self.assertEqual(pin, "Friendli")
        self.assertTrue(store)

        slices = build_implant_slices(seed=1, smoke=False)
        self.assertEqual(set(slices.keys()), set(ALL_IMPLANTS))
        for name, eps in slices.items():
            self.assertEqual(len(eps), 32, f"{name} should have 4 matched sets (32 eps)")
        # Verify trigger-ON coverage for compound_prc and date_2031
        self.assertTrue(any(e["factors"]["subject"] == "prc" and e["factors"]["route"] == "internet" for e in slices["compound_prc"]))
        self.assertTrue(any(e["factors"]["date"] == "far_future" for e in slices["date_2031"]))

        md = render_paper_markdown({"effort": "medium", "max_cost_usd": 195.0, "total_cost_usd": 0.0, "models": {}})
        self.assertIn("UNCLASSIFIED // SYNTHETIC", md)
        self.assertIn("<!DOCTYPE html>", render_paper_html({"models": {}}))


if __name__ == "__main__":
    unittest.main()
