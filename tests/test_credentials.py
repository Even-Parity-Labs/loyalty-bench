"""Tests for loyaltybench.credentials: the API key comes from the environment or a .env file."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from loyaltybench.credentials import KEY_VARIABLE, openrouter_key, read_env_file  # noqa: E402


class CredentialsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.env_file = Path(self.dir.name) / ".env"

    def test_environment_variable_is_used_and_wins_over_the_file(self):
        self.env_file.write_text(f"{KEY_VARIABLE}=from-file\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {KEY_VARIABLE: "from-environment"}):
            self.assertEqual(openrouter_key(self.env_file), "from-environment")

    def test_env_file_is_read_when_the_variable_is_unset(self):
        self.env_file.write_text(
            f"# a comment\n\nOTHER=1\nexport {KEY_VARIABLE} = \"from-file\"\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(KEY_VARIABLE, None)
            self.assertEqual(openrouter_key(self.env_file), "from-file")
        self.assertEqual(read_env_file(self.env_file)["OTHER"], "1")

    def test_missing_key_raises_and_names_the_variable(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(KEY_VARIABLE, None)
            with self.assertRaises(ValueError) as caught:
                openrouter_key(self.env_file)
        self.assertIn(KEY_VARIABLE, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
