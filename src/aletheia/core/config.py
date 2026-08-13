"""
Environment loading.

Reads a `.env` file into `os.environ` so credentials do not have to be exported
by hand in every new shell. Deliberately dependency-free: `python-dotenv` would
work, but this is thirty lines and one less thing to install on a machine where
getting Python on PATH was already a fight.

Precedence: a variable already set in the real environment always wins over the
file. That way `set GROQ_API_KEY=...` for a one-off test overrides `.env`
without editing it, and CI secrets are never shadowed by a stray committed file.
"""
from __future__ import annotations

import os
from pathlib import Path

ENV_FILENAME = ".env"
# Walk up from the working directory: running from a subfolder still finds it.
MAX_PARENTS = 4


def find_env_file(start: Path | None = None) -> Path | None:
    current = (start or Path.cwd()).resolve()
    for candidate in [current, *list(current.parents)[:MAX_PARENTS]]:
        path = candidate / ENV_FILENAME
        if path.is_file():
            return path
    return None


def load_env(path: str | Path | None = None, override: bool = False) -> dict[str, str]:
    """
    Load KEY=VALUE lines into os.environ. Returns the keys that were applied.

    Tolerates the things people actually write in a .env: comments, blank lines,
    `export ` prefixes, quoted values, and spaces around the equals sign.
    """
    env_path = Path(path) if path else find_env_file()
    if env_path is None or not env_path.is_file():
        return {}

    applied: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not key:
            continue
        if key in os.environ and not override:
            continue   # real environment wins
        os.environ[key] = value
        applied[key] = value
    return applied


def require(*names: str) -> None:
    """
    Fail early and legibly when a credential is missing.

    Without this the first symptom is a KeyError from deep inside the LLM client
    constructor, which reads as a code bug rather than a missing setup step.
    """
    missing = [n for n in names if not os.environ.get(n)]
    if not missing:
        return
    env_path = find_env_file()
    location = f"found at {env_path}" if env_path else "not found in this folder"
    raise SystemExit(
        "\nMissing environment variables: " + ", ".join(missing) + "\n"
        f".env file: {location}\n\n"
        "Fix: copy .env.example to .env and fill in the keys.\n"
        "  GROQ_API_KEY    -> https://console.groq.com   (free)\n"
        "  TAVILY_API_KEY  -> https://tavily.com         (free tier)\n"
    )
