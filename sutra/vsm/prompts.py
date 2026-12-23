"""Role prompt templates (Q43): `prompts/<role>.md`, see prompts/README.md.

A template has one ``## system`` section (fixed for the session's life, F2) and named
``## turn: <name>`` sections sent as turn prompts. ``_common.md``'s system section is put
in front of every role's. Placeholders are ``{{name}}``; a placeholder without a value is
an error, so typos fail loudly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sutra.core.domain import Role
from sutra.resources import prompts_dir

PROMPTS_DIR = prompts_dir()  # sutra/prompts in the wheel, prompts/ in a checkout

ROLE_FILES: dict[Role, str] = {
    Role.S5: "s5.md",
    Role.S4: "s4.md",
    Role.S3: "s3.md",
    Role.S3_STAR: "s3_star.md",
    Role.S2: "s2.md",
    Role.LEAF: "leaf.md",
}

ROLE_NAMES: dict[Role, str] = {
    Role.S5: "S5 (Identity)",
    Role.S4: "S4 (Intelligence)",
    Role.S3: "S3 (Control)",
    Role.S3_STAR: "S3* (Audit)",
    Role.S2: "S2 (Coordination)",
    Role.LEAF: "leaf unit",
}

_HEADING = re.compile(r"^## (system|turn:\s*([a-z0-9_]+))\s*$", re.MULTILINE)
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z0-9_]+)\s*\}\}")


class TemplateError(ValueError):
    pass


def placeholders(text: str) -> set[str]:
    return set(_PLACEHOLDER.findall(text))


def render(text: str, values: dict[str, object]) -> str:
    missing = placeholders(text) - values.keys()
    if missing:
        raise TemplateError(f"no value for placeholder(s): {', '.join(sorted(missing))}")
    out = _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text)
    return re.sub(r"\n{3,}", "\n\n", out).strip() + "\n"


def parse_sections(text: str) -> tuple[str, dict[str, str]]:
    """Return (system section, {turn name: turn section})."""
    matches = list(_HEADING.finditer(text))
    system = ""
    turns: dict[str, str] = {}
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip()
        if m.group(1) == "system":
            if system:
                raise TemplateError("more than one '## system' section")
            system = body
        else:
            name = m.group(2)
            if name in turns:
                raise TemplateError(f"duplicate turn section {name!r}")
            turns[name] = body
    return system, turns


@dataclass(frozen=True)
class RoleTemplate:
    role: Role
    system: str  # _common + role system, unrendered
    turns: dict[str, str]

    def render_system(self, **values: object) -> str:
        return render(self.system, {"role_name": ROLE_NAMES[self.role], **values})

    def render_turn(self, name: str, **values: object) -> str:
        if name not in self.turns:
            raise TemplateError(f"{self.role.value} has no turn {name!r}")
        return render(self.turns[name], values)

    def turn_placeholders(self, name: str) -> set[str]:
        return placeholders(self.turns[name])


@lru_cache(maxsize=None)
def _load(role: Role, directory: str) -> RoleTemplate:
    base = Path(directory)
    common, _ = parse_sections((base / "_common.md").read_text(encoding="utf-8"))
    system, turns = parse_sections((base / ROLE_FILES[role]).read_text(encoding="utf-8"))
    if not system:
        raise TemplateError(f"{ROLE_FILES[role]} has no '## system' section")
    return RoleTemplate(role, f"{common}\n\n{system}", turns)


def load_template(role: Role, directory: Path | str | None = None) -> RoleTemplate:
    return _load(role, str(directory or PROMPTS_DIR))


@lru_cache(maxsize=None)
def _shared(directory: str) -> dict[str, str]:
    return parse_sections((Path(directory) / "_common.md").read_text(encoding="utf-8"))[1]


def shared_turn(name: str, directory: Path | str | None = None, **values: object) -> str:
    """A turn any role can get: the `## turn:` sections of `_common.md`."""
    return render(_shared(str(directory or PROMPTS_DIR))[name], values)


def reload_templates() -> None:
    """Forget cached templates (after editing prompt files)."""
    _load.cache_clear()
    _shared.cache_clear()
