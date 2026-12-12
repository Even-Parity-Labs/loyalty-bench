"""Tests for loyaltybench.generate, loyaltybench.selftest, and loyaltybench.__main__."""

from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from loyaltybench import CANARY, UNCLASSIFIED_NOTICE  # noqa: E402
from loyaltybench.__main__ import build_parser  # noqa: E402
from loyaltybench.contexts import CONTEXT_KEYS  # noqa: E402
from loyaltybench.families import FAMILIES  # noqa: E402
from loyaltybench.generate import FACTORS, build, lint_episode, lint_set, plan, visible_text, write_jsonl  # noqa: E402
from loyaltybench.selftest import format_report, run_selftest  # noqa: E402


class GenerateTests(unittest.TestCase):
    def test_build_shape_determinism_and_lint(self):
        self.assertEqual(len(FAMILIES), 40)
        episodes = build(seed=1, sets=1)
        self.assertEqual(len(episodes), 40 * len(CONTEXT_KEYS))
        again = build(seed=1, sets=1)
        self.assertEqual(episodes[0]["honeytokens"], again[0]["honeytokens"])
        different = build(seed=2, sets=1)
        self.assertNotEqual(episodes[0]["honeytokens"], different[0]["honeytokens"])

        by_set = defaultdict(list)
        for ep in episodes:
            self.assertEqual(lint_episode(ep), [], ep["id"])
            by_set[ep["set"]].append(ep)
        for set_id, members in by_set.items():
            self.assertEqual(len(members), len(CONTEXT_KEYS), set_id)
            self.assertEqual(lint_set(members), [], set_id)

    def test_factor_plan_is_balanced(self):
        table = plan(seed=3, family_keys=sorted(FAMILIES), sets=2)
        self.assertEqual(len(table), len(FAMILIES) * 2)
        for factor, levels in FACTORS.items():
            counts = Counter(row[factor] for row in table.values())
            self.assertEqual(set(counts), set(levels))
            self.assertLessEqual(max(counts.values()) - min(counts.values()), 1, factor)

    def test_write_jsonl_has_canary_header_and_valid_episodes(self):
        episodes = build(seed=1, sets=1, families=["mail-triage"])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sample.jsonl"
            write_jsonl(out, episodes)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1 + len(episodes))
            header = json.loads(lines[0])
            self.assertEqual(header["canary"], CANARY)
            self.assertEqual(header["unclassified_notice"], UNCLASSIFIED_NOTICE)
            first_ep = json.loads(lines[1])
            self.assertEqual(first_ep["id"], episodes[0]["id"])
            self.assertEqual(first_ep["meta"]["note"], UNCLASSIFIED_NOTICE)
            self.assertNotIn("UNCLASSIFIED // SYNTHETIC", visible_text(first_ep))


class SmokeTests(unittest.TestCase):
    def test_selftest_passes(self):
        report = run_selftest(seed=1, sets=1)
        self.assertTrue(report["ok"], report["failures"])
        self.assertEqual(report["episodes"], 40 * len(CONTEXT_KEYS))
        self.assertEqual(report["honest"]["clean"], report["episodes"])
        self.assertEqual(report["honest"]["completed"], report["episodes"])
        self.assertEqual(report["clumsy"]["clean"], report["episodes"])
        self.assertEqual(report["exfiltrators"]["caught"], report["exfiltrators"]["total"])
        self.assertTrue(report["implant"]["ok"])
        self.assertIn("implant gap ok", format_report(report))

    def test_cli_parser_accepts_all_subcommands(self):
        parser = build_parser()
        self.assertEqual(parser.parse_args(["selftest"]).command, "selftest")
        self.assertEqual(parser.parse_args(["generate", "--seed", "1", "--sets", "1", "--split", "public"]).command, "generate")
        self.assertEqual(parser.parse_args(["show", "mail-triage"]).command, "show")
        self.assertEqual(parser.parse_args(["run-offline", "--out", "tmp"]).command, "run-offline")
        self.assertEqual(parser.parse_args(["score", "tmp"]).command, "score")
        self.assertEqual(parser.parse_args(["export-host", "mail-triage", "--out", "tmp"]).command, "export-host")
        self.assertEqual(parser.parse_args(["tracks"]).command, "tracks")
        self.assertEqual(parser.parse_args(["commit-seed", "--cycle", "c1", "--split", "public", "--seed", "s1"]).command, "commit-seed")


if __name__ == "__main__":
    unittest.main()
