"""Where the API key comes from: the environment, or a .env file in the working directory.

Set OPENROUTER_API_KEY in the shell, or put a line `OPENROUTER_API_KEY=...` in a file named
.env in the directory the command is run from. A variable already set in the environment is
never overridden by the file. The key is passed to the HTTP client and is not written anywhere.
"""

from __future__ import annotations

import os
from pathlib import Path

KEY_VARIABLE = "OPENROUTER_API_KEY"


def read_env_file(path=".env"):
    """Parse KEY=VALUE lines. Blank lines and lines starting with # are skipped."""
    values = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        if name.startswith("export "):
            name = name[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name:
            values[name] = value
    return values


def openrouter_key(env_file=".env"):
    """The OpenRouter key from the environment, else from the .env file. Raises if there is none."""
    key = os.environ.get(KEY_VARIABLE) or read_env_file(env_file).get(KEY_VARIABLE)
    if not key:
        raise ValueError(f"no OpenRouter API key: set {KEY_VARIABLE} in the environment or in a .env file")
    return key
