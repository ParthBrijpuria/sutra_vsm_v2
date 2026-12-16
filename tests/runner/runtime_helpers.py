import pytest

from sutra.core.domain import Role
from sutra.core.protocols import AgentSessionSpec


def make_spec(role: Role = Role.LEAF, unit_id: str = "u-root", project_id: str = "p-small", **kw) -> AgentSessionSpec:
    return AgentSessionSpec(
        project_id=project_id, unit_id=unit_id, role=role,
        session_id=kw.pop("session_id", f"sess-{unit_id}-{role.value}"),
        cwd="C:/work/p-small", model="haiku", system_prompt="You are a test.", **kw,
    )


@pytest.fixture
def spec_factory():
    return make_spec
