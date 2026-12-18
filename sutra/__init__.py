"""Sutra: a self-organising multi-agent system built on the Viable System Model.

Shipped as the `sutra-vsm` distribution (docs/packaging.md); the import package stays `sutra`.
"""

from __future__ import annotations

DIST = "sutra-vsm"


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version(DIST)
    except PackageNotFoundError:  # running from a checkout that was never installed as sutra-vsm
        import re
        from pathlib import Path

        pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
        try:
            m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"), re.MULTILINE)
        except OSError:
            m = None
        return m.group(1) if m else "0.0.0"


__version__ = _version()
