"""What never goes into the library: secrets, dependencies, caches and big files."""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ITEM_BYTES = 25 * 1024 * 1024
MAX_ITEM_FILES = 300

SKIP_DIRS = {"node_modules", "__pycache__", "venv", "env", "site-packages", "bower_components", "scratch", "coverage",
             "secrets"}  # and every folder starting with a dot (.git, .venv, .sutra, .next, .cache, .ssh, ...)
SKIP_FILES = (".*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "id_rsa*", "id_ed25519*",
              "credentials*", "secret.*", "secrets.*", "*.env", "*.env.*", "_netrc", "*.pyc", "*.log", "*.tmp", "thumbs.db")

_TOKENS = re.compile(
    r"\b(?:sk-ant-[\w-]{10,}|sk-[A-Za-z0-9_-]{20,}|[rs]k_live_\w{10,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|"
    r"xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|glpat-[\w-]{20,}|npm_[A-Za-z0-9]{30,}|"
    r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,})")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL)
_URL_LOGIN = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^/\s:@\"']+:)[^@\s/\"'{}$<>]+@", re.IGNORECASE)
_NAME = r"(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)"
# in prose: "the password is hunter2", "API key: abc"
_SAID = re.compile(rf"(\b{_NAME}\b[\"']?\s*(?:[:=]|\bis\b)\s*)([^\s,;]+)", re.IGNORECASE)
# in a file: a long quoted literal, letters and digits both, so `password = form["password"]` is fine
_LITERAL = re.compile(rf"{_NAME}[\w-]*[\"']?\s*[:=]\s*[\"'](?=[^\"']*\d)(?=[^\"']*[A-Za-z])[^\"'\s{{}}$<>]{{12,}}[\"']",
                      re.IGNORECASE)


def clean(text: str, limit: int = 600) -> str:
    """Text fit to store: one line, secrets removed, cut to `limit`."""
    text = _PRIVATE_KEY.sub("[removed]", text or "")
    text = _TOKENS.sub("[removed]", text)
    text = _URL_LOGIN.sub(r"\1[removed]@", text)
    text = " ".join(_SAID.sub(r"\1[removed]", text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def holds_secret(data: bytes) -> bool:
    text = data.decode("utf-8", errors="replace")
    return any(p.search(text) for p in (_PRIVATE_KEY, _TOKENS, _URL_LOGIN, _LITERAL))


def refused(path: Path) -> str:
    """Why this file can't be stored ("" when it can)."""
    name = path.name.lower()
    if any(fnmatch.fnmatchcase(name, p) for p in SKIP_FILES):
        return "left out by name"
    try:
        if path.is_symlink() or not path.is_file():
            return "not a plain file"
        if path.stat().st_size > MAX_FILE_BYTES:
            return "too big"
        if holds_secret(path.read_bytes()):
            return "looks like it holds a secret"
    except OSError as exc:
        return f"can't be read ({type(exc).__name__})"
    return ""


def walk(folder: Path) -> list[Path]:
    """Every file under `folder`, without dependencies, caches, dot folders and links."""
    out: list[Path] = []
    for root, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS)
        out += [Path(root) / f for f in sorted(files)]
    return out
