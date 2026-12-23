"""Structured answers from real models: the schema sent with `--json-schema`, and reading the answer.

- `schema_of(model)`: the model's JSON schema with every local `$ref` inlined and pydantic's
  `title` keywords and the fields marked NOT_ASKED dropped; those marked ASKED are required. The CLI gets one self-contained, smaller schema; nothing depends on
  how it resolves `$defs`. A recursive model keeps its `$defs` (none of the VSM models is).
- `answer_of(result)`: the structured answer. Normally `structured_output`; if the CLI returned
  none, the first JSON object in the reply text (a fenced ```json block or a bare `{...}`), so
  an answer the model wrote into prose is not lost. Validation still decides whether it's usable.
  Fields a model leaked into a string as tool-call markup (`...</reason>\n<parameter name="revised_criterion">{...}`,
  real s3 run 2) are moved back out to the top level when that key is missing.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel

from sutra.core.protocols import AgentResult

_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def schema_of(model: type[BaseModel]) -> dict:
    raw = model.model_json_schema()
    defs = raw.get("$defs", {})

    def walk(node: Any, seen: tuple[str, ...]) -> Any:
        if isinstance(node, list):
            return [walk(n, seen) for n in node]
        if not isinstance(node, dict):
            return node
        if node.get("asked"):  # a value, not the null old logs have
            node = {k: v for k, v in node.items() if k not in ("asked", "default", "anyOf")} | node["anyOf"][0]
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.removeprefix("#/$defs/")
            if name in seen or name not in defs:
                raise _Recursive
            merged = {**defs[name], **{k: v for k, v in node.items() if k != "$ref"}}
            return walk(merged, (*seen, name))
        if isinstance(props := node.get("properties"), dict):
            required = [n for n, sub in props.items() if isinstance(sub, dict) and not sub.get("not_asked")
                        and (n in node.get("required", []) or sub.get("asked"))]
            node = {k: v for k, v in node.items() if k != "required"} | ({"required": required} if required else {})
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "$defs" or (key == "title" and isinstance(value, str)):
                continue
            if key == "properties" and isinstance(value, dict):
                out[key] = {name: walk(sub, seen) for name, sub in value.items()  # field names stay, even "title"
                            if not sub.get("not_asked")}
            else:
                out[key] = walk(value, seen)
        return out

    try:
        return walk(raw, ())
    except _Recursive:
        return raw


class _Recursive(Exception):
    pass


def answer_of(result: AgentResult) -> dict | None:
    if isinstance(result.structured, dict):
        return salvage_leaked(result.structured)
    value = json_in_text(result.text)
    return salvage_leaked(value) if value is not None else None


_LEAK = re.compile(r"\s*</\w+>\s*<parameter name=\"(\w+)\">")


def salvage_leaked(data: dict) -> dict:
    """Top-level string fields with leaked `</field>\n<parameter name="x">value` markup: the text before the markup
    stays in the field; each leaked value (JSON if it parses) becomes key `x` unless the answer already has it."""
    out = dict(data)
    for key, value in data.items():
        if not isinstance(value, str) or not _LEAK.search(value):
            continue
        parts = _LEAK.split(value)
        out[key] = parts[0].strip()
        for name, raw in zip(parts[1::2], parts[2::2], strict=False):
            raw = re.sub(r"\s*</parameter>\s*$", "", raw).strip()
            if out.get(name) in (None, "", [], {}):
                parsed = _loads(raw) if raw.startswith(("{", "[")) else None
                out[name] = parsed if parsed is not None else raw
    return out


def json_in_text(text: str) -> dict | None:
    """The first JSON object in `text`: a fenced block first, else the first balanced `{...}` that parses."""
    if not text:
        return None
    for m in _FENCE.finditer(text):
        value = _loads(m.group(1))
        if value is not None:
            return value
    start = text.find("{")
    while start != -1:
        end = _balanced_end(text, start)
        if end is not None:
            value = _loads(text[start:end + 1])
            if value is not None:
                return value
        start = text.find("{", start + 1)
    return None


def _loads(s: str) -> dict | None:
    try:
        value = json.loads(s)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _balanced_end(text: str, start: int) -> int | None:
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    return None
