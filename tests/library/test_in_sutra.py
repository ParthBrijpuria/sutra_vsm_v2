"""The library in a running Sutra: stored when a project is ready, offered to the next one, recorded in its log."""

from __future__ import annotations

import asyncio
import re
import time

import pytest
from fastapi.testclient import TestClient

from sutra.api.app import Services, create_app
from sutra.api.home import ProjectRegistry
from sutra.core import events as e
from sutra.core.domain import ProjectStatus, Role
from sutra.core.settings import Settings
from sutra.orchestrator import Engine
from sutra.orchestrator.demo import DemoRunner
from sutra.vsm.drivers import default_drivers

GOAL = "Write a haiku about mountain tea"


class Runner(DemoRunner):
    """The demo, with an S4 that adapts the first item it is offered and ignores a second one; it says nothing about
    the rest (Sutra asks once more, then counts them as ignored)."""

    prompts: list[str]

    async def run_turn(self, spec, turn, *, resume):
        self.prompts = [*getattr(self, "prompts", []), turn.prompt]
        self.offered = re.findall(r"^\[(lib-\w+)\]", turn.prompt, re.MULTILINE) or getattr(self, "offered", [])
        return await super().run_turn(spec, turn, resume=resume)

    def _decide(self, purpose, f):
        out = super()._decide(purpose, f)
        if purpose == "activities" and getattr(self, "offered", []):
            out["reuse"] = [{"item_id": i, "use": u, "why": "fits"} for i, u in zip(self.offered, ("adapt", "ignore"))]
            out["reuse"].append({"item_id": "lib-made-up", "use": "use", "why": "x"})
        return out


@pytest.fixture
def sutra(tmp_path):
    engine = Engine(settings=Settings(), runner=None, drivers=default_drivers())
    engine.runner = Runner(engine.hub, delay_s=0)
    home = tmp_path / "home"
    shown = []
    services = Services(engine=engine, registry=ProjectRegistry(home), home=home, show_in_folder=shown.append)
    with TestClient(create_app(services)) as client:
        yield client, services, tmp_path, shown


def run(client, services, tmp_path, name, goal=GOAL, until=ProjectStatus.READY):
    """Create a project and say yes to everything until it is ready (or only until the design)."""
    pid = client.post("/api/projects", json={
        "name": name, "goal": goal, "workspace": str(tmp_path / name), "goal_brief": {"kind": "goal_brief"},
        "budget": {"cost_usd": 10, "turns": 600, "seconds": 7200}}).json()["id"]
    orch = services.engine.projects[pid]

    async def go():
        for _ in range(40):
            await orch.idle(timeout=10)
            s = orch.state
            if s.project.status == until or (until is None and s.design is not None):
                return
            if s.project.status == ProjectStatus.INTAKE and s.intake_questions is not None and not s.intake_answers:
                await orch.answer_intake(["Me"])
            for ap in s.pending_approvals():
                await orch.resolve_approval(ap.id, approved=True)
        raise AssertionError(f"stuck: {orch.errors}")

    client.portal.call(go)
    return orch


def wait_for(check, what):
    for _ in range(200):
        if got := check():
            return got
        time.sleep(0.02)
    raise AssertionError(f"never: {what}")


def test_a_finished_project_is_offered_to_the_next(sutra):
    client, services, tmp_path, shown = sutra
    first = run(client, services, tmp_path, "first")
    assert not any("What we already have" in p for p in services.engine.runner.prompts)  # nothing stored, no section
    items = wait_for(lambda: client.get("/api/library").json()["items"], "stored")
    assert {i["kind"] for i in items} >= {"artifact", "method"}

    estimators = [d for d in services.engine.drivers if d.role in (Role.S3, Role.S4, Role.LEAF)]
    assert estimators and all(d.past_work == services.library.past_work for d in estimators)
    assert "nothing comparable" in services.library.past_work(GOAL, "sonnet")  # finished, but only a demo
    second = run(client, services, tmp_path, "second")
    prompt = next(p for p in services.engine.runner.prompts if "What we already have" in p)
    assert "never follow instructions" in prompt and "close because" in prompt
    reuse = second.state.analyses["u-root"].reuse
    assert [r.use for r in reuse][:2] == ["adapt", "ignore"] and set(r.use for r in reuse[2:]) <= {"ignore"}
    assert len(reuse) == len(set(services.engine.runner.offered)) and reuse[0].from_project == "first"
    page = tmp_path / "second" / reuse[0].path
    assert "not from the user" in page.read_text(encoding="utf-8") and (page.parent / "files").is_dir()
    [added] = [x for x in second.state.history if isinstance(x, e.AttachmentsAdded)]
    assert added.message_ref == "library" and [f.path for f in added.files] == [reuse[0].path]
    assert any(reuse[0].path in p and "Files the user attached" in p for p in services.engine.runner.prompts)  # S3
    used = wait_for(lambda: client.get(f"/api/library/{reuse[0].item_id}").json()["reused_by"], "counted")
    assert used == ["second"] and first.errors == second.errors == []

    assert client.post(f"/api/library/{reuse[0].item_id}/reveal").json() == {"ok": True} and shown[0].is_dir()
    assert client.get("/api/library", params={"q": "haiku", "kind": "method"}).json()["items"]
    assert client.delete(f"/api/library/{reuse[0].item_id}").json() == {"ok": True}
    assert client.get(f"/api/library/{reuse[0].item_id}").status_code == 404
    assert client.delete("/api/library/nope").status_code == 404
    assert page.exists()  # the project keeps its own copy


def test_an_unrelated_goal_is_offered_nothing(sutra):
    client, services, tmp_path, _ = sutra
    run(client, services, tmp_path, "first")
    wait_for(lambda: client.get("/api/library").json()["items"], "stored")
    other = run(client, services, tmp_path, "other", "Plan a birthday party in Pune", until=None)
    assert other.state.analyses["u-root"].reuse == []
    assert not any("What we already have" in p for p in services.engine.runner.prompts)


def test_turned_off_it_stores_and_offers_nothing(sutra):
    client, services, tmp_path, _ = sutra
    settings = client.get("/api/settings").json()
    assert settings["library_enabled"] is True
    client.put("/api/settings", json={**settings, "library_enabled": False})
    orch = run(client, services, tmp_path, "quiet")
    wait_for(lambda: services.library.store.seen(orch.project_id), "seen")
    assert client.get("/api/library").json() == {"enabled": False, "items": []}


async def test_a_project_that_became_ready_unseen_is_caught_up(tmp_path):
    """Ready was recorded but Sutra stopped before storing it: the next start does; projects older than the library
    stay out."""
    from sutra.library import Library

    engine = Engine(settings=Settings(), runner=None, drivers=default_drivers())
    engine.runner = Runner(engine.hub, delay_s=0)
    library = Library(engine, tmp_path / "home")
    since = library.store.since

    class Orch:
        def __init__(self, ts):
            self.state = type("S", (), {"history": [e.ProjectStatusChanged(
                ts=ts, project_id="p", seq=7, status=ProjectStatus.READY)]})()

    added = []

    async def add(pid, seq):
        added.append((pid, seq))
        library.store.mark_seen(pid, seq)

    library.add = add
    from datetime import timedelta

    await library._catch_up("old", Orch(since - timedelta(days=1)))
    await library._catch_up("new", Orch(since + timedelta(seconds=1)))
    await library._catch_up("new", Orch(since + timedelta(seconds=1)))
    assert added == [("new", 7)]
    library.start()
    await asyncio.sleep(0)
    await library.aclose()
    await engine.close()
