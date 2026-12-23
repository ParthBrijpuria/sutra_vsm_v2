"""The deterministic CLI session id of each (project, unit, role), so a restart resumes the same session.

Here rather than in `sutra.orchestrator.sessions` so the projection can tell a unit's own session from
a one-off (`AgentTurn.ephemeral`) session without importing the orchestrator.
"""

from __future__ import annotations

import uuid

from sutra.core.domain import Role

SESSION_NAMESPACE = uuid.UUID("5a7c1e4e-3b0f-4c55-9d43-0d1f5e8a2b61")


def session_id(project_id: str, unit_id: str, role: Role | str, generation: int = 0) -> str:
    """`generation`: how many times a fresh worker took over (`ProjectState.session_of`)."""
    again = f"/{generation}" if generation else ""
    return str(uuid.uuid5(SESSION_NAMESPACE, f"{project_id}/{unit_id}/{Role(role).value}{again}"))
