"""Building each (unit, role) CLI session's spec (Q15, Q16, Q36, F1, F2).

The engine owns everything about a session except its prompts, which the VSM drivers write:
- a deterministic session id per (project, unit, role), so a restart resumes the same session (a fresh worker gets the
  next one);
- cwd = the unit's folder (a resume must run from the same cwd);
- the role's model from Settings, its built-in tools and its Sutra MCP tools;
- connectors: leaf units may use only those on the unit's policy allowlist; every other
  discovered connector is removed with --disallowedTools (F1). Meta-system roles get none;
- reads are pre-approved (Q23); shell commands and other tools go to the permission bridge, which asks
  the human only before outbound or irreversible ones.
"""

from __future__ import annotations

from pathlib import Path

from sutra.core.domain import Role
from sutra.core.protocols import AgentSessionSpec
from sutra.core.settings import Settings
from sutra.core.tools import ROLE_BUILTIN_TOOLS, ROLE_TOOLS, connector_prefix, mcp_tool_name
from sutra.store.projection import ProjectState
from sutra.store.session_ids import SESSION_NAMESPACE, session_id  # noqa: F401  (re-exported)

# Built-in tools that never need a prompt: reading, and editing inside the sandboxed workspace.
PRE_APPROVED_BUILTINS = {"Read", "Glob", "Grep", "LS", "Write", "Edit", "MultiEdit", "NotebookEdit", "TodoWrite",
                         "WebFetch", "WebSearch"}


def unit_folder(state: ProjectState, unit_id: str) -> Path:
    return Path(state.project.workspace) / state.units[unit_id].path


def build_spec(state: ProjectState, unit_id: str, role: Role, system_prompt: str, settings: Settings,
               connectors: list[str]) -> AgentSessionSpec:
    builtins = ROLE_BUILTIN_TOOLS[role]
    builtin_list = ["default"] if builtins == "default" else list(builtins)
    sutra_tools = list(ROLE_TOOLS[role])
    allowed = [mcp_tool_name(t) for t in sutra_tools]
    if builtins == "default":
        allowed += sorted(PRE_APPROVED_BUILTINS)
    else:
        allowed += [t for t in builtin_list if t in PRE_APPROVED_BUILTINS]
    # Shell tools are never pre-approved, S3*'s included: every command goes to the permission bridge, which
    # lets ordinary ones (tests, builds) through at once and asks the human before outbound ones (git push, curl -X).
    allowlist = set(state.policies[unit_id].allowed_connectors) if role == Role.LEAF else set()
    disallowed = [connector_prefix(c) for c in connectors if c not in allowlist and c != "sutra"]
    return AgentSessionSpec(
        project_id=state.project.id,
        unit_id=unit_id,
        role=role,
        session_id=state.session_of(unit_id, role),
        cwd=str(unit_folder(state, unit_id)),
        model=settings.models[role],
        system_prompt=system_prompt,
        builtin_tools=builtin_list,
        allowed_tools=allowed,
        disallowed_tools=disallowed,
        sutra_tools=sutra_tools,
        permission_prompts=True,
        sandbox_root=state.project.workspace,
    )
