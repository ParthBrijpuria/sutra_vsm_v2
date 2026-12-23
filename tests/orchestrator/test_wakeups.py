"""B9: what comes in for a unit while it is busy goes into one turn."""

from sutra.core import events as e
from sutra.core.domain import Role

from .fakes import FnDriver, call
from .test_mechanics import poke, until


class Merging(FnDriver):
    def __init__(self, fn):
        super().__init__(Role.LEAF, ["progress_reported"], fn)
        self.together = []

    async def handle_all(self, events, view, runner):
        self.together.append([x.text for x in events])
        return await self.fn(events[0], view, runner) or []


async def test_waiting_wake_ups_go_into_the_next_turn_together(make_engine, new_project, runner):
    async def work(event, view, r):
        await call(view, r, Role.LEAF)

    driver = Merging(work)
    orch = await new_project(make_engine([driver]))
    runner.hold()
    await poke(orch, "u-root", "one")
    await until(lambda: runner.running == 1)
    for text in ("two", "three", "four"):
        await poke(orch, "u-root", text)
    await orch.settled()
    runner.release()
    await orch.idle()
    assert driver.together == [["one"], ["two", "three", "four"]] and len(runner.calls) == 2
    assert await orch.store.pending_jobs("p-test") == []


async def test_a_failed_merged_turn_gives_the_other_wake_ups_back(make_engine, new_project, runner):
    async def work(event, view, r):
        await call(view, r, Role.LEAF)
        if event.text == "two":
            raise RuntimeError("no")

    driver = Merging(work)
    orch = await new_project(make_engine([driver]))
    runner.hold()
    await poke(orch, "u-root", "one")
    await until(lambda: runner.running == 1)
    for text in ("two", "three"):
        await poke(orch, "u-root", text)
    await orch.settled()
    runner.release()
    await orch.idle()
    assert driver.together == [["one"], ["two", "three"], ["three"]]
    assert [x.trigger_seq for x in orch.state.history if isinstance(x, e.DriverFailed)] == [
        next(x.seq for x in orch.state.history if getattr(x, "text", "") == "two")]
    assert await orch.store.pending_jobs("p-test") == []


async def test_what_comes_in_while_the_units_audit_runs_goes_into_the_turn_that_waits_for_it(make_engine, new_project, runner):
    async def work(event, view, r):
        await call(view, r, Role.LEAF)

    async def audit(event, view, r):
        await call(view, r, Role.S3_STAR)

    driver = Merging(work)
    orch = await new_project(make_engine([driver, FnDriver(Role.S3_STAR, ["deliverable_submitted"], audit)]))
    runner.hold()
    await orch.append(e.DeliverableSubmitted(ts=orch.now(), project_id="p-test", unit_id="u-root", summary="s", paths=[]))
    await until(lambda: runner.running == 1)
    for text in ("one", "two"):  # the first already waits when the second comes
        await poke(orch, "u-root", text)
        await orch.settled()
    runner.release()
    await orch.idle()
    assert driver.together == [["one", "two"]] and len(runner.calls) == 2
