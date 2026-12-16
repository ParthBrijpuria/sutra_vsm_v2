"""Building each (unit, role) CLI session's spec (Q15, Q16, Q36, F1, F2).

The engine owns everything about a session except its prompts, which the VSM drivers write:
- a deterministic session id per (project, unit, role), so a restart resumes the same session;
- cwd = the unit's folder (a resume must run from the same cwd);
- the role's model from Settings, its built-in tools and its Sutra MCP tools;
- connectors: leaf units may use only those on the unit's policy allowlist; every other
  discovered connector is removed with --disallowedTools (F1). Meta-system roles get none;
- reads are pre-approved (Q23); outbound or irreversible tools go to the permission bridge.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from sutra.core.domain import Role
from sutra.core.protocols import AgentSessionSpec
from sutra.core.settings import Settings
from sutra.core.tools import ROLE_BUILTIN_TOOLS, ROLE_TOOLS, connector_prefix, mcp_tool_name
from sutra.store.projection import ProjectState

SESSION_NAMESPACE = uuid.UUID("5a7c1e4e-3b0f-4c55-9d43-0d1f5e8a2b61")

# Built-in tools that never need a prompt: reading, and editing inside the sandboxed workspace.
PRE_APPROVED_BUILTINS = {"Read", "Glob", "Grep", "LS", "Write", "Edit", "MultiEdit", "NotebookEdit", "TodoWrite",
                         "WebFetch", "WebSearch"}
# S3* runs its checks (tests, builds) without asking; the sandbox hook still blocks paths outside the workspace.
CHECK_RUNNERS = {"Bash", "PowerShell"}


def session_id(project_id: str, unit_id: str, role: Role) -> str:
    return str(uuid.uuid5(SESSION_NAMESPACE, f"{project_id}/{unit_id}/{role.value}"))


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
        if role == Role.S3_STAR:
            allowed += [t for t in builtin_list if t in CHECK_RUNNERS]
    allowlist = set(state.policies[unit_id].allowed_connectors) if role == Role.LEAF else set()
    disallowed = [connector_prefix(c) for c in connectors if c not in allowlist and c != "sutra"]
    return AgentSessionSpec(
        project_id=state.project.id,
        unit_id=unit_id,
        role=role,
        session_id=session_id(state.project.id, unit_id, role),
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
